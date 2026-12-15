"""Filesystem safety: keep every user-supplied path inside an authorized root."""

from __future__ import annotations

import re
from pathlib import Path, PureWindowsPath

from kaytiee.core.errors import UnsafePathError

# Device names Windows treats specially regardless of extension (e.g. "nul.txt").
_WINDOWS_RESERVED = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}
_INVALID_NAME_CHARS = re.compile(r'[<>:"|?*\x00-\x1f]')


def validate_filename(name: str) -> str:
    """Return `name` if it is a safe single path component, else raise."""
    if not name or name in {".", ".."}:
        raise UnsafePathError(f"Invalid file name: {name!r}")
    if "/" in name or "\\" in name:
        raise UnsafePathError(f"File name must not contain path separators: {name!r}")
    if _INVALID_NAME_CHARS.search(name):
        # Also blocks NTFS alternate data streams ("file.txt:stream").
        raise UnsafePathError(f"File name contains invalid characters: {name!r}")
    if name.endswith((" ", ".")):
        raise UnsafePathError(f"File name must not end with a space or dot: {name!r}")
    if name.split(".")[0].upper() in _WINDOWS_RESERVED:
        raise UnsafePathError(f"File name is a reserved Windows device name: {name!r}")
    return name


def resolve_within(root: Path, candidate: str | Path) -> Path:
    """Resolve `candidate` relative to `root` and guarantee the result stays inside `root`.

    Rejects absolute paths outside root, `..` escapes, drive-relative paths (``C:foo``),
    UNC paths, and symlinks/junctions that point outside root.
    """
    root_resolved = root.resolve()
    raw = str(candidate)
    if not raw.strip():
        raise UnsafePathError("Empty path")

    win = PureWindowsPath(raw)
    if win.drive and not win.root:
        raise UnsafePathError(f"Drive-relative paths are not allowed: {raw!r}")
    if raw.startswith(("\\\\", "//")):
        raise UnsafePathError(f"UNC paths are not allowed: {raw!r}")
    for part in win.parts[1:] if win.anchor else win.parts:
        if part != ".." and _INVALID_NAME_CHARS.search(part):
            raise UnsafePathError(f"Path contains invalid characters: {raw!r}")

    path = Path(raw)
    target = (path if path.is_absolute() else root_resolved / path).resolve()
    if not target.is_relative_to(root_resolved):
        raise UnsafePathError(f"Path escapes allowed directory {root_resolved}: {raw!r}")
    return target


def validate_input_file(
    root: Path,
    candidate: str | Path,
    allowed_suffixes: set[str],
    max_bytes: int,
) -> Path:
    """Validate an existing input file: inside root, regular file, allowed type, size limit."""
    path = resolve_within(root, candidate)
    if not path.is_file():
        raise UnsafePathError(f"Not an existing file: {path}")
    suffix = path.suffix.lower()
    if suffix not in {s.lower() for s in allowed_suffixes}:
        expected = sorted(allowed_suffixes)
        raise UnsafePathError(
            f"File type {suffix or '(none)'} not allowed; expected one of {expected}"
        )
    size = path.stat().st_size
    if size == 0:
        raise UnsafePathError(f"File is empty: {path}")
    if size > max_bytes:
        raise UnsafePathError(f"File too large ({size} bytes > {max_bytes}): {path}")
    return path
