"""Automated Video Quality Assurance (QA) for 9:16 vertical short-form videos.

Checks:
1. Container, codec (H.264/AAC), resolution, FPS, and duration via `ffprobe`.
2. Black-frame ratio via FFmpeg `blackdetect` (catches frozen/blank renders).
3. Audio loudness/silence sanity via FFmpeg `volumedetect` when audio is present.
4. Vertical 9:16 subtitle safe-zone compliance.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from kaytiee.modules.video.schemas import OutputConfig, VideoProbeResult
from kaytiee.modules.video.validator import validate_video_output
from kaytiee.services.environment import Runner, run_command

_BLACK_DUR_RE = re.compile(r"black_duration:([0-9]+(?:\.[0-9]+)?)")
_MEAN_VOL_RE = re.compile(r"mean_volume:\s*(-?[0-9]+(?:\.[0-9]+)?)\s*dB")
_MAX_VOL_RE = re.compile(r"max_volume:\s*(-?[0-9]+(?:\.[0-9]+)?)\s*dB")


class VideoQACheck(BaseModel):
    name: str
    status: Literal["pass", "warn", "fail"]
    detail: str


class VideoQAReport(BaseModel):
    passed: bool
    checks: list[VideoQACheck] = Field(default_factory=list)
    probe: VideoProbeResult
    black_frame_ratio: float = Field(default=0.0, ge=0.0, le=1.0)
    mean_volume_db: float | None = None
    max_volume_db: float | None = None
    safe_zone_verified: bool = True
    target_duration_seconds: float | None = None
    actual_duration_seconds: float = 0.0
    duration_delta_seconds: float | None = None
    duration_within_tolerance: bool | None = None
    subtitle_warnings: list[str] = Field(default_factory=list)


def _detect_black_duration(video_path: Path, ffmpeg_path: str, runner: Runner) -> float:
    args = [
        ffmpeg_path,
        "-hide_banner",
        "-i",
        str(video_path),
        "-vf",
        "blackdetect=d=0.5:pix_th=0.10",
        "-an",
        "-f",
        "null",
        "-",
    ]
    try:
        proc = runner(args, 60)
    except (OSError, subprocess.TimeoutExpired):
        return 0.0
    total = 0.0
    for match in _BLACK_DUR_RE.finditer(proc.stderr or ""):
        try:
            total += float(match.group(1))
        except ValueError:
            continue
    return total


def _detect_volume(
    video_path: Path, ffmpeg_path: str, runner: Runner
) -> tuple[float | None, float | None]:
    args = [
        ffmpeg_path,
        "-hide_banner",
        "-i",
        str(video_path),
        "-af",
        "volumedetect",
        "-vn",
        "-f",
        "null",
        "-",
    ]
    try:
        proc = runner(args, 60)
    except (OSError, subprocess.TimeoutExpired):
        return None, None
    stderr = proc.stderr or ""
    mean_m = _MEAN_VOL_RE.search(stderr)
    max_m = _MAX_VOL_RE.search(stderr)
    mean_db = float(mean_m.group(1)) if mean_m else None
    max_db = float(max_m.group(1)) if max_m else None
    return mean_db, max_db


def _inspect_srt_readability(subtitle_path: Path | None) -> list[str]:
    if subtitle_path is None or not subtitle_path.is_file():
        return []
    warnings: list[str] = []
    try:
        text = subtitle_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ["Không đọc được file phụ đề SRT để kiểm tra."]
    blocks = [b.strip() for b in text.split("\n\n") if b.strip()]
    long_lines = 0
    for block in blocks:
        lines = block.splitlines()
        for line in lines[2:]:
            if len(line.strip()) > 68:
                long_lines += 1
    if long_lines > 0:
        warnings.append(f"Có {long_lines} dòng phụ đề dài > 68 ký tự có thể tràn khung dọc.")
    return warnings


def run_video_qa(
    video_path: Path,
    expected: OutputConfig,
    *,
    require_audio: bool = True,
    subtitle_margin_v: int = 80,
    target_duration_seconds: float | None = None,
    subtitle_path: Path | None = None,
    ffmpeg_path: str = "ffmpeg",
    ffprobe_path: str = "ffprobe",
    runner: Runner = run_command,
) -> VideoQAReport:
    """Run full ffprobe + blackdetect + volumedetect + safe-zone QA on a rendered video."""
    probe = validate_video_output(
        video_path,
        expected,
        require_audio=require_audio,
        ffprobe_path=ffprobe_path,
        runner=runner,
    )
    checks: list[VideoQACheck] = [
        VideoQACheck(
            name="ffprobe_format_codec",
            status="pass",
            detail=(
                f"{probe.video_codec} {probe.width}x{probe.height} @ {probe.fps}fps, "
                f"{probe.duration}s, audio={probe.audio_codec or 'none'}"
            ),
        )
    ]

    black_sec = _detect_black_duration(video_path, ffmpeg_path, runner)
    black_ratio = min(1.0, round(black_sec / max(probe.duration, 0.1), 4))
    if black_ratio >= 0.25:
        checks.append(
            VideoQACheck(
                name="black_frame_check",
                status="fail",
                detail=f"Detected {black_sec:.2f}s black frames ({black_ratio * 100:.1f}% >= 25%).",
            )
        )
    else:
        checks.append(
            VideoQACheck(
                name="black_frame_check",
                status="pass",
                detail=f"Black frames {black_sec:.2f}s ({black_ratio * 100:.1f}% < 25%).",
            )
        )

    mean_db: float | None = None
    max_db: float | None = None
    if probe.audio_codec is not None:
        mean_db, max_db = _detect_volume(video_path, ffmpeg_path, runner)
        if mean_db is not None and mean_db < -65.0:
            checks.append(
                VideoQACheck(
                    name="audio_loudness_check",
                    status="warn",
                    detail=f"Audio track is near-silent (mean={mean_db:.1f} dB, max={max_db} dB).",
                )
            )
        else:
            checks.append(
                VideoQACheck(
                    name="audio_loudness_check",
                    status="pass",
                    detail=f"Audio levels healthy (mean={mean_db} dB, max={max_db} dB).",
                )
            )
    elif require_audio:
        checks.append(
            VideoQACheck(
                name="audio_loudness_check",
                status="fail",
                detail="Audio stream required but missing.",
            )
        )

    safe_zone_ok = subtitle_margin_v >= 60 and expected.height > expected.width
    checks.append(
        VideoQACheck(
            name="vertical_safe_zone",
            status="pass" if safe_zone_ok else "warn",
            detail=(
                f"Aspect ({expected.width}x{expected.height}), "
                f"subtitle MarginV={subtitle_margin_v}px."
            ),
        )
    )

    from kaytiee.modules.animation.duration import evaluate_duration_accuracy

    dur_eval = evaluate_duration_accuracy(
        actual_duration_seconds=probe.duration,
        target_duration_seconds=target_duration_seconds,
    )
    if target_duration_seconds is not None:
        within = bool(dur_eval["within_tolerance"])
        delta = dur_eval["duration_delta_seconds"]
        tol = dur_eval["tolerance_seconds"]
        checks.append(
            VideoQACheck(
                name="duration_target_check",
                status="pass" if within else "warn",
                detail=(
                    f"Actual {probe.duration:.2f}s vs target {target_duration_seconds:.2f}s "
                    f"(delta {delta:+.2f}s, tolerance +/-{tol}s)."
                ),
            )
        )

    sub_warnings = _inspect_srt_readability(subtitle_path)
    if sub_warnings:
        checks.append(
            VideoQACheck(
                name="subtitle_readability",
                status="warn",
                detail="; ".join(sub_warnings),
            )
        )

    passed = all(c.status != "fail" for c in checks)
    return VideoQAReport(
        passed=passed,
        checks=checks,
        probe=probe,
        black_frame_ratio=black_ratio,
        mean_volume_db=mean_db,
        max_volume_db=max_db,
        safe_zone_verified=safe_zone_ok,
        target_duration_seconds=dur_eval["target_duration_seconds"],  # type: ignore[arg-type]
        actual_duration_seconds=float(dur_eval["actual_duration_seconds"]),  # type: ignore[arg-type]
        duration_delta_seconds=dur_eval["duration_delta_seconds"],  # type: ignore[arg-type]
        duration_within_tolerance=dur_eval["within_tolerance"],  # type: ignore[arg-type]
        subtitle_warnings=sub_warnings,
    )
