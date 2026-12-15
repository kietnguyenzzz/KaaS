"""Safe FFmpeg command construction and encoder-error classification.

Commands are always built as `list[str]` argument arrays (never shell strings).
"""

from __future__ import annotations

import re
from pathlib import Path

from kaytiee.modules.video.paths import escape_ffmpeg_filter_path
from kaytiee.modules.video.schemas import AssetKind, OutputConfig, RenderJob

# Specific stderr signatures indicating the GPU/NVENC encoder itself is unavailable or
# incompatible (as opposed to bad input files, invalid filters, or disk/permission errors).
_ENCODER_ERROR_PATTERNS = (
    re.compile(r"cannot load nvcuda", re.IGNORECASE),
    re.compile(r"nvcuda\.dll", re.IGNORECASE),
    re.compile(r"cuinit.*failed", re.IGNORECASE),
    re.compile(r"cuda.*(failed|error|unavailable)", re.IGNORECASE),
    re.compile(r"no (nvenc )?capable devices found", re.IGNORECASE),
    re.compile(r"driver does not support the required nvenc", re.IGNORECASE),
    re.compile(r"openencodesessionex failed", re.IGNORECASE),
    re.compile(r"initializeencoder failed", re.IGNORECASE),
    re.compile(r"unknown encoder ['\"]?h264_nvenc['\"]?", re.IGNORECASE),
    re.compile(r"error while opening encoder", re.IGNORECASE),
    re.compile(r"error initializing output stream .* encoder", re.IGNORECASE),
    re.compile(r"vost#.*h264_nvenc.*error", re.IGNORECASE),
    re.compile(r"\[h264_nvenc @ [^\]]+\].*(failed|error|unsupported|incompatible)", re.IGNORECASE),
    re.compile(r"nvenc.*(not supported|unavailable|failed|error)", re.IGNORECASE),
    re.compile(r"function not implemented", re.IGNORECASE),
)

_SUBTITLE_STYLE = (
    "FontName=Segoe UI,FontSize=10,Bold=1,PrimaryColour=&H00FFFFFF,"
    "OutlineColour=&H00090A0D,BackColour=&H80090A0D,BorderStyle=1,"
    "Outline=1.5,Shadow=0.6,Alignment=2,MarginL=22,MarginR=22,MarginV=34"
)


def is_encoder_error(stderr: str) -> bool:
    """Return True only when FFmpeg stderr indicates an encoder/NVENC failure."""
    return any(pattern.search(stderr) for pattern in _ENCODER_ERROR_PATTERNS)


def build_scale_pad_filter(output: OutputConfig) -> str:
    """Scale into `width x height` preserving aspect ratio, pad with black bars, normalize FPS."""
    w, h = output.width, output.height
    return (
        f"scale={w}:{h}:force_original_aspect_ratio=decrease,"
        f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color=black,"
        f"setsar=1,fps={output.fps},format={output.pixel_format}"
    )


def build_filter_complex(
    asset_count: int,
    output: OutputConfig,
    subtitle_path: Path | None = None,
) -> tuple[str, str]:
    """Build the `filter_complex` graph and return `(filter_graph, final_video_label)`."""
    scale_pad = build_scale_pad_filter(output)
    chains = [f"[{idx}:v]{scale_pad}[v{idx}]" for idx in range(asset_count)]

    if asset_count == 1:
        current_label = "v0"
    else:
        concat_inputs = "".join(f"[v{idx}]" for idx in range(asset_count))
        chains.append(f"{concat_inputs}concat=n={asset_count}:v=1:a=0[vcat]")
        current_label = "vcat"

    if subtitle_path is not None:
        escaped = escape_ffmpeg_filter_path(subtitle_path)
        chains.append(
            f"[{current_label}]subtitles=filename='{escaped}':charenc=UTF-8:"
            f"force_style='{_SUBTITLE_STYLE}'[vout]"
        )
        current_label = "vout"

    return ";".join(chains), f"[{current_label}]"


def _encoder_args(encoder: str, output: OutputConfig) -> list[str]:
    if encoder == "h264_nvenc":
        return [
            "-c:v",
            "h264_nvenc",
            "-preset",
            output.nvenc_preset,
            "-cq",
            str(output.nvenc_cq),
            "-pix_fmt",
            output.pixel_format,
        ]
    if encoder == "libx264":
        return [
            "-c:v",
            "libx264",
            "-preset",
            output.cpu_preset,
            "-crf",
            str(output.cpu_crf),
            "-pix_fmt",
            output.pixel_format,
        ]
    raise ValueError(f"Unsupported video encoder: {encoder!r}")


def build_render_command(
    job: RenderJob,
    *,
    ffmpeg_path: str,
    encoder: str,
    target_output_path: Path,
    subtitle_filter_path: Path | None = None,
) -> list[str]:
    """Build the complete FFmpeg argument list for rendering `job` to `target_output_path`."""
    args: list[str] = [ffmpeg_path, "-hide_banner", "-y", "-v", "error"]

    for asset in job.assets:
        if asset.kind is AssetKind.IMAGE:
            duration = asset.duration if asset.duration is not None else 4.0
            args.extend(["-loop", "1", "-t", f"{duration:.3f}", "-i", str(asset.path)])
        else:
            if asset.duration is not None:
                args.extend(["-t", f"{asset.duration:.3f}"])
            args.extend(["-i", str(asset.path)])

    audio_input_idx: int | None = None
    if job.audio_path is not None:
        audio_input_idx = len(job.assets)
        args.extend(["-i", str(job.audio_path)])

    sub_path = subtitle_filter_path if subtitle_filter_path is not None else job.subtitle_path
    filter_complex, video_label = build_filter_complex(len(job.assets), job.output, sub_path)
    args.extend(["-filter_complex", filter_complex, "-map", video_label])

    if audio_input_idx is not None:
        args.extend(
            [
                "-map",
                f"{audio_input_idx}:a:0",
                "-c:a",
                "aac",
                "-b:a",
                job.output.audio_bitrate,
                "-shortest",
            ]
        )
    else:
        args.append("-an")

    args.extend(_encoder_args(encoder, job.output))
    args.extend(["-r", str(job.output.fps), "-movflags", "+faststart", str(target_output_path)])
    return args
