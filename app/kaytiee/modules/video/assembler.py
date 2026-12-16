"""Studio Timeline Assembler: Character Lock -> Keyframes -> Motion/Omni Clips -> Master MP4.

Orchestrates the full 5-stage KaaS production pipeline:
1. Human Approval & PermissionManager gate.
2. Character Reference Sheet lock + per-scene 2D Keyframe generation (`ImageProvider`).
3. Per-scene clip generation (`FFmpegMotionVideoProvider` or `GeminiOmniVideoProvider`).
4. Expressive Voice synthesis (`GeminiTTSProvider` / offline SAPI) + UTF-8 SRT sync.
5. Master FFmpeg assembly (concat + optional Upper-Third Hook Banner + Lower-Third Subtitles
   + audio mastering + NVENC/CPU encoding + Video QA + thumbnail).
"""

from __future__ import annotations

import os
import re
import shutil
import textwrap
from pathlib import Path
from uuid import uuid4

from pydantic import BaseModel, Field

from kaytiee.config.settings import Settings, VideoEncoderPreference
from kaytiee.core.errors import (
    AIAuthError,
    AIError,
    AINetworkError,
    AIRateLimitError,
    AIResponseError,
    FFmpegRenderError,
    InvalidTransitionError,
)
from kaytiee.core.logging import get_logger
from kaytiee.core.permissions import PermissionManager, PermissionTier
from kaytiee.models.review import Actor, ActorKind
from kaytiee.modules.animation.character_library import resolve_character_reference_paths
from kaytiee.modules.animation.rasterizer import render_scene_frame_rgb24
from kaytiee.modules.animation.renderer import (
    _extract_thumbnail,
    _sync_storyboard_to_audio_duration,
)
from kaytiee.modules.animation.schemas import (
    AspectRatio,
    CharacterSpec,
    RenderMode,
    Storyboard,
    StoryboardScene,
)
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
from kaytiee.providers.media.image import (
    MAX_REFERENCE_IMAGES,
    GeminiImageProvider,
    ImageGenerationRequest,
    ImageProvider,
    MockImageProvider,
    _encode_rgb_png,
    build_character_sheet_prompt,
    build_scene_keyframe_prompt,
)
from kaytiee.providers.media.video import (
    FFmpegMotionVideoProvider,
    GeminiOmniVideoProvider,
    VideoClipRequest,
    VideoProvider,
)
from kaytiee.services.environment import list_encoders, run_command

log = get_logger("video.assembler")

_IMAGE_PROVIDER_ERRORS = (AIRateLimitError, AIAuthError, AINetworkError, AIResponseError)
_BACKGROUND_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".webp"})
_TOKEN_RE = re.compile(r"[a-z0-9]+")


def select_local_background(
    backgrounds_dir: Path,
    prompt: str,
    *,
    scene_index: int = 1,
) -> Path | None:
    """Select a local background image from `backgrounds_dir` by keyword or round-robin.

    Returns `None` when the directory does not exist or contains no supported image files.
    """
    if not backgrounds_dir.is_dir():
        return None
    candidates = sorted(
        p
        for p in backgrounds_dir.iterdir()
        if p.is_file() and p.suffix.lower() in _BACKGROUND_SUFFIXES
    )
    if not candidates:
        return None

    prompt_tokens = {tok for tok in _TOKEN_RE.findall(prompt.lower()) if len(tok) >= 3}
    best_path: Path | None = None
    best_score = 0
    for path in candidates:
        stem_tokens = {tok for tok in _TOKEN_RE.findall(path.stem.lower()) if len(tok) >= 3}
        score = len(prompt_tokens & stem_tokens)
        if score > best_score:
            best_score = score
            best_path = path

    if best_path is not None:
        return best_path
    return candidates[(max(1, scene_index) - 1) % len(candidates)]


