"""Output video verification using ffprobe."""

from __future__ import annotations

import json
import subprocess
from fractions import Fraction
from pathlib import Path

from kaytiee.core.errors import VideoValidationError
from kaytiee.modules.video.schemas import OutputConfig, VideoProbeResult
from kaytiee.services.environment import Runner, run_command

_FPS_TOLERANCE = 0.1


def _parse_fps(rate_text: str | None) -> float:
    if not rate_text or rate_text in {"0/0", "N/A"}:
        return 0.0
    try:
        return float(Fraction(rate_text))
    except (ValueError, ZeroDivisionError):
        return 0.0


def probe_video(
    path: Path,
    *,
    ffprobe_path: str = "ffprobe",
    runner: Runner = run_command,
) -> VideoProbeResult:
    """Run ffprobe on `path` and parse container, video stream, and audio stream metadata."""
    if not path.is_file():
        raise VideoValidationError(f"Output video file does not exist: {path}")
    size_bytes = path.stat().st_size
    if size_bytes <= 0:
        raise VideoValidationError(f"Output video file is empty (0 bytes): {path}")

    args = [
        ffprobe_path,
        "-v",
        "error",
        "-show_format",
        "-show_streams",
        "-of",
        "json",
        str(path),
    ]
    try:
        proc = runner(args, 30)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise VideoValidationError(f"ffprobe failed to execute for {path}: {exc}") from exc

    if proc.returncode != 0:
        detail = proc.stderr.strip() or f"exit code {proc.returncode}"
        raise VideoValidationError(f"ffprobe rejected {path}: {detail}")

    try:
        payload = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise VideoValidationError(f"ffprobe returned invalid JSON for {path}: {exc}") from exc

    fmt = payload.get("format") or {}
    streams = payload.get("streams") or []
    video_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    if video_stream is None:
        raise VideoValidationError(f"No video stream found in {path}")
    audio_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)

    fps = _parse_fps(video_stream.get("avg_frame_rate")) or _parse_fps(
        video_stream.get("r_frame_rate")
    )
    try:
        duration = float(fmt.get("duration") or video_stream.get("duration") or 0.0)
    except (TypeError, ValueError):
        duration = 0.0

    width = int(video_stream.get("width") or 0)
    height = int(video_stream.get("height") or 0)
    if width <= 0 or height <= 0 or fps <= 0 or duration <= 0:
        raise VideoValidationError(
            f"Incomplete video metadata in {path}: "
            f"width={width}, height={height}, fps={fps}, duration={duration}"
        )

    return VideoProbeResult(
        path=path,
        size_bytes=size_bytes,
        format_name=str(fmt.get("format_name") or ""),
        video_codec=str(video_stream.get("codec_name") or ""),
        width=width,
        height=height,
        fps=round(fps, 3),
        duration=round(duration, 3),
        audio_codec=str(audio_stream.get("codec_name")) if audio_stream else None,
    )


def validate_video_output(
    path: Path,
    expected: OutputConfig,
    *,
    require_audio: bool,
    ffprobe_path: str = "ffprobe",
    runner: Runner = run_command,
) -> VideoProbeResult:
    """Verify rendered MP4 matches container, codec, resolution, FPS, duration, and audio."""
    probe = probe_video(path, ffprobe_path=ffprobe_path, runner=runner)
    failures: list[str] = []

    formats = {part.strip().lower() for part in probe.format_name.split(",")}
    if "mp4" not in formats:
        failures.append(f"container is {probe.format_name!r}, expected mp4")
    if probe.video_codec.lower() != "h264":
        failures.append(f"video codec is {probe.video_codec!r}, expected 'h264'")
    if probe.width != expected.width or probe.height != expected.height:
        got = f"{probe.width}x{probe.height}"
        want = f"{expected.width}x{expected.height}"
        failures.append(f"resolution is {got}, expected {want}")
    if abs(probe.fps - expected.fps) > _FPS_TOLERANCE:
        failures.append(f"frame rate is {probe.fps} fps, expected {expected.fps} fps")
    if probe.duration <= 0:
        failures.append(f"duration is {probe.duration}s, expected > 0")
    if require_audio:
        if probe.audio_codec is None:
            failures.append("missing audio stream (expected 'aac')")
        elif probe.audio_codec.lower() != "aac":
            failures.append(f"audio codec is {probe.audio_codec!r}, expected 'aac'")

    if failures:
        raise VideoValidationError(f"Video validation failed for {path}: " + "; ".join(failures))
    return probe
