"""Durable SQLite-backed background worker for KaaS production render jobs.

Replaces fragile FastAPI BackgroundTasks with a persistent, single-concurrency local worker:
- Recovers interrupted 'running' jobs on startup.
- Executes queued jobs from SQLite in FIFO order (safe concurrency=1 for FFmpeg/GPU).
- Supports explicit cancellation and safe retry from serialized job payloads.
- Records truthful usage events into the SQLite usage ledger.
"""

from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Any

from kaytiee.api.store import LocalStore
from kaytiee.config.settings import Settings, VideoEncoderPreference
from kaytiee.core.credentials import BYOKCredentialManager
from kaytiee.core.paths import resolve_within
from kaytiee.modules.animation import CharacterLibrary, StoryboardStore, render_storyboard_video
from kaytiee.modules.animation.schemas import RenderMode
from kaytiee.modules.content.bridge import build_render_job_from_package, load_content_package
from kaytiee.modules.video.assembler import assemble_studio_video
from kaytiee.modules.video.pipeline import render_video
from kaytiee.modules.video.schemas import MediaAsset, OutputConfig
from kaytiee.modules.voice import VoiceProfileLibrary

log = logging.getLogger(__name__)


class DurableJobWorker:
    """Single-concurrency durable job worker backed by `LocalStore` SQLite queue."""

    def __init__(
        self,
        *,
        store: LocalStore,
        config: Settings,
        credentials: BYOKCredentialManager | None = None,
        poll_interval: float = 0.4,
    ) -> None:
        self._store = store
        self._config = config
        self._credentials = credentials
        self._poll_interval = poll_interval
        self._stop_event = threading.Event()
        self._wake_event = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        recovered = self._store.recover_interrupted_jobs()
        if recovered:
            log.warning("Recovered %d interrupted render job(s) on worker startup.", recovered)
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._run_loop, name="kaas-render-worker", daemon=True
        )
        self._thread.start()

    def stop(self, timeout: float = 3.0) -> None:
        self._stop_event.set()
        self._wake_event.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=timeout)

    def notify(self) -> None:
        self._wake_event.set()

    def run_once(self) -> bool:
        """Process at most one queued job synchronously (useful for CLI worker & tests)."""
        job = self._store.claim_next_queued_job()
        if job is None:
            return False
        self._execute_job(job)
        return True

    def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            processed = False
            try:
                processed = self.run_once()
            except Exception:
                log.exception("Unhandled error in durable job worker loop")
            if not processed:
                self._wake_event.wait(timeout=self._poll_interval)
                self._wake_event.clear()

    def _effective_settings(self) -> Settings:
        if self._credentials is None:
            return self._config
        secret = self._credentials.resolve_secret("gemini")
        prefs = self._store.get_provider_config("gemini") or {}
        models = prefs.get("selected_models") or {}
        updates: dict[str, Any] = {}
        if secret is not None:
            updates["gemini_api_key"] = secret
        if models.get("text"):
            updates["gemini_model"] = models["text"]
        if models.get("image"):
            updates["gemini_image_model"] = models["image"]
        if models.get("video"):
            updates["gemini_video_model"] = models["video"]
        if models.get("tts"):
            updates["gemini_tts_model"] = models["tts"]
        return self._config.model_copy(update=updates) if updates else self._config

    def _execute_job(self, job: dict[str, Any]) -> None:
        job_id = job["id"]
        job_type = job.get("job_type") or "package_render"
        payload = job.get("payload") or {}
        output_path = Path(job["output_path"])
        eff_config = self._effective_settings()

        if self._store.is_cancel_requested(job_id):
            self._store.update_job(
                job_id,
                status="cancelled",
                stage="cancelled",
                progress=0,
                error="Cancelled by user",
            )
            return

        try:
            if job_type == "storyboard_render":
                self._execute_storyboard_render(job_id, payload, output_path, eff_config)
            else:
                self._execute_package_render(
                    job_id, job["project_id"], payload, output_path, eff_config
                )
        except Exception as exc:
            if self._store.is_cancel_requested(job_id):
                self._store.update_job(
                    job_id,
                    status="cancelled",
                    stage="cancelled",
                    progress=0,
                    error="Cancelled by user",
                )
                return
            log.exception("Durable render job %s failed", job_id)
            self._store.update_job(
                job_id,
                status="failed",
                stage="failed",
                progress=0,
                error=f"{type(exc).__name__}: {exc}"[:2000],
            )

    def _execute_package_render(
        self,
        job_id: str,
        package_id: str,
        payload: dict[str, Any],
        output_path: Path,
        eff_config: Settings,
    ) -> None:
        self._store.update_stage(job_id, stage="loading_package", progress=20)
        pkg_path = eff_config.projects_dir / f"{package_id}.json"
        package = load_content_package(pkg_path, eff_config.home.resolve())
        assets = [
            MediaAsset(path=resolve_within(eff_config.home.resolve(), item))
            for item in payload.get("assets", [])
        ]
        audio = (
            resolve_within(eff_config.home.resolve(), payload["audio"])
            if payload.get("audio")
            else None
        )
        subtitle = (
            resolve_within(eff_config.home.resolve(), payload["subtitle"])
            if payload.get("subtitle")
            else None
        )
        out_cfg = OutputConfig(
            width=int(payload.get("width", 1080)),
            height=int(payload.get("height", 1920)),
            fps=int(payload.get("fps", 30)),
            encoder=VideoEncoderPreference(
                payload.get("encoder", VideoEncoderPreference.AUTO.value)
            ),
        )
        render_job = build_render_job_from_package(
            package,
            assets=assets,
            output_path=output_path,
            audio_path=audio,
            subtitle_path=subtitle,
            output_config=out_cfg,
            require_approved=True,
        )
        if self._store.is_cancel_requested(job_id):
            self._store.update_job(
                job_id, status="cancelled", stage="cancelled", progress=0, error="Cancelled by user"
            )
            return
        self._store.update_stage(job_id, stage="rendering_ffmpeg", progress=55)
        result = render_video(render_job, eff_config)
        self._store.update_stage(job_id, stage="qa_validation", progress=90)
        self._store.update_job(
            job_id,
            status="completed",
            stage="completed",
            progress=100,
            result=result.model_dump(mode="json"),
        )
        self._store.record_usage(
            provider="local_ffmpeg",
            model=result.encoder_used,
            capability="video",
            project_id=package_id,
            job_id=job_id,
            video_seconds=float(result.probe.duration),
            cost_status="zero_local",
        )

    def _execute_storyboard_render(
        self,
        job_id: str,
        payload: dict[str, Any],
        output_path: Path,
        eff_config: Settings,
    ) -> None:
        self._store.update_stage(job_id, stage="loading_assets", progress=15)
        storyboard_id = str(payload["storyboard_id"])
        sb_store = StoryboardStore(eff_config.storage_root)
        char_lib = CharacterLibrary(eff_config.storage_root)
        voice_lib = VoiceProfileLibrary(eff_config.storage_root)

        sb = sb_store.get(storyboard_id)
        if sb is None:
            raise ValueError(f"Storyboard '{storyboard_id}' not found.")
        character = char_lib.get(sb.character_id)
        if character is None:
            raise ValueError(f"Character '{sb.character_id}' not found.")
        secondary_char = (
            char_lib.get(sb.secondary_character_id) if sb.secondary_character_id else None
        )
        vp_id = payload.get("voice_profile_id") or sb.voice_profile_id
        voice_prof = voice_lib.get(vp_id) if vp_id else None

        audio_p = (
            resolve_within(eff_config.home.resolve(), payload["audio"])
            if payload.get("audio")
            else None
        )
        bgm_p = (
            resolve_within(eff_config.home.resolve(), payload["bgm"])
            if payload.get("bgm")
            else None
        )
        target_w, target_h = sb.aspect_ratio.dimensions()
        out_cfg = OutputConfig(
            width=target_w,
            height=target_h,
            fps=int(payload.get("fps", 24)),
            encoder=VideoEncoderPreference(
                payload.get("encoder", VideoEncoderPreference.AUTO.value)
            ),
        )
        render_mode = RenderMode(payload.get("render_mode", RenderMode.VECTOR.value))
        hook_banner = payload.get("hook_banner")
        use_live_gemini = bool(payload.get("use_live_gemini", False))

        if self._store.is_cancel_requested(job_id):
            self._store.update_job(
                job_id, status="cancelled", stage="cancelled", progress=0, error="Cancelled by user"
            )
            return

        if render_mode is RenderMode.VECTOR:
            self._store.update_stage(job_id, stage="rendering_vector_animation", progress=50)
            result = render_storyboard_video(
                sb,
                character,
                eff_config,
                output_path=output_path,
                secondary_character=secondary_char,
                voice_profile=voice_prof,
                audio_path=audio_p,
                bgm_path=bgm_p,
                output_config=out_cfg,
                require_approved=True,
            )
            res_payload = {
                "render_mode": RenderMode.VECTOR.value,
                "production_profile": result.production_profile,
                "animation_method_label": "Vector Animation (SVG Skeleton 24fps · Offline Preview)",
                "target_duration_seconds": result.target_duration_seconds,
                "actual_duration_seconds": result.actual_duration_seconds,
                "duration_delta_seconds": result.duration_delta_seconds,
                "duration_within_tolerance": result.duration_within_tolerance,
                "encoder_used": result.encoder_used,
                "fallback_used": result.fallback_used,
                "voice_engine": result.voice_engine,
                "voice_expressive": result.voice_expressive,
                "total_frames": result.total_frames,
                "video_style": result.video_style,
                "aspect_ratio": result.aspect_ratio,
                "thumbnail_path": str(result.thumbnail_path) if result.thumbnail_path else None,
                "probe": result.qa.probe.model_dump(mode="json"),
                "qa": result.qa.model_dump(mode="json"),
            }
            video_secs = float(result.qa.probe.duration)
            self._store.record_usage(
                provider="local_ffmpeg",
                model="vector-fk-24fps",
                capability="video",
                project_id=storyboard_id,
                job_id=job_id,
                video_seconds=video_secs,
                cost_status="zero_local",
            )
        else:
            self._store.update_stage(job_id, stage="assembling_studio_scenes", progress=45)
            studio_res = assemble_studio_video(
                sb,
                character,
                eff_config,
                output_path=output_path,
                render_mode=render_mode,
                secondary_character=secondary_char,
                voice_profile=voice_prof,
                audio_path=audio_p,
                bgm_path=bgm_p,
                hook_banner_text=hook_banner,
                output_config=out_cfg,
                use_live_gemini=use_live_gemini,
                require_approved=True,
            )
            method_label = (
                "AI Video Generation (Gemini Omni)"
                if studio_res.video_provider == "gemini_omni"
                else "Keyframe Motion (Camera Zoom/Pan)"
            )
            prod_profile = (
                "ai_production"
                if (
                    studio_res.video_provider == "gemini_omni"
                    or studio_res.image_provider == "gemini_image"
                )
                else "offline_preview"
            )
            res_payload = {
                "render_mode": studio_res.render_mode,
                "production_profile": prod_profile,
                "animation_method_label": method_label,
                "target_duration_seconds": sb.target_duration_seconds,
                "actual_duration_seconds": round(float(studio_res.qa.probe.duration), 2),
                "duration_delta_seconds": (
                    round(float(studio_res.qa.probe.duration) - sb.target_duration_seconds, 2)
                    if sb.target_duration_seconds
                    else None
                ),
                "duration_within_tolerance": studio_res.qa.duration_within_tolerance,
                "image_provider": studio_res.image_provider,
                "video_provider": studio_res.video_provider,
                "image_fallback_scenes": studio_res.image_fallback_scenes,
                "video_fallback_scenes": studio_res.video_fallback_scenes,
                "encoder_used": studio_res.encoder_used,
                "fallback_used": studio_res.encoder_fallback_used,
                "voice_engine": studio_res.voice_engine,
                "voice_expressive": studio_res.voice_expressive,
                "video_style": sb.video_style.value,
                "aspect_ratio": sb.aspect_ratio.value,
                "thumbnail_path": (
                    str(studio_res.thumbnail_path) if studio_res.thumbnail_path else None
                ),
                "probe": studio_res.qa.probe.model_dump(mode="json"),
                "qa": studio_res.qa.model_dump(mode="json"),
            }
            video_secs = float(studio_res.qa.probe.duration)
            self._store.record_usage(
                provider=studio_res.video_provider,
                model=eff_config.gemini_video_model
                if studio_res.video_provider == "gemini_omni"
                else "ffmpeg-kenburns-motion",
                capability="video",
                project_id=storyboard_id,
                job_id=job_id,
                image_count=len(sb.scenes),
                video_seconds=video_secs,
                cost_status="unknown"
                if studio_res.video_provider == "gemini_omni"
                else "zero_local",
            )

        self._store.update_job(
            job_id,
            status="completed",
            stage="completed",
            progress=100,
            result=res_payload,
        )
