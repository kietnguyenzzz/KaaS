"""Environment validation used by `python -m kaytiee healthcheck`.

External tools are called through an injectable `runner` so tests never need FFmpeg or a GPU.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum

from kaytiee.config.settings import Settings, VideoEncoderPreference
from kaytiee.core.logging import get_logger

log = get_logger("environment")

MIN_PYTHON = (3, 12)
Runner = Callable[[list[str], float], subprocess.CompletedProcess[str]]


class CheckStatus(StrEnum):
    OK = "ok"
    WARN = "warn"
    FAIL = "fail"


@dataclass(frozen=True)
class CheckResult:
    name: str
    status: CheckStatus
    detail: str


def run_command(args: list[str], timeout: float) -> subprocess.CompletedProcess[str]:
    """Run a fixed argument list (never through a shell) and capture text output."""
    return subprocess.run(
        args,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
    )


def check_python() -> CheckResult:
    v = sys.version_info
    detail = f"{sys.version.split()[0]} at {sys.executable}"
    ok = (v.major, v.minor) >= MIN_PYTHON
    return CheckResult("python", CheckStatus.OK if ok else CheckStatus.FAIL, detail)


def check_tool(name: str, configured: str, runner: Runner) -> tuple[CheckResult, str | None]:
    """Locate an executable (configured path or PATH) and read its version line."""
    path = shutil.which(configured)
    if path is None:
        return CheckResult(name, CheckStatus.FAIL, f"'{configured}' not found on PATH"), None
    try:
        proc = runner([path, "-hide_banner", "-version"], 15)
    except (OSError, subprocess.TimeoutExpired) as exc:
        # OSError includes Application Control blocks (WinError 4551).
        return CheckResult(name, CheckStatus.FAIL, f"{path} failed to run: {exc}"), None
    if proc.returncode != 0:
        return CheckResult(name, CheckStatus.FAIL, f"{path} exited {proc.returncode}"), None
    first_line = (proc.stdout.splitlines() or ["(no version output)"])[0]
    return CheckResult(name, CheckStatus.OK, f"{first_line} [{path}]"), path


def list_encoders(ffmpeg: str, runner: Runner) -> set[str]:
    proc = runner([ffmpeg, "-hide_banner", "-encoders"], 15)
    encoders: set[str] = set()
    in_table = False  # a legend (" V..... = Video") precedes the "------" separator
    for line in proc.stdout.splitlines():
        parts = line.split()
        if not in_table:
            in_table = line.strip().startswith("------")
            continue
        # Encoder rows look like: " V....D h264_nvenc   NVIDIA NVENC H.264 encoder"
        if len(parts) >= 2 and len(parts[0]) == 6 and parts[0][0] in "VAS":
            encoders.add(parts[1])
    return encoders


def probe_nvenc(ffmpeg: str, runner: Runner) -> CheckResult:
    """Encode one second of 1080x1920 black frames to the null muxer (no file written)."""
    args = [
        ffmpeg,
        "-hide_banner",
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        "color=c=black:s=1080x1920:r=30:d=1",
        "-c:v",
        "h264_nvenc",
        "-f",
        "null",
        "-",
    ]
    try:
        proc = runner(args, 60)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return CheckResult("nvenc_test", CheckStatus.WARN, f"NVENC test could not run: {exc}")
    if proc.returncode == 0:
        return CheckResult("nvenc_test", CheckStatus.OK, "h264_nvenc encoded 1080x1920 test frames")
    reason = (proc.stderr.strip().splitlines() or ["unknown error"])[-1]
    return CheckResult("nvenc_test", CheckStatus.WARN, f"h264_nvenc unusable: {reason}")


def resolve_video_encoder(
    preference: VideoEncoderPreference, encoders: set[str], nvenc_works: bool | None
) -> CheckResult:
    """Pick the H.264 encoder to use. `nvenc_works=None` means the GPU test was skipped."""
    has_nvenc = "h264_nvenc" in encoders
    has_cpu = "libx264" in encoders
    if preference is VideoEncoderPreference.NVENC:
        if has_nvenc and nvenc_works is not False:
            return CheckResult("video_encoder", CheckStatus.OK, "h264_nvenc (configured)")
        return CheckResult(
            "video_encoder", CheckStatus.FAIL, "h264_nvenc configured but not available/working"
        )
    if preference is VideoEncoderPreference.AUTO and has_nvenc and nvenc_works:
        return CheckResult("video_encoder", CheckStatus.OK, "h264_nvenc (auto, GPU test passed)")
    if has_cpu:
        why = "configured" if preference is VideoEncoderPreference.CPU else "auto, CPU fallback"
        return CheckResult("video_encoder", CheckStatus.OK, f"libx264 ({why})")
    return CheckResult("video_encoder", CheckStatus.FAIL, "No usable H.264 encoder found")


def check_storage(settings: Settings) -> CheckResult:
    try:
        settings.ensure_directories()
        with tempfile.TemporaryFile(dir=settings.temp_dir):
            pass
    except OSError as exc:
        return CheckResult("storage", CheckStatus.FAIL, f"{settings.storage_root}: {exc}")
    return CheckResult("storage", CheckStatus.OK, f"writable: {settings.storage_root}")


def check_disk(settings: Settings) -> CheckResult:
    probe = settings.storage_root if settings.storage_root.exists() else settings.home
    free_gb = shutil.disk_usage(probe).free / 1024**3
    status = CheckStatus.OK if free_gb >= settings.min_free_disk_gb else CheckStatus.WARN
    return CheckResult(
        "disk_space", status, f"{free_gb:.1f} GB free (minimum {settings.min_free_disk_gb} GB)"
    )


def run_healthcheck(
    settings: Settings, gpu_test: bool = True, runner: Runner = run_command
) -> list[CheckResult]:
    results = [check_python()]

    ffmpeg_result, ffmpeg = check_tool("ffmpeg", settings.ffmpeg_path, runner)
    ffprobe_result, _ = check_tool("ffprobe", settings.ffprobe_path, runner)
    results += [ffmpeg_result, ffprobe_result]

    if ffmpeg:
        encoders = list_encoders(ffmpeg, runner)
        nvenc_works: bool | None = None
        if "h264_nvenc" not in encoders:
            results.append(CheckResult("nvenc_test", CheckStatus.WARN, "FFmpeg lacks h264_nvenc"))
            nvenc_works = False
        elif gpu_test and settings.video_encoder is not VideoEncoderPreference.CPU:
            nvenc = probe_nvenc(ffmpeg, runner)
            results.append(nvenc)
            nvenc_works = nvenc.status is CheckStatus.OK
        results.append(resolve_video_encoder(settings.video_encoder, encoders, nvenc_works))

    results += [check_storage(settings), check_disk(settings)]
    for r in results:
        log.info("healthcheck", extra={"check": r.name, "status": r.status, "detail": r.detail})
    return results
