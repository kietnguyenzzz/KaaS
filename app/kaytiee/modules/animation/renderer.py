"""End-to-end animated Storyboard -> FFmpeg MP4 renderer with Expressive Voice, Sync & QA."""

from __future__ import annotations

import contextlib
import os
import shutil
import subprocess
from pathlib import Path
from uuid import uuid4

from pydantic import BaseModel

from kaytiee.config.settings import Settings, VideoEncoderPreference
from kaytiee.core.errors import AIError, FFmpegRenderError, InvalidTransitionError
from kaytiee.core.logging import get_logger
from kaytiee.core.permissions import PermissionManager, PermissionTier
from kaytiee.models.review import Actor, ActorKind
from kaytiee.modules.animation.duration import allocate_scene_durations
from kaytiee.modules.animation.rasterizer import render_scene_frame_rgb24
from kaytiee.modules.animation.schemas import CharacterSpec, ProductionProfile, Storyboard
from kaytiee.modules.video.audio import (
    build_audio_mastering_filter,
    synthesize_voiceover_local,
)
from kaytiee.modules.video.command import _SUBTITLE_STYLE, _encoder_args, is_encoder_error
from kaytiee.modules.video.paths import escape_ffmpeg_filter_path, resolve_output_video_path
from kaytiee.modules.video.qa import VideoQAReport, run_video_qa
from kaytiee.modules.video.schemas import OutputConfig
from kaytiee.modules.video.subtitles import write_storyboard_srt
from kaytiee.modules.voice import (
    GeminiTTSProvider,
    VoiceProfile,
    WindowsSAPITTSProvider,
    build_direction_plan_from_storyboard,
)
from kaytiee.services.environment import list_encoders, run_command

log = get_logger("animation.renderer")


class AnimationRenderResult(BaseModel):
    output_path: Path
    thumbnail_path: Path | None = None
    storyboard_id: str
    character_id: str
    video_style: str
    aspect_ratio: str = "9:16"
    encoder_used: str
    fallback_used: bool = False
    voice_engine: str
    voice_expressive: bool = False
    total_frames: int
    production_profile: str = ProductionProfile.OFFLINE_PREVIEW.value
    target_duration_seconds: float | None = None
    actual_duration_seconds: float = 0.0
    duration_delta_seconds: float | None = None
    duration_within_tolerance: bool | None = None
    qa: VideoQAReport


def _sync_storyboard_to_audio_duration(storyboard: Storyboard, audio_duration: float) -> Storyboard:
    """Align scene timeline to actual speech & target duration without clamping drift."""
    current = storyboard.total_duration_seconds
    if current <= 0.1 or not storyboard.scenes:
        return storyboard
    target = storyboard.target_duration_seconds
    if target is not None and target > 0:
        # Never clip narration if speech exceeds target; otherwise hold exact target duration
        # using intentional visual breathing room (padded audio) instead of stretching speech.
        desired_total = max(target, audio_duration) if audio_duration > target + 1.0 else target
    else:
        if audio_duration <= 0.5:
            return storyboard
        ratio = audio_duration / current
        if 0.92 <= ratio <= 1.08:
            return storyboard
        desired_total = audio_duration

    allocated = allocate_scene_durations(
        [s.duration_seconds for s in storyboard.scenes],
        desired_total,
        min_scene=1.5,
        max_scene=15.0,
    )
    scaled_scenes = [
        s.model_copy(update={"duration_seconds": dur})
        for s, dur in zip(storyboard.scenes, allocated, strict=True)
    ]
    return storyboard.model_copy(update={"scenes": scaled_scenes})


def _extract_thumbnail(
    ffmpeg_path: str, video_path: Path, thumb_path: Path, duration: float
) -> Path | None:
    seek_s = max(0.2, min(duration * 0.25, duration - 0.2))
    cmd = [
        ffmpeg_path,
        "-hide_banner",
        "-y",
        "-v",
        "error",
        "-ss",
        f"{seek_s:.2f}",
        "-i",
        str(video_path),
        "-vframes",
        "1",
        "-q:v",
        "3",
        str(thumb_path),
    ]
    try:
        proc = run_command(cmd, 20)
        if proc.returncode == 0 and thumb_path.is_file() and thumb_path.stat().st_size > 0:
            return thumb_path
    except (OSError, subprocess.TimeoutExpired):
        pass
    return None