def resolve_scene_background_or_keyframe(
    *,
    image_provider: ImageProvider,
    request: ImageGenerationRequest,
    target_path: Path,
    backgrounds_dir: Path,
    scene_index: int = 1,
) -> tuple[Path | None, bool]:
    """Generate a scene keyframe via `image_provider` with graceful fallback on provider errors.

    Returns `(resolved_path, used_fallback)`. When `image_provider` fails and `backgrounds_dir`
    is empty, returns `(None, True)` so callers can cleanly render `BackgroundTheme` via
    `rasterizer.py`.
    """
    try:
        res = image_provider.generate_image(request, target_path)
        return res.image_path, False
    except _IMAGE_PROVIDER_ERRORS as exc:
        log.warning(
            "image provider unavailable, falling back to local background cache",
            extra={
                "scene_index": scene_index,
                "provider": image_provider.provider_name,
                "reason": str(exc),
            },
        )
        local_bg = select_local_background(
            backgrounds_dir,
            request.prompt,
            scene_index=scene_index,
        )
        return local_bg, True


def _render_rasterizer_fallback_keyframe(
    *,
    scene: StoryboardScene,
    character: CharacterSpec,
    aspect_ratio: AspectRatio,
    target_path: Path,
    secondary_character: CharacterSpec | None = None,
) -> Path:
    """Render a clean 2D `BackgroundTheme` fallback frame via `rasterizer.py`."""
    internal_w, internal_h = aspect_ratio.internal_dimensions()
    raw_rgb = render_scene_frame_rgb24(
        scene=scene,
        character=character,
        scene_progress=0.45,
        total_progress=0.5,
        time_seconds=max(0.5, scene.scene_index * 1.5),
        width=internal_w,
        height=internal_h,
        secondary_character=secondary_character,
    )
    target_path.parent.mkdir(parents=True, exist_ok=True)
    target_path.write_bytes(_encode_rgb_png(internal_w, internal_h, raw_rgb))
    return target_path


class StudioAssemblyResult(BaseModel):
    """Verified result of a multi-stage Studio video render."""

    output_path: Path
    thumbnail_path: Path | None = None
    storyboard_id: str
    character_id: str
    render_mode: str
    image_provider: str
    video_provider: str
    image_model: str = ""
    video_model: str = ""
    tts_model: str | None = None
    image_fallback_scenes: int = 0
    video_fallback_scenes: int = 0
    fallback_reasons: list[str] = Field(default_factory=list)
    pipeline_log: list[dict[str, object]] = Field(default_factory=list)
    identity_source: str = "vector_metadata_fallback"
    character_reference_path: Path | None = None
    character_reference_paths: list[Path] = Field(default_factory=list)
    environment_reference_path: Path | None = None
    reference_images_used_count: int = 0
    reference_supported_by_image_provider: bool = False
    reference_supported_by_video_provider: bool = False
    keyframe_paths: list[Path] = Field(default_factory=list)
    clip_paths: list[Path] = Field(default_factory=list)
    encoder_used: str
    encoder_fallback_used: bool = False
    voice_engine: str
    voice_expressive: bool = False
    qa: VideoQAReport


def _format_hook_banner_lines(text: str, max_chars: int = 22) -> str:
    """Wrap an upper-third short-form hook banner into 1-2 bold uppercase lines."""
    cleaned = " ".join(text.split()).strip().upper()
    if not cleaned:
        return ""
    lines = textwrap.wrap(cleaned, width=max_chars, break_long_words=False)[:2]
    return "\n".join(lines)


def _resolve_drawtext_font_arg() -> str:
    """Return a Windows-safe `fontfile=` option for FFmpeg `drawtext` when system fonts exist."""
    candidates = (
        Path("C:/Windows/Fonts/arialbd.ttf"),
        Path("C:/Windows/Fonts/arial.ttf"),
        Path("C:/Windows/Fonts/segoeui.ttf"),
    )
    for font_path in candidates:
        if font_path.is_file():
            return f"fontfile='{escape_ffmpeg_filter_path(font_path)}':"
    return "font=Arial:"


