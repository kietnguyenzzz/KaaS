"""Lightweight Essential Video Edit (rough-cut) engine built on KaaS's FFmpeg stack.

Reuses `command.py` (encoder args, scale/pad, subtitle style, NVENC error classification),
`pipeline.py` (executable & encoder resolution), `subtitles.py` (SRT time formatting),
`paths.py` (workspace path validation & filter escaping), and `validator.py` (ffprobe QA).
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from uuid import uuid4

from kaytiee.config.settings import Settings, VideoEncoderPreference
from kaytiee.core.errors import EncoderError, FFmpegRenderError, VideoInputError
from kaytiee.core.logging import get_logger
from kaytiee.modules.video.command import (
    _SUBTITLE_STYLE,
    _encoder_args,
    build_scale_pad_filter,
    is_encoder_error,
)
from kaytiee.modules.video.edit_schemas import (
    MAX_SEGMENTS_PER_PROJECT,
    EditAudioMix,
    EditCaption,
    EditFitMode,
    EditFraming,
    EditProject,
    EditRenderMode,
    EditSegment,
    LogoPosition,
)
from kaytiee.modules.video.paths import (
    escape_ffmpeg_filter_path,
    resolve_output_video_path,
    validate_audio_path,
    validate_media_asset_path,
)
from kaytiee.modules.video.pipeline import (
    _cleanup_file,
    _resolve_executable,
    _run_ffmpeg,
    _select_initial_encoder,
)
from kaytiee.modules.video.schemas import AssetKind, OutputConfig, RenderResult
from kaytiee.modules.video.subtitles import _format_srt_time
from kaytiee.modules.video.validator import probe_video, validate_video_output
from kaytiee.services.environment import Runner, run_command

log = get_logger("video.editor")


# -------------------- Pure Timeline Operations --------------------


def _reindex_orders(segments: list[EditSegment]) -> list[EditSegment]:
    return [seg.model_copy(update={"order": idx}) for idx, seg in enumerate(segments)]


def split_segment_at(
    segments: list[EditSegment],
    segment_id: str,
    split_ms: int,
) -> list[EditSegment]:
    """Split 1 segment into 2 contiguous segments at `split_ms` (strictly inside bounds)."""
    ordered = [
        seg for _, seg in sorted(enumerate(segments), key=lambda item: (item[1].order, item[0]))
    ]
    target_idx = next((i for i, s in enumerate(ordered) if s.id == segment_id), None)
    if target_idx is None:
        raise ValueError(f"Segment {segment_id!r} not found")
    if len(ordered) + 1 > MAX_SEGMENTS_PER_PROJECT:
        raise ValueError(
            f"Cannot split segment: project would exceed limit of {MAX_SEGMENTS_PER_PROJECT}"
        )

    seg = ordered[target_idx]
    if not (seg.start_ms < split_ms < seg.end_ms):
        raise ValueError(
            f"split_ms={split_ms} must be strictly inside ({seg.start_ms}, {seg.end_ms})"
        )

    left_label = f"{seg.label} (1)" if seg.label else None
    right_label = f"{seg.label} (2)" if seg.label else None
    left = seg.model_copy(update={"end_ms": split_ms, "label": left_label})
    right = seg.model_copy(
        update={
            "id": f"seg_{uuid4().hex[:8]}",
            "start_ms": split_ms,
            "label": right_label,
        }
    )
    updated = [*ordered[:target_idx], left, right, *ordered[target_idx + 1 :]]
    return _reindex_orders(updated)


def toggle_segment_keep(
    segments: list[EditSegment],
    segment_id: str,
    *,
    keep: bool | None = None,
) -> list[EditSegment]:
    """Soft-delete (`keep=False`) or restore (`keep=True`) a segment by ID."""
    found = False
    result: list[EditSegment] = []
    for seg in segments:
        if seg.id == segment_id:
            found = True
            next_keep = (not seg.keep) if keep is None else bool(keep)
            result.append(seg.model_copy(update={"keep": next_keep}))
        else:
            result.append(seg)
    if not found:
        raise ValueError(f"Segment {segment_id!r} not found")
    return result


def reorder_segments(
    segments: list[EditSegment],
    ordered_ids: list[str],
) -> list[EditSegment]:
    """Reorder `segments` to match `ordered_ids` and normalize `order` indices."""
    by_id = {seg.id: seg for seg in segments}
    if len(ordered_ids) != len(segments) or set(ordered_ids) != set(by_id):
        raise ValueError("ordered_ids must contain the exact set of existing segment IDs")
    reordered = [by_id[seg_id] for seg_id in ordered_ids]
    return _reindex_orders(reordered)


def move_segment(
    segments: list[EditSegment],
    segment_id: str,
    direction: int,
) -> list[EditSegment]:
    """Move a segment up (`direction < 0`) or down (`direction > 0`) by one position."""
    ordered = [
        seg for _, seg in sorted(enumerate(segments), key=lambda item: (item[1].order, item[0]))
    ]
    idx = next((i for i, s in enumerate(ordered) if s.id == segment_id), None)
    if idx is None:
        raise ValueError(f"Segment {segment_id!r} not found")
    step = -1 if direction < 0 else (1 if direction > 0 else 0)
    target = idx + step
    if step == 0 or target < 0 or target >= len(ordered):
        return _reindex_orders(ordered)
    ordered[idx], ordered[target] = ordered[target], ordered[idx]
    return _reindex_orders(ordered)


# -------------------- Captions & Vietnamese Drawtext --------------------


def build_edit_srt(captions: list[EditCaption]) -> str:
    """Serialize `EditCaption` entries into UTF-8 SRT cues sorted by start timestamp."""
    ordered = sorted(captions, key=lambda c: (c.start_ms, c.end_ms))
    blocks: list[str] = []
    for idx, cap in enumerate(ordered, start=1):
        start_str = _format_srt_time(cap.start_ms / 1000.0)
        end_str = _format_srt_time(cap.end_ms / 1000.0)
        blocks.append(f"{idx}\n{start_str} --> {end_str}\n{cap.text}\n")
    return "\n".join(blocks)


def escape_drawtext_text(text: str) -> str:
    """Escape text for FFmpeg `drawtext=text='...'` preserving UTF-8 Vietnamese characters."""
    cleaned = " ".join(text.replace("\r", " ").replace("\n", " ").split()).strip()
    # Order matters: escape backslash first.
    cleaned = cleaned.replace("\\", "\\\\")
    for ch in (":", "'", "%", ",", ";", "[", "]"):
        cleaned = cleaned.replace(ch, f"\\{ch}")
    return cleaned


def _resolve_drawtext_font_arg() -> str:
    """Return a Windows-safe `fontfile=` option for FFmpeg `drawtext` supporting Vietnamese."""
    candidates = (
        Path("C:/Windows/Fonts/arialbd.ttf"),
        Path("C:/Windows/Fonts/arial.ttf"),
        Path("C:/Windows/Fonts/segoeui.ttf"),
    )
    for font_path in candidates:
        if font_path.is_file():
            return f"fontfile='{escape_ffmpeg_filter_path(font_path)}':"
    return "font=Arial:"


# -------------------- FFmpeg Filtergraph & Command Construction --------------------


def build_framing_filter(output: OutputConfig, fit_mode: EditFitMode) -> str:
    """Build aspect-ratio framing filter (`fit` = scale+pad via command.py, `fill` = scale+crop)."""
    if fit_mode is EditFitMode.FIT:
        return build_scale_pad_filter(output)
    w, h = output.width, output.height
    return (
        f"scale={w}:{h}:force_original_aspect_ratio=increase,"
        f"crop={w}:{h},"
        f"setsar=1,fps={output.fps},format={output.pixel_format}"
    )


def build_edit_output_config(
    project: EditProject,
    mode: EditRenderMode,
    *,
    encoder: VideoEncoderPreference = VideoEncoderPreference.AUTO,
    fps: int = 30,
) -> OutputConfig:
    """Build `OutputConfig` for preview (`540x960` for `9:16`) or final (`1080x1920`)."""
    width, height = project.framing.aspect_ratio.dimensions(mode)
    if mode is EditRenderMode.PREVIEW:
        return OutputConfig(
            width=width,
            height=height,
            fps=fps,
            encoder=encoder,
            nvenc_preset="p3",
            nvenc_cq=26,
            cpu_preset="veryfast",
            cpu_crf=26,
            audio_bitrate="96k",
        )
    return OutputConfig(
        width=width,
        height=height,
        fps=fps,
        encoder=encoder,
        nvenc_preset="p5",
        nvenc_cq=23,
        cpu_preset="medium",
        cpu_crf=23,
        audio_bitrate="128k",
    )


def build_edit_filter_complex(
    segments: list[EditSegment],
    *,
    input_index_by_source: dict[str, int],
    output: OutputConfig,
    framing: EditFraming,
    audio: EditAudioMix,
    source_has_audio: dict[str, bool] | None = None,
    hook_title: str = "",
    hook_textfile: Path | None = None,
    subtitle_path: Path | None = None,
    bgm_input_idx: int | None = None,
    voice_input_idx: int | None = None,
    logo_input_idx: int | None = None,
) -> tuple[str, str, str | None]:
    """Build the single-pass FFmpeg `filter_complex` for an edited timeline.

    Returns `(filter_graph, video_map_label, audio_map_label_or_None)`.
    """
    active = [seg for seg in segments if seg.keep]
    if not active:
        raise VideoInputError("Cannot render edit project with zero kept segments.")

    has_audio_map = source_has_audio if source_has_audio is not None else {}
    any_source_audio = any(has_audio_map.get(seg.source_path, True) for seg in active)
    include_audio = any_source_audio or bgm_input_idx is not None or voice_input_idx is not None

    use_blur_bg = framing.blur_background and framing.fit_mode is EditFitMode.FIT
    framing_filter = build_framing_filter(output, framing.fit_mode)
    chains: list[str] = []
    total_duration_s = 0.0
    w, h = output.width, output.height

    for idx, seg in enumerate(active):
        src_idx = input_index_by_source[seg.source_path]
        start_s = seg.start_ms / 1000.0
        end_s = seg.end_ms / 1000.0
        eff_dur_s = max(0.05, (end_s - start_s) / seg.speed)
        total_duration_s += eff_dur_s

        if use_blur_bg:
            chains.append(
                f"[{src_idx}:v]"
                f"trim=start={start_s:.3f}:end={end_s:.3f},"
                f"setpts=(PTS-STARTPTS)/{seg.speed:.4f},"
                f"fps={output.fps},setsar=1,split[vbg{idx}][vfg{idx}]"
            )
            chains.append(
                f"[vbg{idx}]scale={w}:{h}:force_original_aspect_ratio=increase,"
                f"crop={w}:{h},boxblur=20:5[vbgb{idx}]"
            )
            chains.append(
                f"[vfg{idx}]scale={w}:{h}:force_original_aspect_ratio=decrease[vfgs{idx}]"
            )
            chains.append(
                f"[vbgb{idx}][vfgs{idx}]overlay=(W-w)/2:(H-h)/2,format={output.pixel_format}[v{idx}]"
            )
        else:
            chains.append(
                f"[{src_idx}:v]"
                f"trim=start={start_s:.3f}:end={end_s:.3f},"
                f"setpts=(PTS-STARTPTS)/{seg.speed:.4f},"
                f"{framing_filter}[v{idx}]"
            )

        if include_audio:
            if has_audio_map.get(seg.source_path, True):
                eff_vol = round(seg.volume * audio.clip_volume, 4)
                chains.append(
                    f"[{src_idx}:a]"
                    f"atrim=start={start_s:.3f}:end={end_s:.3f},"
                    f"asetpts=PTS-STARTPTS,"
                    f"atempo={seg.speed:.4f},"
                    f"volume={eff_vol:.4f},"
                    f"aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo[a{idx}]"
                )
            else:
                chains.append(
                    f"anullsrc=channel_layout=stereo:sample_rate=48000,"
                    f"atrim=duration={eff_dur_s:.3f},asetpts=PTS-STARTPTS[a{idx}]"
                )

    n = len(active)
    if n == 1:
        v_cur = "v0"
        a_cur: str | None = "a0" if include_audio else None
    elif include_audio:
        concat_in = "".join(f"[v{i}][a{i}]" for i in range(n))
        chains.append(f"{concat_in}concat=n={n}:v=1:a=1[vcat][acat]")
        v_cur = "vcat"
        a_cur = "acat"
    else:
        concat_in = "".join(f"[v{i}]" for i in range(n))
        chains.append(f"{concat_in}concat=n={n}:v=1:a=0[vcat]")
        v_cur = "vcat"
        a_cur = None

    # Optional corner logo / watermark overlay
    if logo_input_idx is not None:
        logo_w = max(32, round(output.width * framing.logo_scale))
        pad_x = max(12, round(output.width * 0.04))
        pad_y = max(12, round(output.height * 0.04))
        pos_expr = {
            LogoPosition.TOP_LEFT: f"{pad_x}:{pad_y}",
            LogoPosition.TOP_RIGHT: f"W-w-{pad_x}:{pad_y}",
            LogoPosition.BOTTOM_LEFT: f"{pad_x}:H-h-{pad_y}",
            LogoPosition.BOTTOM_RIGHT: f"W-w-{pad_x}:H-h-{pad_y}",
        }[framing.logo_position]
        chains.append(
            f"[{logo_input_idx}:v]scale={logo_w}:-1,format=rgba,"
            f"colorchannelmixer=aa={framing.logo_opacity:.2f}[vlogo]"
        )
        chains.append(f"[{v_cur}][vlogo]overlay={pos_expr},format={output.pixel_format}[vmark]")
        v_cur = "vmark"

    # Safe-zone top hook title (UTF-8 Vietnamese)
    cleaned_hook = hook_title.strip()
    if hook_textfile is not None or cleaned_hook:
        font_arg = _resolve_drawtext_font_arg()
        font_size = max(24, round(output.width * 0.052))
        y_pos = round(output.height * 0.085)
        if hook_textfile is not None:
            escaped_file = escape_ffmpeg_filter_path(hook_textfile)
            text_opt = f"textfile='{escaped_file}'"
        else:
            text_opt = f"text='{escape_drawtext_text(cleaned_hook)}'"
        chains.append(
            f"[{v_cur}]drawtext={font_arg}{text_opt}:"
            f"fontcolor=white:fontsize={font_size}:borderw=4:bordercolor=black:"
            f"shadowcolor=black@0.7:shadowx=2:shadowy=2:"
            f"x=(w-text_w)/2:y={y_pos}[vhook]"
        )
        v_cur = "vhook"

    # Burned-in UTF-8 SRT captions
    if subtitle_path is not None:
        escaped_sub = escape_ffmpeg_filter_path(subtitle_path)
        chains.append(
            f"[{v_cur}]subtitles=filename='{escaped_sub}':charenc=UTF-8:"
            f"force_style='{_SUBTITLE_STYLE}'[vsub]"
        )
        v_cur = "vsub"

    # Mix optional BGM and/or voiceover tracks
    if include_audio and a_cur is not None:
        mix_labels: list[str] = [f"[{a_cur}]"]
        if bgm_input_idx is not None:
            chains.append(
                f"[{bgm_input_idx}:a]"
                f"atrim=duration={total_duration_s:.3f},asetpts=PTS-STARTPTS,"
                f"volume={audio.bgm_volume:.4f},"
                f"aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo[abgm]"
            )
            mix_labels.append("[abgm]")
        if voice_input_idx is not None:
            chains.append(
                f"[{voice_input_idx}:a]"
                f"atrim=duration={total_duration_s:.3f},asetpts=PTS-STARTPTS,"
                f"volume={audio.voice_volume:.4f},"
                f"aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo[avoice]"
            )
            mix_labels.append("[avoice]")

        if len(mix_labels) > 1:
            chains.append(
                f"{''.join(mix_labels)}"
                f"amix=inputs={len(mix_labels)}:duration=first:dropout_transition=0:normalize=0"
                f"[aout]"
            )
            a_cur = "aout"

    return ";".join(chains), f"[{v_cur}]", (f"[{a_cur}]" if a_cur is not None else None)


def build_edit_render_command(
    project: EditProject,
    *,
    resolved_sources: dict[str, Path],
    source_has_audio: dict[str, bool],
    output: OutputConfig,
    ffmpeg_path: str,
    encoder: str,
    target_output_path: Path,
    hook_textfile: Path | None = None,
    subtitle_path: Path | None = None,
    bgm_path: Path | None = None,
    voice_path: Path | None = None,
    logo_path: Path | None = None,
) -> tuple[list[str], bool]:
    """Build complete FFmpeg argument list (never shell string) and return `(cmd, has_audio)`."""
    active = project.active_segments()
    if not active:
        raise VideoInputError("EditProject has no kept segments to render.")

    args: list[str] = [ffmpeg_path, "-hide_banner", "-y", "-v", "error"]
    input_index_by_source: dict[str, int] = {}
    next_idx = 0

    for seg in active:
        if seg.source_path not in input_index_by_source:
            input_index_by_source[seg.source_path] = next_idx
            args.extend(["-i", str(resolved_sources[seg.source_path])])
            next_idx += 1

    bgm_input_idx: int | None = None
    if bgm_path is not None:
        bgm_input_idx = next_idx
        args.extend(["-stream_loop", "-1", "-i", str(bgm_path)])
        next_idx += 1

    voice_input_idx: int | None = None
    if voice_path is not None:
        voice_input_idx = next_idx
        args.extend(["-i", str(voice_path)])
        next_idx += 1

    logo_input_idx: int | None = None
    if logo_path is not None:
        logo_input_idx = next_idx
        args.extend(["-i", str(logo_path)])
        next_idx += 1

    filter_complex, video_label, audio_label = build_edit_filter_complex(
        active,
        input_index_by_source=input_index_by_source,
        output=output,
        framing=project.framing,
        audio=project.audio,
        source_has_audio=source_has_audio,
        hook_title=project.hook_title,
        hook_textfile=hook_textfile,
        subtitle_path=subtitle_path,
        bgm_input_idx=bgm_input_idx,
        voice_input_idx=voice_input_idx,
        logo_input_idx=logo_input_idx,
    )

    args.extend(["-filter_complex", filter_complex, "-map", video_label])
    if audio_label is not None:
        args.extend(["-map", audio_label, "-c:a", "aac", "-b:a", output.audio_bitrate])
    else:
        args.append("-an")

    args.extend(_encoder_args(encoder, output))
    args.extend(["-r", str(output.fps), "-movflags", "+faststart", str(target_output_path)])
    return args, audio_label is not None


# -------------------- End-to-End Render Orchestrator --------------------


def render_edit_project(
    project: EditProject,
    settings: Settings,
    *,
    mode: EditRenderMode = EditRenderMode.FINAL,
    output_path: Path,
    encoder_preference: VideoEncoderPreference = VideoEncoderPreference.AUTO,
    fps: int = 30,
    runner: Runner = run_command,
    timeout_seconds: float = 600.0,
) -> RenderResult:
    """Validate workspace paths, render `EditProject` via FFmpeg, probe with ffprobe, publish."""
    active = project.active_segments()
    if not active:
        raise VideoInputError("Không thể render vì không có đoạn video nào đang được giữ (keep).")

    workspace_root = settings.home.resolve()
    settings.ensure_directories()

    resolved_sources: dict[str, Path] = {}
    for seg in active:
        if seg.source_path not in resolved_sources:
            resolved_path, kind = validate_media_asset_path(workspace_root, seg.source_path)
            if kind is not AssetKind.VIDEO:
                raise VideoInputError(f"Segment {seg.id!r} must reference a video file, got {kind}")
            resolved_sources[seg.source_path] = resolved_path

    bgm_path = (
        validate_audio_path(workspace_root, project.audio.bgm_path)
        if project.audio.bgm_path
        else None
    )
    voice_path = (
        validate_audio_path(workspace_root, project.audio.voice_path)
        if project.audio.voice_path
        else None
    )
    logo_path: Path | None = None
    if project.framing.logo_path:
        resolved_logo, logo_kind = validate_media_asset_path(
            workspace_root, project.framing.logo_path
        )
        if logo_kind is not AssetKind.IMAGE:
            raise VideoInputError(f"Logo watermark must be an image file, got {logo_kind}")
        logo_path = resolved_logo
    final_output = resolve_output_video_path(workspace_root, output_path)
    final_output.parent.mkdir(parents=True, exist_ok=True)

    ffmpeg_path = _resolve_executable(settings.ffmpeg_path, "FFmpeg")
    ffprobe_path = _resolve_executable(settings.ffprobe_path, "ffprobe")

    source_has_audio: dict[str, bool] = {}
    for raw_src, src_path in resolved_sources.items():
        src_probe = probe_video(src_path, ffprobe_path=ffprobe_path, runner=runner)
        source_has_audio[raw_src] = src_probe.audio_codec is not None

    out_cfg = build_edit_output_config(project, mode, encoder=encoder_preference, fps=fps)
    encoder, allow_fallback = _select_initial_encoder(out_cfg.encoder, ffmpeg_path, runner)

    token = uuid4().hex[:12]
    temp_output = final_output.with_name(f".{final_output.stem}.{token}.tmp.mp4")
    staged_sub: Path | None = None
    staged_hook: Path | None = None
    fallback_used = False

    try:
        if project.hook_title.strip():
            staged_hook = settings.temp_dir / f"edit_hook_{token}.txt"
            staged_hook.write_text(project.hook_title.strip(), encoding="utf-8", newline="\n")

        if project.captions:
            staged_sub = settings.temp_dir / f"edit_sub_{token}.srt"
            staged_sub.write_text(build_edit_srt(project.captions), encoding="utf-8", newline="\n")

        cmd, expect_audio = build_edit_render_command(
            project,
            resolved_sources=resolved_sources,
            source_has_audio=source_has_audio,
            output=out_cfg,
            ffmpeg_path=ffmpeg_path,
            encoder=encoder,
            target_output_path=temp_output,
            hook_textfile=staged_hook,
            subtitle_path=staged_sub,
            bgm_path=bgm_path,
            voice_path=voice_path,
            logo_path=logo_path,
        )
        log.info(
            "edit render start",
            extra={
                "edit_id": project.id,
                "mode": mode.value,
                "encoder": encoder,
                "segments": len(active),
            },
        )
        proc: subprocess.CompletedProcess[str] = _run_ffmpeg(cmd, runner, timeout_seconds)

        if proc.returncode != 0:
            stderr = proc.stderr.strip()
            encoder_failed = encoder == "h264_nvenc" and is_encoder_error(stderr)
            if encoder_failed and allow_fallback:
                log.warning(
                    "edit render nvenc failed, falling back to libx264",
                    extra={"reason": stderr.splitlines()[-1] if stderr else "unknown"},
                )
                _cleanup_file(temp_output)
                encoder = "libx264"
                fallback_used = True
                cmd, expect_audio = build_edit_render_command(
                    project,
                    resolved_sources=resolved_sources,
                    source_has_audio=source_has_audio,
                    output=out_cfg,
                    ffmpeg_path=ffmpeg_path,
                    encoder=encoder,
                    target_output_path=temp_output,
                    hook_textfile=staged_hook,
                    subtitle_path=staged_sub,
                    bgm_path=bgm_path,
                    voice_path=voice_path,
                )
                proc = _run_ffmpeg(cmd, runner, timeout_seconds)
                if proc.returncode != 0:
                    cpu_err = proc.stderr.strip() or f"exit code {proc.returncode}"
                    raise FFmpegRenderError(
                        f"Edit render failed after fallback to libx264: {cpu_err}"
                    )
            elif encoder_failed:
                raise EncoderError(
                    f"Encoder 'h264_nvenc' failed (fallback disabled): "
                    f"{stderr or f'exit code {proc.returncode}'}"
                )
            else:
                raise FFmpegRenderError(
                    f"Edit render failed ({encoder}, exit {proc.returncode}): "
                    f"{stderr or 'no error output'}"
                )

        probe = validate_video_output(
            temp_output,
            out_cfg,
            require_audio=expect_audio,
            ffprobe_path=ffprobe_path,
            runner=runner,
        )
        os.replace(temp_output, final_output)
        final_probe = probe.model_copy(update={"path": final_output})
        return RenderResult(
            output_path=final_output,
            encoder_used=encoder,
            fallback_used=fallback_used,
            probe=final_probe,
            command=cmd,
        )
    except Exception:
        _cleanup_file(temp_output)
        raise
    finally:
        _cleanup_file(staged_sub)
        _cleanup_file(staged_hook)


def generate_ai_captions_for_edit(
    project: EditProject,
    provider: object,
    *,
    topic_hint: str = "",
    target_language: str = "vi",
) -> tuple[str, list[EditCaption]]:
    """Use any configured `AIProvider` (Gemini or OpenAI) to generate/translate captions & hook."""
    from kaytiee.providers.ai.base import AIProvider, AIRequest

    if not isinstance(provider, AIProvider):
        raise ValueError("provider must implement AIProvider")

    active = project.active_segments()
    total_ms = max(1000, project.total_effective_duration_ms())
    seg_notes = "\n".join(
        f"- Đoạn {i + 1} ({seg.effective_duration_ms}ms): "
        f"{seg.transcript_text or seg.label or Path(seg.source_path).stem}"
        for i, seg in enumerate(active)
    )
    existing_caps = "\n".join(f"[{c.start_ms}-{c.end_ms}ms] {c.text}" for c in project.captions)
    req = AIRequest(
        prompt_name="edit_auto_captions",
        prompt_version="1.0",
        language=target_language,
        system_instruction=(
            "Bạn là biên tập viên video ngắn chuyên nghiệp. Hãy tạo tiêu đề Hook ngắn gọn "
            "(tối đa 10 từ) và danh sách phụ đề tiếng Việt tự nhiên, khớp tổng thời lượng video."
        ),
        user_prompt=(
            f"Dự án: {project.title}\n"
            f"Tổng thời lượng hiệu dụng: {total_ms} ms\n"
            f"Gợi ý chủ đề / yêu cầu dịch: {topic_hint or '(tự động từ nội dung hiện có)'}\n"
            f"Các đoạn timeline:\n{seg_notes}\n"
            f"Phụ đề hiện có (nếu cần dịch/viết lại):\n{existing_caps or '(chưa có)'}\n"
            f"Trả về JSON với `hook_title` (string) và `captions` (mảng object gồm "
            f"`start_ms`, `end_ms`, `text` nằm trong khoảng 0..{total_ms})."
        ),
        response_schema={
            "type": "object",
            "properties": {
                "hook_title": {"type": "string"},
                "captions": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "start_ms": {"type": "integer"},
                            "end_ms": {"type": "integer"},
                            "text": {"type": "string"},
                        },
                        "required": ["start_ms", "end_ms", "text"],
                    },
                },
            },
            "required": ["hook_title", "captions"],
        },
        temperature=0.4,
    )
    resp = provider.generate_structured(req)
    data = resp.parsed_json
    hook = str(data.get("hook_title") or project.hook_title or "").strip()[:200]
    raw_caps = data.get("captions") or []
    captions: list[EditCaption] = []
    for item in raw_caps:
        if not isinstance(item, dict):
            continue
        text = str(item.get("text") or "").strip()
        if not text:
            continue
        start_ms = max(0, int(item.get("start_ms") or 0))
        end_ms = max(start_ms + 300, min(total_ms, int(item.get("end_ms") or start_ms + 1500)))
        if end_ms <= start_ms:
            end_ms = start_ms + 300
        captions.append(EditCaption(start_ms=start_ms, end_ms=end_ms, text=text[:500]))
    return hook, captions