def _build_pipe_ffmpeg_cmd(
    *,
    ffmpeg_path: str,
    encoder: str,
    output: OutputConfig,
    internal_w: int,
    internal_h: int,
    audio_path: Path,
    bgm_path: Path | None,
    subtitle_path: Path,
    target_output_path: Path,
) -> list[str]:
    args: list[str] = [
        ffmpeg_path,
        "-hide_banner",
        "-y",
        "-v",
        "error",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-s",
        f"{internal_w}x{internal_h}",
        "-r",
        str(output.fps),
        "-i",
        "pipe:0",
        "-i",
        str(audio_path),
    ]
    bgm_idx: int | None = None
    if bgm_path is not None:
        bgm_idx = 2
        args.extend(["-stream_loop", "-1", "-i", str(bgm_path)])

    escaped_sub = escape_ffmpeg_filter_path(subtitle_path)
    video_filter = (
        f"[0:v]scale={output.width}:{output.height}:flags=lanczos,"
        f"setsar=1,format={output.pixel_format},"
        f"subtitles=filename='{escaped_sub}':charenc=UTF-8:"
        f"force_style='{_SUBTITLE_STYLE}'[vout]"
    )
    audio_filter, audio_label = build_audio_mastering_filter(
        voice_input_idx=1,
        bgm_input_idx=bgm_idx,
    )
    padded_audio_filter = f"{audio_filter};{audio_label}apad[apadded]"
    args.extend(
        [
            "-filter_complex",
            f"{video_filter};{padded_audio_filter}",
            "-map",
            "[vout]",
            "-map",
            "[apadded]",
            "-c:a",
            "aac",
            "-b:a",
            output.audio_bitrate,
            "-shortest",
        ]
    )
    args.extend(_encoder_args(encoder, output))
    args.extend(["-r", str(output.fps), "-movflags", "+faststart", str(target_output_path)])
    return args


def _stream_frames_to_ffmpeg(
    cmd: list[str],
    storyboard: Storyboard,
    character: CharacterSpec,
    fps: int,
    *,
    internal_w: int,
    internal_h: int,
    secondary_character: CharacterSpec | None = None,
) -> tuple[int, str, int]:
    total_dur = storyboard.total_duration_seconds
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    total_frames = 0
    elapsed = 0.0
    if proc.stdin is None:
        raise FFmpegRenderError("FFmpeg stdin pipe failed to open.")
    stdin_pipe = proc.stdin
    try:
        for scene in storyboard.scenes:
            scene_frames = max(1, round(scene.duration_seconds * fps))
            for f_idx in range(scene_frames):
                scene_prog = f_idx / max(1, scene_frames - 1)
                cur_t = elapsed + (f_idx / fps)
                total_prog = cur_t / max(total_dur, 0.1)
                raw_frame = render_scene_frame_rgb24(
                    scene=scene,
                    character=character,
                    scene_progress=scene_prog,
                    total_progress=total_prog,
                    time_seconds=cur_t,
                    width=internal_w,
                    height=internal_h,
                    secondary_character=secondary_character,
                )
                stdin_pipe.write(raw_frame)
                total_frames += 1
            elapsed += scene.duration_seconds
    except (BrokenPipeError, OSError):
        # On Windows, writing to a pipe after FFmpeg exits early (e.g. NVENC init failure)
        # raises OSError(22, 'Invalid argument') instead of BrokenPipeError.
        pass
    finally:
        with contextlib.suppress(BrokenPipeError, OSError):
            stdin_pipe.close()
        # Detach stdin before communicate() so subprocess._communicate does not re-flush
        # a closed/broken pipe handle on Windows.
        proc.stdin = None
    _, err_bytes = proc.communicate(timeout=300)
    return proc.returncode or 0, err_bytes.decode("utf-8", errors="replace"), total_frames


