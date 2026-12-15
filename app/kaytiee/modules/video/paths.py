"""Video-specific path validation and FFmpeg filter path escaping on Windows.

Reuses `kaytiee.core.paths` for traversal protection and reserved-name checks so path
security rules stay in one place.
"""

from __future__ import annotations

from pathlib import Path

from kaytiee.core.errors import UnsafePathError, VideoInputError
from kaytiee.core.paths import resolve_within, validate_filename, validate_input_file
from kaytiee.modules.video.schemas import (
    AUDIO_SUFFIXES,
    IMAGE_SUFFIXES,
    SUBTITLE_SUFFIXES,
    VIDEO_SUFFIXES,
    AssetKind,
    infer_asset_kind,
)

MAX_IMAGE_BYTES = 50 * 1024 * 1024  # 50 MB
MAX_VIDEO_BYTES = 2 * 1024 * 1024 * 1024  # 2 GB
MAX_AUDIO_BYTES = 200 * 1024 * 1024  # 200 MB
MAX_SUBTITLE_BYTES = 5 * 1024 * 1024  # 5 MB


def validate_media_asset_path(root: Path, candidate: str | Path) -> tuple[Path, AssetKind]:
    """Validate a local image/video asset inside `root` and return `(resolved_path, kind)`."""
    try:
        resolved = resolve_within(root, candidate)
        kind = infer_asset_kind(resolved)
        allowed = set(IMAGE_SUFFIXES if kind is AssetKind.IMAGE else VIDEO_SUFFIXES)
        max_bytes = MAX_IMAGE_BYTES if kind is AssetKind.IMAGE else MAX_VIDEO_BYTES
        validated = validate_input_file(root, resolved, allowed, max_bytes)
        return validated, kind
    except (UnsafePathError, ValueError) as exc:
        raise VideoInputError(f"Invalid media asset {candidate!r}: {exc}") from exc


def validate_audio_path(root: Path, candidate: str | Path) -> Path:
    """Validate a local audio file inside `root`."""
    try:
        return validate_input_file(root, candidate, set(AUDIO_SUFFIXES), MAX_AUDIO_BYTES)
    except UnsafePathError as exc:
        raise VideoInputError(f"Invalid audio file {candidate!r}: {exc}") from exc


def validate_subtitle_path(root: Path, candidate: str | Path) -> Path:
    """Validate a local UTF-8 SRT subtitle file inside `root`."""
    try:
        path = validate_input_file(root, candidate, set(SUBTITLE_SUFFIXES), MAX_SUBTITLE_BYTES)
    except UnsafePathError as exc:
        raise VideoInputError(f"Invalid subtitle file {candidate!r}: {exc}") from exc

    try:
        content = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        raise VideoInputError(f"Subtitle file is not valid UTF-8: {path}") from exc
    if not content.strip():
        raise VideoInputError(f"Subtitle file contains only whitespace: {path}")
    return path


def resolve_output_video_path(root: Path, candidate: str | Path) -> Path:
    """Resolve and validate the target `.mp4` output path inside `root`."""
    try:
        resolved = resolve_within(root, candidate)
        validate_filename(resolved.name)
    except UnsafePathError as exc:
        raise VideoInputError(f"Invalid output path {candidate!r}: {exc}") from exc

    if resolved.suffix.lower() != ".mp4":
        raise VideoInputError(f"Output file must end with .mp4: {resolved}")
    return resolved


def escape_ffmpeg_filter_path(path: Path) -> str:
    """Escape a filesystem path for FFmpeg's `subtitles` / `ass` filter option syntax.

    FFmpeg filtergraph parsing treats `\\`, `:`, `'`, `[`, `]`, `,`, `;` specially.
    Using forward slashes avoids Windows backslash ambiguity, while `:` (drive letter)
    and `'` still need escaping.
    """
    text = path.resolve().as_posix()
    for ch in ("\\", ":", "'", "[", "]", ",", ";"):
        text = text.replace(ch, f"\\{ch}")
    return text