def build_studio_assembly_command(
    *,
    ffmpeg_path: str,
    clip_paths: list[Path],
    audio_path: Path,
    bgm_path: Path | None,
    subtitle_path: Path,
    hook_banner_file: Path | None,
    output: OutputConfig,
    encoder: str,
    target_output_path: Path,
) -> list[str]:
    """Build the FFmpeg command to assemble per-scene clips + hook banner + subtitles + audio."""
    args: list[str] = [ffmpeg_path, "-hide_banner", "-y", "-v", "error"]
    for clip in clip_paths:
        args.extend(["-i", str(clip)])

    voice_idx = len(clip_paths)
    args.extend(["-i", str(audio_path)])

    bgm_idx: int | None = None
    if bgm_path is not None:
        bgm_idx = voice_idx + 1
        args.extend(["-stream_loop", "-1", "-i", str(bgm_path)])

    chains: list[str] = []
    norm_labels: list[str] = []
    for idx in range(len(clip_paths)):
        lbl = f"v{idx}"
        chains.append(
            f"[{idx}:v]scale={output.width}:{output.height}:force_original_aspect_ratio=increase,"
            f"crop={output.width}:{output.height},setsar=1,fps={output.fps},"
            f"format={output.pixel_format}[{lbl}]"
        )
        norm_labels.append(f"[{lbl}]")

    if len(norm_labels) == 1:
        cur = "v0"
    else:
        chains.append(f"{''.join(norm_labels)}concat=n={len(norm_labels)}:v=1:a=0[vcat]")
        cur = "vcat"

    if hook_banner_file is not None:
        escaped_banner = escape_ffmpeg_filter_path(hook_banner_file)
        font_arg = _resolve_drawtext_font_arg()
        font_size = max(36, round(output.width * 0.056))
        y_pos = round(output.height * 0.095)
        chains.append(
            f"[{cur}]drawtext={font_arg}textfile='{escaped_banner}':"
            f"fontcolor=white:fontsize={font_size}:borderw=5:bordercolor=black:"
            f"shadowcolor=black@0.7:shadowx=3:shadowy=3:"
            f"x=(w-text_w)/2:y={y_pos}:line_spacing=10[vhook]"
        )
        cur = "vhook"

    escaped_sub = escape_ffmpeg_filter_path(subtitle_path)
    chains.append(
        f"[{cur}]subtitles=filename='{escaped_sub}':charenc=UTF-8:"
        f"force_style='{_SUBTITLE_STYLE}'[vout]"
    )

    audio_filter, audio_label = build_audio_mastering_filter(
        voice_input_idx=voice_idx,
        bgm_input_idx=bgm_idx,
    )
    chains.append(audio_filter)

    args.extend(
        [
            "-filter_complex",
            ";".join(chains),
            "-map",
            "[vout]",
            "-map",
            audio_label,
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


def _resolve_image_provider(
    settings: Settings,
    image_provider: ImageProvider | None,
    *,
    use_live_gemini: bool,
) -> ImageProvider:
    if image_provider is not None:
        return image_provider
    if use_live_gemini:
        if settings.gemini_api_key is None:
            raise AIAuthError(
                "Đã bật AI Production (Live Gemini) nhưng chưa cấu hình Gemini API Key (BYOK). "
                "Không tự động fallback sang Mock."
            )
        return GeminiImageProvider(
            api_key=settings.gemini_api_key,
            model=settings.gemini_image_model,
            base_url=settings.gemini_api_base_url,
            timeout_seconds=min(settings.media_timeout_seconds, 180.0),
        )
    return MockImageProvider()


def _resolve_video_provider(
    settings: Settings,
    render_mode: RenderMode,
    video_provider: VideoProvider | None,
    *,
    ffmpeg_path: str,
    use_live_gemini: bool,
) -> VideoProvider:
    if video_provider is not None:
        return video_provider
    if render_mode is RenderMode.OMNI_VIDEO and use_live_gemini:
        if settings.gemini_api_key is None:
            raise AIAuthError(
                "Đã chọn Gemini Omni Video (Live AI) nhưng chưa cấu hình Gemini API Key (BYOK). "
                "Không tự động fallback sang FFmpeg Motion."
            )
        return GeminiOmniVideoProvider(
            api_key=settings.gemini_api_key,
            model=settings.gemini_video_model,
            base_url=settings.gemini_api_base_url,
            timeout_seconds=settings.media_timeout_seconds,
        )
    return FFmpegMotionVideoProvider(ffmpeg_path=ffmpeg_path)


def assemble_studio_video(
    storyboard: Storyboard,
    character: CharacterSpec,
    settings: Settings,
    *,
    output_path: Path,
    render_mode: RenderMode = RenderMode.KEYFRAME_MOTION,
    secondary_character: CharacterSpec | None = None,
    environment_image_path: Path | None = None,
    voice_profile: VoiceProfile | None = None,
    audio_path: Path | None = None,
    bgm_path: Path | None = None,
    hook_banner_text: str | None = None,
    output_config: OutputConfig | None = None,
    image_provider: ImageProvider | None = None,
    video_provider: VideoProvider | None = None,
    use_live_gemini: bool = False,
    require_approved: bool = True,
    allow_voice_fallback: bool = True,
    allow_image_fallback: bool = True,
    allow_video_fallback: bool = True,
    actor: Actor | None = None,
) -> StudioAssemblyResult:
    """Execute the 5-stage KaaS Studio pipeline (Character Lock -> Keyframes -> Video -> QA)."""
    workspace_root = settings.home.resolve()
    settings.ensure_directories()

    perm = PermissionManager(workspace_root)
    if require_approved and not storyboard.is_approved:
        raise InvalidTransitionError(
            f"Storyboard '{storyboard.id}' is in status '{storyboard.status}'. "
            "Human approval is required before rendering production video."
        )
    perm.authorize(
        action="assemble_studio_video",
        tier=PermissionTier.PRODUCTION_ACTION,
        actor=actor or Actor(kind=ActorKind.HUMAN, name="operator"),
        human_approved=storyboard.is_approved or not require_approved,
        note=f"Assemble storyboard {storyboard.id} ({render_mode.value})",
    )

    resolved_out = resolve_output_video_path(workspace_root, output_path)
    resolved_out.parent.mkdir(parents=True, exist_ok=True)
    target_w, target_h = storyboard.aspect_ratio.dimensions()
    out_cfg = output_config or OutputConfig(
        width=target_w, height=target_h, fps=24, encoder=settings.video_encoder
    )

    ffmpeg_path = shutil.which(settings.ffmpeg_path)
    ffprobe_path = shutil.which(settings.ffprobe_path)
    if not ffmpeg_path or not ffprobe_path:
        raise FFmpegRenderError("FFmpeg or ffprobe executable not found on PATH.")

    available = list_encoders(ffmpeg_path, run_command)
    if out_cfg.encoder is VideoEncoderPreference.CPU:
        encoder, allow_enc_fallback = "libx264", False
    elif out_cfg.encoder is VideoEncoderPreference.NVENC:
        encoder, allow_enc_fallback = "h264_nvenc", False
    else:
        encoder = "h264_nvenc" if "h264_nvenc" in available else "libx264"
        allow_enc_fallback = encoder == "h264_nvenc" and "libx264" in available

    img_prov = _resolve_image_provider(settings, image_provider, use_live_gemini=use_live_gemini)
    vid_prov = _resolve_video_provider(
        settings,
        render_mode,
        video_provider,
        ffmpeg_path=ffmpeg_path,
        use_live_gemini=use_live_gemini,
    )
    motion_fallback = FFmpegMotionVideoProvider(ffmpeg_path=ffmpeg_path)

    token = uuid4().hex[:12]
    work_dir = settings.temp_dir / f"studio_{storyboard.id[:8]}_{token}"
    work_dir.mkdir(parents=True, exist_ok=True)
    temp_mp4 = resolved_out.with_name(f".{resolved_out.stem}.{token}.tmp.mp4")
    temp_srt = work_dir / "subtitles.srt"
    temp_banner: Path | None = None
    temp_wav: Path | None = None
    voice_expressive = False
    enc_fallback_used = False
    image_fallback_scenes = 0
    video_fallback_scenes = 0
    fallback_reasons: list[str] = []
    pipeline_log: list[dict[str, object]] = []
    tts_model_used: str | None = None
    synced_sb = storyboard

    def _log_step(
        step: str,
        *,
        status: str,
        provider: str,
        model: str,
        detail: str = "",
        fallback: bool = False,
    ) -> None:
        entry: dict[str, object] = {
            "step": step,
            "status": status,
            "provider": provider,
            "model": model,
            "fallback": fallback,
            "detail": detail,
        }
        pipeline_log.append(entry)
        log.info("studio pipeline step", extra=entry)

    try:
        # 1. Voice synthesis & duration sync
        if audio_path is not None:
            active_audio = perm.assert_safe_workspace_path(audio_path)
            voice_engine = "user_audio"
            _log_step("voice_tts", status="ok", provider="user_audio", model="uploaded_audio")
        elif voice_profile is not None:
            temp_wav = work_dir / "voice.wav"
            plan = build_direction_plan_from_storyboard(storyboard)
            if voice_profile.provider == "gemini_tts" and settings.gemini_api_key is not None:
                selected_tts_model = settings.gemini_tts_model or voice_profile.model
                try:
                    tts = GeminiTTSProvider(
                        api_key=settings.gemini_api_key,
                        model=selected_tts_model,
                        base_url=settings.gemini_api_base_url,
                        timeout_seconds=max(settings.ai_timeout_seconds, 60.0),
                    )
                    synth = tts.synthesize(plan, voice_profile, temp_wav)
                    active_audio = synth.wav_path
                    voice_engine = f"{synth.provider}:{synth.voice_name}"
                    tts_model_used = selected_tts_model
                    voice_expressive = synth.expressive
                    synced_sb = _sync_storyboard_to_audio_duration(
                        storyboard, synth.duration_seconds
                    )
                    _log_step(
                        "voice_tts",
                        status="ok",
                        provider=synth.provider,
                        model=selected_tts_model,
                        detail=f"duration={synth.duration_seconds:.2f}s",
                    )
                except AIError as exc:
                    if not allow_voice_fallback:
                        raise
                    reason = (
                        f"Gemini TTS ({selected_tts_model}) lỗi: {exc}; chuyển sang Windows SAPI."
                    )
                    fallback_reasons.append(reason)
                    log.warning(
                        "gemini tts unavailable in studio assembly, falling back to sapi",
                        extra={"model": selected_tts_model, "err": str(exc)},
                    )
                    synth = WindowsSAPITTSProvider().synthesize(plan, voice_profile, temp_wav)
                    active_audio = synth.wav_path
                    voice_engine = synth.provider
                    tts_model_used = "windows-sapi-offline"
                    _log_step(
                        "voice_tts",
                        status="fallback",
                        provider=synth.provider,
                        model="windows-sapi-offline",
                        detail=reason,
                        fallback=True,
                    )
            else:
                synth = WindowsSAPITTSProvider().synthesize(plan, voice_profile, temp_wav)
                active_audio = synth.wav_path
                voice_engine = synth.provider
                tts_model_used = "windows-sapi-offline"
                _log_step(
                    "voice_tts",
                    status="ok",
                    provider=synth.provider,
                    model="windows-sapi-offline",
                )
        else:
            temp_wav = work_dir / "voice.wav"
            narration_text = " ".join(s.narration for s in storyboard.scenes)
            active_audio, voice_engine = synthesize_voiceover_local(
                narration_text,
                temp_wav,
                fallback_duration_seconds=storyboard.total_duration_seconds,
            )
            tts_model_used = "local-sapi-default"
            _log_step("voice_tts", status="ok", provider=voice_engine, model="local-sapi-default")

        # 2. Character Identity Lock
        # Priority 1: User-uploaded reference images (primary first, then secondary refs).
        # Priority 2: Cached or AI-generated character sheet if NO uploaded references exist.
        # Priority 3: Vector/SVG metadata fallback when image generation is unavailable.
        uploaded_refs = resolve_character_reference_paths(
            character, settings.storage_root, max_count=MAX_REFERENCE_IMAGES
        )
        char_ref_path: Path | None = None
        ref_list: list[Path] = []
        identity_source = "vector_metadata_fallback"

        if uploaded_refs:
            char_ref_path = uploaded_refs[0]
            ref_list = list(uploaded_refs)
            identity_source = "uploaded_references"
        else:
            ref_target = settings.storage_root / "characters" / f"{character.id}_ref.png"
            if ref_target.is_file():
                char_ref_path = ref_target
                ref_list = [ref_target]
                identity_source = "ai_character_sheet"
            else:
                ref_req = ImageGenerationRequest(
                    prompt=build_character_sheet_prompt(character),
                    aspect_ratio="1:1",
                )
                try:
                    ref_res = img_prov.generate_image(ref_req, ref_target)
                    char_ref_path = ref_res.image_path
                    ref_list = [char_ref_path]
                    identity_source = "ai_character_sheet"
                except _IMAGE_PROVIDER_ERRORS as exc:
                    log.warning(
                        "character reference generation unavailable, continuing without ref lock",
                        extra={
                            "character_id": character.id,
                            "provider": img_prov.provider_name,
                            "reason": str(exc),
                        },
                    )
                    char_ref_path = None
                    ref_list = []

        if secondary_character is not None and len(ref_list) < MAX_REFERENCE_IMAGES:
            sec_refs = resolve_character_reference_paths(
                secondary_character,
                settings.storage_root,
                max_count=MAX_REFERENCE_IMAGES - len(ref_list),
            )
            for sr in sec_refs:
                if sr not in ref_list and len(ref_list) < MAX_REFERENCE_IMAGES:
                    ref_list.append(sr)

        resolved_env_ref: Path | None = None
        if environment_image_path is not None and environment_image_path.is_file():
            resolved_env_ref = environment_image_path.resolve()
            if resolved_env_ref not in ref_list and len(ref_list) < MAX_REFERENCE_IMAGES:
                ref_list.append(resolved_env_ref)

        _log_step(
            "character_identity_lock",
            status="ok",
            provider=img_prov.provider_name,
            model=img_prov.model_name,
            detail=(
                f"identity_source={identity_source}, refs={len(ref_list)}, "
                f"env_ref={resolved_env_ref.name if resolved_env_ref else 'none'}"
            ),
        )

        # 3. Per-scene 2D Keyframes + Video Clips
        keyframe_paths: list[Path] = []
        clip_paths: list[Path] = []

        for scene in synced_sb.scenes:
            kf_path: Path | None = None
            if scene.keyframe_image_path:
                cand_kf = Path(scene.keyframe_image_path)
                if not cand_kf.is_absolute():
                    cand_kf = workspace_root / cand_kf
                if cand_kf.is_file():
                    kf_path = cand_kf

            scene_prompt = build_scene_keyframe_prompt(
                scene,
                character,
                style_hint=storyboard.custom_style_prompt,
                secondary_character=secondary_character,
                reference_count=len(ref_list),
            )
            if resolved_env_ref is not None:
                scene_prompt = (
                    f"{scene_prompt} Place the character naturally inside the attached "
                    "environment/background reference image, matching its lighting, "
                    "perspective, shadows, and color mood."
                )
            if kf_path is None:
                kf_target = work_dir / f"scene_{scene.scene_index:02d}_keyframe.png"
                if not allow_image_fallback:
                    kf_res = img_prov.generate_image(
                        ImageGenerationRequest(
                            prompt=scene_prompt,
                            aspect_ratio=synced_sb.aspect_ratio.value,
                            reference_image_paths=ref_list,
                        ),
                        kf_target,
                    )
                    kf_path = kf_res.image_path
                    _log_step(
                        f"scene_{scene.scene_index:02d}_image",
                        status="ok",
                        provider=kf_res.provider,
                        model=kf_res.model,
                        detail=f"refs={len(ref_list)}",
                    )
                else:
                    kf_path, used_img_fb = resolve_scene_background_or_keyframe(
                        image_provider=img_prov,
                        request=ImageGenerationRequest(
                            prompt=scene_prompt,
                            aspect_ratio=synced_sb.aspect_ratio.value,
                            reference_image_paths=ref_list,
                        ),
                        target_path=kf_target,
                        backgrounds_dir=settings.backgrounds_dir,
                        scene_index=scene.scene_index,
                    )
                    if used_img_fb:
                        image_fallback_scenes += 1
                        fb_reason = (
                            f"Cảnh {scene.scene_index}: Image provider "
                            f"{img_prov.provider_name}:{img_prov.model_name} thất bại, "
                            "chuyển sang ảnh nền cục bộ/vector."
                        )
                        fallback_reasons.append(fb_reason)
                        _log_step(
                            f"scene_{scene.scene_index:02d}_image",
                            status="fallback",
                            provider="local_background_fallback",
                            model="rasterizer-or-local-bg",
                            detail=fb_reason,
                            fallback=True,
                        )
                    else:
                        _log_step(
                            f"scene_{scene.scene_index:02d}_image",
                            status="ok",
                            provider=img_prov.provider_name,
                            model=img_prov.model_name,
                            detail=f"refs={len(ref_list)}",
                        )
                    if kf_path is None:
                        kf_path = _render_rasterizer_fallback_keyframe(
                            scene=scene,
                            character=character,
                            aspect_ratio=synced_sb.aspect_ratio,
                            target_path=kf_target,
                            secondary_character=secondary_character,
                        )
            keyframe_paths.append(kf_path)

            clip_target = work_dir / f"scene_{scene.scene_index:02d}_clip.mp4"
            clip_req = VideoClipRequest(
                prompt=scene_prompt,
                first_frame_path=kf_path,
                reference_image_paths=ref_list,
                duration_seconds=scene.duration_seconds,
                aspect_ratio=synced_sb.aspect_ratio.value,
                resolution="720p",
                camera=scene.camera,
                width=out_cfg.width,
                height=out_cfg.height,
                fps=out_cfg.fps,
            )
            try:
                clip_res = vid_prov.generate_clip(clip_req, clip_target)
                clip_paths.append(clip_res.clip_path)
                _log_step(
                    f"scene_{scene.scene_index:02d}_video",
                    status="ok",
                    provider=clip_res.provider,
                    model=clip_res.model,
                    detail=f"duration={clip_res.duration_seconds:.1f}s",
                )
            except AIError as exc:
                if not allow_video_fallback or isinstance(vid_prov, FFmpegMotionVideoProvider):
                    raise
                vid_reason = (
                    f"Cảnh {scene.scene_index}: Video model "
                    f"{vid_prov.provider_name}:{vid_prov.model_name} lỗi ({exc}); "
                    "chuyển sang FFmpeg Motion."
                )
                fallback_reasons.append(vid_reason)
                log.warning(
                    "omni video failed for scene, falling back to ffmpeg motion",
                    extra={
                        "scene": scene.scene_index,
                        "model": vid_prov.model_name,
                        "err": str(exc),
                    },
                )
                fb_res = motion_fallback.generate_clip(clip_req, clip_target)
                clip_paths.append(fb_res.clip_path)
                video_fallback_scenes += 1
                _log_step(
                    f"scene_{scene.scene_index:02d}_video",
                    status="fallback",
                    provider=fb_res.provider,
                    model=fb_res.model,
                    detail=vid_reason,
                    fallback=True,
                )

        # 4. Subtitles & optional Upper-Third Hook Banner
        write_storyboard_srt(synced_sb, temp_srt)
        banner_str = _format_hook_banner_lines(hook_banner_text or synced_sb.hook_banner or "")
        if banner_str:
            temp_banner = work_dir / "hook_banner.txt"
            temp_banner.write_text(banner_str, encoding="utf-8", newline="\n")

        active_bgm = perm.assert_safe_workspace_path(bgm_path) if bgm_path is not None else None

        # 5. Master FFmpeg Assembly + QA
        cmd = build_studio_assembly_command(
            ffmpeg_path=ffmpeg_path,
            clip_paths=clip_paths,
            audio_path=active_audio,
            bgm_path=active_bgm,
            subtitle_path=temp_srt,
            hook_banner_file=temp_banner,
            output=out_cfg,
            encoder=encoder,
            target_output_path=temp_mp4,
        )
        proc = run_command(cmd, 300)
        if (
            proc.returncode != 0
            and encoder == "h264_nvenc"
            and allow_enc_fallback
            and is_encoder_error(proc.stderr)
        ):
            log.warning("nvenc failed during studio assembly, falling back to libx264")
            temp_mp4.unlink(missing_ok=True)
            encoder = "libx264"
            enc_fallback_used = True
            cmd = build_studio_assembly_command(
                ffmpeg_path=ffmpeg_path,
                clip_paths=clip_paths,
                audio_path=active_audio,
                bgm_path=active_bgm,
                subtitle_path=temp_srt,
                hook_banner_file=temp_banner,
                output=out_cfg,
                encoder=encoder,
                target_output_path=temp_mp4,
            )
            proc = run_command(cmd, 300)

        if proc.returncode != 0:
            raise FFmpegRenderError(
                f"Studio master assembly failed ({encoder}, exit {proc.returncode}): "
                f"{proc.stderr.strip()}"
            )

        qa_report = run_video_qa(
            temp_mp4,
            out_cfg,
            require_audio=True,
            ffmpeg_path=ffmpeg_path,
            ffprobe_path=ffprobe_path,
        )
        if not qa_report.passed:
            failed_names = [c.name for c in qa_report.checks if c.status == "fail"]
            raise FFmpegRenderError(f"Studio assembled video failed QA checks: {failed_names}")

        os.replace(temp_mp4, resolved_out)
        thumb_path = _extract_thumbnail(
            ffmpeg_path, resolved_out, resolved_out.with_suffix(".jpg"), qa_report.probe.duration
        )
        final_qa = qa_report.model_copy(
            update={"probe": qa_report.probe.model_copy(update={"path": resolved_out})}
        )
        _log_step(
            "ffmpeg_assembly",
            status="fallback" if enc_fallback_used else "ok",
            provider="local_ffmpeg",
            model=encoder,
            detail=f"clips={len(clip_paths)}, duration={final_qa.probe.duration:.2f}s",
            fallback=enc_fallback_used,
        )
        return StudioAssemblyResult(
            output_path=resolved_out,
            thumbnail_path=thumb_path,
            storyboard_id=synced_sb.id,
            character_id=character.id,
            render_mode=render_mode.value,
            image_provider=f"{img_prov.provider_name}:{img_prov.model_name}",
            video_provider=f"{vid_prov.provider_name}:{vid_prov.model_name}",
            image_model=img_prov.model_name,
            video_model=vid_prov.model_name,
            tts_model=tts_model_used,
            image_fallback_scenes=image_fallback_scenes,
            video_fallback_scenes=video_fallback_scenes,
            fallback_reasons=fallback_reasons,
            pipeline_log=pipeline_log,
            identity_source=identity_source,
            character_reference_path=char_ref_path,
            character_reference_paths=ref_list,
            environment_reference_path=resolved_env_ref,
            reference_images_used_count=len(ref_list),
            reference_supported_by_image_provider=img_prov.supports_reference_images,
            reference_supported_by_video_provider=vid_prov.supports_reference_images,
            keyframe_paths=keyframe_paths,
            clip_paths=clip_paths,
            encoder_used=encoder,
            encoder_fallback_used=enc_fallback_used,
            voice_engine=voice_engine,
            voice_expressive=voice_expressive,
            qa=final_qa,
        )
    except Exception:
        temp_mp4.unlink(missing_ok=True)
        raise
