from pathlib import Path

import pytest

from kaytiee.core.errors import VideoInputError
from kaytiee.modules.video.paths import (
    escape_ffmpeg_filter_path,
    resolve_output_video_path,
    validate_audio_path,
    validate_media_asset_path,
    validate_subtitle_path,
)
from kaytiee.modules.video.schemas import AssetKind


def test_validate_media_asset_path_ok(tmp_path: Path):
    img = tmp_path / "ảnh sản phẩm" / "demo 01.png"
    img.parent.mkdir(parents=True)
    img.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 16)

    resolved, kind = validate_media_asset_path(tmp_path, "ảnh sản phẩm/demo 01.png")
    assert resolved == img.resolve()
    assert kind is AssetKind.IMAGE


@pytest.mark.parametrize(
    "bad",
    [
        "../outside.png",
        "\\\\server\\share\\img.png",
        "missing.png",
    ],
)
def test_validate_media_asset_path_rejects_unsafe_or_missing(tmp_path: Path, bad: str):
    with pytest.raises(VideoInputError):
        validate_media_asset_path(tmp_path, bad)


def test_validate_audio_and_subtitle_utf8(tmp_path: Path):
    audio = tmp_path / "voice.wav"
    audio.write_bytes(b"RIFF" + b"\x00" * 32)
    assert validate_audio_path(tmp_path, "voice.wav") == audio.resolve()

    srt = tmp_path / "phụ đề tiếng việt.srt"
    srt.write_text("1\n00:00:00,000 --> 00:00:02,000\nXin chào Việt Nam!\n", encoding="utf-8-sig")
    assert validate_subtitle_path(tmp_path, "phụ đề tiếng việt.srt") == srt.resolve()


def test_validate_subtitle_rejects_invalid_utf8_and_blank(tmp_path: Path):
    bad_encoding = tmp_path / "bad.srt"
    bad_encoding.write_bytes(b"\xff\xfe\x80\x81")
    with pytest.raises(VideoInputError, match="UTF-8"):
        validate_subtitle_path(tmp_path, "bad.srt")

    blank = tmp_path / "blank.srt"
    blank.write_text("   \n\t\n", encoding="utf-8")
    with pytest.raises(VideoInputError, match="whitespace"):
        validate_subtitle_path(tmp_path, "blank.srt")


def test_resolve_output_video_path_safety(tmp_path: Path):
    out = resolve_output_video_path(tmp_path, "exports/video thử nghiệm.mp4")
    assert out == (tmp_path / "exports" / "video thử nghiệm.mp4").resolve()

    for bad in ("../escape.mp4", "exports/CON.mp4", "exports/video.mkv"):
        with pytest.raises(VideoInputError):
            resolve_output_video_path(tmp_path, bad)


def test_escape_ffmpeg_filter_path_handles_windows_and_special_chars(tmp_path: Path):
    sample = tmp_path / "folder's [1]" / "phụ đề.srt"
    escaped = escape_ffmpeg_filter_path(sample)
    assert "\\" not in escaped.replace("\\:", "").replace("\\'", "").replace("\\[", "").replace(
        "\\]", ""
    )
    assert "\\:" in escaped  # Windows drive letter colon escaped (e.g. C\:/...)
    assert "\\'" in escaped
    assert "\\[" in escaped and "\\]" in escaped
    assert "phụ đề.srt" in escaped
