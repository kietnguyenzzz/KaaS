"""End-to-end local video render orchestrator with safe NVENC->CPU fallback and atomic output."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from uuid import uuid4

from kaytiee.config.settings import Settings, VideoEncoderPreference
from kaytiee.core.errors import EncoderError, FFmpegRenderError, VideoInputError
from kaytiee.core.logging import get_logger
from kaytiee.modules.video.command import build_render_command, is_encoder_error
from kaytiee.modules.video.paths import (
    resolve_output_video_path,
    validate_audio_path,
    validate_media_asset_path,
    validate_subtitle_path,
)
from kaytiee.modules.video.schemas import MediaAsset, RenderJob, RenderResult
from kaytiee.modules.video.validator import validate_video_output
from kaytiee.services.environment import Runner, list_encoders, run_command

log = get_logger("video.pipeline")


def _resolve_executable(configured: str, label: str) -> str:
    found = shutil.which(configured)
    if found is None:
        raise FFmpegRenderError(f"{label} executable not found: {configured!r}")
    return found


def _validate_and_normalize_job(job: RenderJob, workspace_root: Path) -> RenderJob:
    """Resolve and validate every input and output path inside `workspace_root`."""
    validated_assets: list[MediaAsset] = []
    for asset in job.assets:
        resolved_path, kind = validate_media_asset_path(workspace_root, asset.path)
        if asset.kind is not None and asset.kind is not kind:
            raise VideoInputError(f"Asset {asset.path} does not match declared kind {asset.kind}")
        validated_assets.append(MediaAsset(path=resolved_path, kind=kind, duration=asset.duration))

    audio_path = (
        validate_audio_path(workspace_root, job.audio_path) if job.audio_path is not None else None
    )
    subtitle_path = (
        validate_subtitle_path(workspace_root, job.subtitle_path)
        if job.subtitle_path is not None
        else None
    )
    output_path = resolve_output_video_path(workspace_root, job.output_path)

    return job.model_copy(
        update={
            "assets": validated_assets,
            "audio_path": audio_path,
            "subtitle_path": subtitle_path,
            "output_path": output_path,
        }
    )


def _select_initial_encoder(
    preference: VideoEncoderPreference,
    ffmpeg_path: str,
    runner: Runner,
) -> tuple[str, bool]:
    """Return `(encoder_name, allow_cpu_fallback)` based on preference and FFmpeg build."""
    available = list_encoders(ffmpeg_path, runner)
    has_nvenc = "h264_nvenc" in available
    has_cpu = "libx264" in available

    if preference is VideoEncoderPreference.CPU:
        if not has_cpu:
            raise EncoderError("Configured encoder 'libx264' is not available in FFmpeg")
        return "libx264", False

    if preference is VideoEncoderPreference.NVENC:
        if not has_nvenc:
            raise EncoderError("Configured encoder 'h264_nvenc' is not available in FFmpeg")
        return "h264_nvenc", False

    # AUTO: prefer NVENC when built in, fall back to libx264 only on encoder errors.
    if has_nvenc:
        return "h264_nvenc", has_cpu
    if has_cpu:
        return "libx264", False
    raise EncoderError("FFmpeg has neither 'h264_nvenc' nor 'libx264' available")


def _run_ffmpeg(cmd: list[str], runner: Runner, timeout: float) -> subprocess.CompletedProcess[str]:
    try:
        return runner(cmd, timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise FFmpegRenderError(f"FFmpeg failed to execute: {exc}") from exc


def _stage_subtitle_temp(subtitle_path: Path, temp_dir: Path, token: str) -> Path:
    """Copy UTF-8 SRT into an ASCII-named temp file so libass handles any Windows path safely."""
    staged = temp_dir / f"sub_{token}.srt"
    content = subtitle_path.read_text(encoding="utf-8-sig")
    staged.write_text(content, encoding="utf-8", newline="\n")
    return staged


def _cleanup_file(path: Path | None) -> None:
    if path is None:
        return
    try:
        if path.exists():
            path.unlink()
    except OSError:
        log.warning("cleanup failed", extra={"path": str(path)})


def render_video(
    job: RenderJob,
    settings: Settings,
    *,
    runner: Runner = run_command,
    timeout_seconds: float = 600.0,
) -> RenderResult:
    """Validate inputs, render a vertical MP4 via FFmpeg, validate via ffprobe, and publish."""
    workspace_root = settings.home.resolve()
    normalized = _validate_and_normalize_job(job, workspace_root)
    settings.ensure_directories()

    ffmpeg_path = _resolve_executable(settings.ffmpeg_path, "FFmpeg")
    ffprobe_path = _resolve_executable(settings.ffprobe_path, "ffprobe")

    encoder, allow_fallback = _select_initial_encoder(
        normalized.output.encoder, ffmpeg_path, runner
    )

    normalized.output_path.parent.mkdir(parents=True, exist_ok=True)
    token = uuid4().hex[:12]
    # Keep temporary output alongside final destination so os.replace is atomic on the same volume.
    temp_output = normalized.output_path.with_name(
        f".{normalized.output_path.stem}.{token}.tmp.mp4"
    )
    staged_subtitle: Path | None = None
    fallback_used = False

    try:
        if normalized.subtitle_path is not None:
            staged_subtitle = _stage_subtitle_temp(
                normalized.subtitle_path, settings.temp_dir, token
            )

        cmd = build_render_command(
            normalized,
            ffmpeg_path=ffmpeg_path,
            encoder=encoder,
            target_output_path=temp_output,
            subtitle_filter_path=staged_subtitle,
        )
        log.info(
            "render start",
            extra={
                "project": normalized.project_name,
                "encoder": encoder,
                "assets": len(normalized.assets),
                "has_audio": normalized.audio_path is not None,
                "has_subtitle": normalized.subtitle_path is not None,
            },
        )
        proc = _run_ffmpeg(cmd, runner, timeout_seconds)

        if proc.returncode != 0:
            stderr = proc.stderr.strip()
            encoder_failed = encoder == "h264_nvenc" and is_encoder_error(stderr)

            if encoder_failed and allow_fallback:
                log.warning(
                    "nvenc failed, falling back to libx264",
                    extra={"reason": stderr.splitlines()[-1] if stderr else "unknown"},
                )
                _cleanup_file(temp_output)
                encoder = "libx264"
                fallback_used = True
                cmd = build_render_command(
                    normalized,
                    ffmpeg_path=ffmpeg_path,
                    encoder=encoder,
                    target_output_path=temp_output,
                    subtitle_filter_path=staged_subtitle,
                )
                proc = _run_ffmpeg(cmd, runner, timeout_seconds)
                if proc.returncode != 0:
                    cpu_err = proc.stderr.strip() or f"exit code {proc.returncode}"
                    raise FFmpegRenderError(
                        f"FFmpeg render failed after fallback to libx264: {cpu_err}"
                    )
            elif encoder_failed:
                raise EncoderError(
                    f"Encoder 'h264_nvenc' failed (fallback disabled): "
                    f"{stderr or f'exit code {proc.returncode}'}"
                )
            else:
                raise FFmpegRenderError(
                    f"FFmpeg render failed ({encoder}, exit {proc.returncode}): "
                    f"{stderr or 'no error output'}"
                )

        # Validate BEFORE moving into final destination so partial/invalid files never leak.
        probe = validate_video_output(
            temp_output,
            normalized.output,
            require_audio=normalized.audio_path is not None,
            ffprobe_path=ffprobe_path,
            runner=runner,
        )

        os.replace(temp_output, normalized.output_path)
        final_probe = probe.model_copy(update={"path": normalized.output_path})
        log.info(
            "render complete",
            extra={
                "output": str(normalized.output_path),
                "encoder": encoder,
                "fallback_used": fallback_used,
                "duration": final_probe.duration,
                "size_bytes": final_probe.size_bytes,
            },
        )
        return RenderResult(
            output_path=normalized.output_path,
            encoder_used=encoder,
            fallback_used=fallback_used,
            probe=final_probe,
            command=cmd,
        )
    except Exception:
        _cleanup_file(temp_output)
        raise
    finally:
        _cleanup_file(staged_subtitle)
