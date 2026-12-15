"""UTF-8 SRT subtitle generator from multi-scene Storyboards (9:16 mobile safe-zone friendly)."""

from __future__ import annotations

import textwrap
from pathlib import Path

from kaytiee.modules.animation.schemas import Storyboard


def _format_srt_time(seconds: float) -> str:
    ms_total = max(0, round(seconds * 1000))
    hours, rem = divmod(ms_total, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, millis = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"


def _wrap_caption_lines(text: str, max_chars: int = 26) -> list[str]:
    cleaned = " ".join(text.split()).strip()
    if not cleaned:
        return []
    wrapped = textwrap.wrap(cleaned, width=max_chars, break_long_words=False)
    if len(wrapped) <= 2:
        return wrapped
    # Chunk into 2-line caption cues for comfortable phone viewing.
    cues: list[str] = []
    for idx in range(0, len(wrapped), 2):
        cues.append("\n".join(wrapped[idx : idx + 2]))
    return cues


def build_srt_from_storyboard(storyboard: Storyboard, *, max_chars_per_line: int = 26) -> str:
    """Convert `storyboard.scenes` narration into timed UTF-8 SRT subtitle cues."""
    blocks: list[str] = []
    cue_num = 1
    cursor = 0.0

    for scene in storyboard.scenes:
        start = cursor
        end = cursor + scene.duration_seconds
        cursor = end

        text = scene.narration.strip() or scene.on_screen_text.strip()
        chunks = _wrap_caption_lines(text, max_chars=max_chars_per_line)
        if not chunks:
            continue

        # If wrapped into >2 lines, distribute evenly across the scene duration.
        cue_list = ["\n".join(chunks)] if len(chunks) <= 2 and "\n" not in chunks[0] else chunks

        slot = (end - start) / len(cue_list)
        for i, cue_text in enumerate(cue_list):
            c_start = start + i * slot
            c_end = max(c_start + 0.3, start + (i + 1) * slot - 0.05)
            blocks.append(
                f"{cue_num}\n"
                f"{_format_srt_time(c_start)} --> {_format_srt_time(c_end)}\n"
                f"{cue_text}\n"
            )
            cue_num += 1

    return "\n".join(blocks)


def write_storyboard_srt(storyboard: Storyboard, target_path: Path) -> Path:
    """Write UTF-8 SRT file for `storyboard` to `target_path`."""
    target_path.parent.mkdir(parents=True, exist_ok=True)
    content = build_srt_from_storyboard(storyboard)
    target_path.write_text(content, encoding="utf-8", newline="\n")
    return target_path