def render_storyboard_video(
    storyboard: Storyboard,
    character: CharacterSpec,
    settings: Settings,
    *,
    output_path: Path,
    secondary_character: CharacterSpec | None = None,
    voice_profile: VoiceProfile | None = None,
    audio_path: Path | None = None,
    bgm_path: Path | None = None,
    output_config: OutputConfig | None = None,
    require_approved: bool = True,
    allow_voice_fallback: bool = True,
    actor: Actor | None = None,
) -> AnimationRenderResult:
    """Render a genuinely animated multi-scene Storyboard into a verified MP4 + thumbnail."""
    workspace_root = settings.home.resolve()
    settings.ensure_directories()

    perm = PermissionManager(workspace_root)
    if require_approved and not storyboard.is_approved:
        raise InvalidTransitionError(
            f"Storyboard '{storyboard.id}' is in status '{storyboard.status}'. "
            "Human approval is required before rendering production video."
        )
    perm.authorize(
        action="render_animated_video",
        tier=PermissionTier.PRODUCTION_ACTION,
        actor=actor or Actor(kind=ActorKind.HUMAN, name="operator"),
        human_approved=storyboard.is_approved or not require_approved,
        note=f"Render storyboard {storyboard.id} ({storyboard.video_style.value})",
    )

    resolved_out = resolve_output_video_path(workspace_root, output_path)
    resolved_out.parent.mkdir(parents=True, exist_ok=True)
    target_w, target_h = storyboard.aspect_ratio.dimensions()
    internal_w, internal_h = storyboard.aspect_ratio.internal_dimensions()
    out_cfg = output_config or OutputConfig(
        width=target_w, height=target_h, fps=24, encoder=settings.video_encoder
    )

    ffmpeg_path = shutil.which(settings.ffmpeg_path)
    ffprobe_path = shutil.which(settings.ffprobe_path)
    if not ffmpeg_path or not ffprobe_path:
        raise FFmpegRenderError("FFmpeg or ffprobe executable not found on PATH.")

    available = list_encoders(ffmpeg_path, run_command)
    if out_cfg.encoder is VideoEncoderPreference.CPU:
        encoder, allow_fallback = "libx264", False
    elif out_cfg.encoder is VideoEncoderPreference.NVENC:
        encoder, allow_fallback = "h264_nvenc", False
    else:
        encoder = "h264_nvenc" if "h264_nvenc" in available else "libx264"
        allow_fallback = encoder == "h264_nvenc" and "libx264" in available

    token = uuid4().hex[:12]
    temp_mp4 = resolved_out.with_name(f".{resolved_out.stem}.{token}.tmp.mp4")
    temp_srt = settings.temp_dir / f"anim_{token}.srt"
    temp_wav: Path | None = None
    fallback_used = False
    voice_expressive = False
    synced_sb = storyboard

    try:
        if audio_path is not None:
            active_audio = perm.assert_safe_workspace_path(audio_path)
            voice_engine = "user_audio"
        elif voice_profile is not None:
            temp_wav = settings.temp_dir / f"voice_{token}.wav"
            plan = build_direction_plan_from_storyboard(storyboard)
            if voice_profile.provider == "gemini_tts" and settings.gemini_api_key is not None:
                try:
                    tts = GeminiTTSProvider(
                        api_key=settings.gemini_api_key,
                        model=settings.gemini_tts_model or voice_profile.model,
                        base_url=settings.gemini_api_base_url,
                        timeout_seconds=max(settings.ai_timeout_seconds, 60.0),
                    )
                    synth = tts.synthesize(plan, voice_profile, temp_wav)
                    active_audio = synth.wav_path
                    voice_engine = f"{synth.provider}:{synth.voice_name}"
                    voice_expressive = synth.expressive
                    synced_sb = _sync_storyboard_to_audio_duration(
                        storyboard, synth.duration_seconds
                    )
                except AIError as exc:
                    if not allow_voice_fallback:
                        raise
                    log.warning(
                        "gemini tts unavailable, falling back to offline sapi",
                        extra={"err": str(exc)},
                    )
                    synth = WindowsSAPITTSProvider().synthesize(plan, voice_profile, temp_wav)
                    active_audio = synth.wav_path
                    voice_engine = synth.provider
                    voice_expressive = False
            else:
                synth = WindowsSAPITTSProvider().synthesize(plan, voice_profile, temp_wav)
                active_audio = synth.wav_path
                voice_engine = synth.provider
                voice_expressive = False
        else:
            temp_wav = settings.temp_dir / f"voice_{token}.wav"
            narration_text = " ".join(s.narration for s in storyboard.scenes)
            active_audio, voice_engine = synthesize_voiceover_local(
                narration_text,
                temp_wav,
                fallback_duration_seconds=storyboard.total_duration_seconds,
            )

        write_storyboard_srt(synced_sb, temp_srt)
        active_bgm = perm.assert_safe_workspace_path(bgm_path) if bgm_path is not None else None

        cmd = _build_pipe_ffmpeg_cmd(
            ffmpeg_path=ffmpeg_path,
            encoder=encoder,
            output=out_cfg,
            internal_w=internal_w,
            internal_h=internal_h,
            audio_path=active_audio,
            bgm_path=active_bgm,
            subtitle_path=temp_srt,
            target_output_path=temp_mp4,
        )
        rc, stderr, total_frames = _stream_frames_to_ffmpeg(
            cmd,
            synced_sb,
            character,
            out_cfg.fps,
            internal_w=internal_w,
            internal_h=internal_h,
            secondary_character=secondary_character,
        )

        if rc != 0 and encoder == "h264_nvenc" and allow_fallback and is_encoder_error(stderr):
            log.warning("nvenc failed on animation render, falling back to libx264")
            if temp_mp4.exists():
                temp_mp4.unlink()
            encoder = "libx264"
            fallback_used = True
            cmd = _build_pipe_ffmpeg_cmd(
                ffmpeg_path=ffmpeg_path,
                encoder=encoder,
                output=out_cfg,
                internal_w=internal_w,
                internal_h=internal_h,
                audio_path=active_audio,
                bgm_path=active_bgm,
                subtitle_path=temp_srt,
                target_output_path=temp_mp4,
            )
            rc, stderr, total_frames = _stream_frames_to_ffmpeg(
                cmd,
                synced_sb,
                character,
                out_cfg.fps,
                internal_w=internal_w,
                internal_h=internal_h,
                secondary_character=secondary_character,
            )

        if rc != 0:
            raise FFmpegRenderError(
                f"Animation FFmpeg render failed ({encoder}, exit {rc}): {stderr.strip()}"
            )

        qa_report = run_video_qa(
            temp_mp4,
            out_cfg,
            require_audio=True,
            target_duration_seconds=synced_sb.target_duration_seconds,
            subtitle_path=temp_srt,
            ffmpeg_path=ffmpeg_path,
            ffprobe_path=ffprobe_path,
        )
        if not qa_report.passed:
            failed_names = [c.name for c in qa_report.checks if c.status == "fail"]
            raise FFmpegRenderError(f"Rendered video failed QA checks: {failed_names}")

        os.replace(temp_mp4, resolved_out)
        thumb_path = _extract_thumbnail(
            ffmpeg_path, resolved_out, resolved_out.with_suffix(".jpg"), qa_report.probe.duration
        )
        final_qa = qa_report.model_copy(
            update={"probe": qa_report.probe.model_copy(update={"path": resolved_out})}
        )
        return AnimationRenderResult(
            output_path=resolved_out,
            thumbnail_path=thumb_path,
            storyboard_id=synced_sb.id,
            character_id=character.id,
            video_style=synced_sb.video_style.value,
            aspect_ratio=synced_sb.aspect_ratio.value,
            encoder_used=encoder,
            fallback_used=fallback_used,
            voice_engine=voice_engine,
            voice_expressive=voice_expressive,
            total_frames=total_frames,
            production_profile=ProductionProfile.OFFLINE_PREVIEW.value,
            target_duration_seconds=final_qa.target_duration_seconds,
            actual_duration_seconds=final_qa.actual_duration_seconds,
            duration_delta_seconds=final_qa.duration_delta_seconds,
            duration_within_tolerance=final_qa.duration_within_tolerance,
            qa=final_qa,
        )
    except Exception:
        if temp_mp4.exists():
            temp_mp4.unlink(missing_ok=True)
        raise
    finally:
        temp_srt.unlink(missing_ok=True)
        if temp_wav is not None:
            temp_wav.unlink(missing_ok=True)
