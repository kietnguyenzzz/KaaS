import json
import subprocess
from pathlib import Path

import pytest

from kaytiee.core.errors import VideoValidationError
from kaytiee.modules.video.schemas import OutputConfig
from kaytiee.modules.video.validator import probe_video, validate_video_output


def _ffprobe_json(
    *,
    format_name: str = "mov,mp4,m4a,3gp,3g2,mj2",
    duration: str = "5.000000",
    video_codec: str = "h264",
    width: int = 1080,
    height: int = 1920,
    fps: str = "30/1",
    audio_codec: str | None = "aac",
) -> str:
    streams = [
        {
            "codec_type": "video",
            "codec_name": video_codec,
            "width": width,
            "height": height,
            "avg_frame_rate": fps,
            "r_frame_rate": fps,
        }
    ]
    if audio_codec is not None:
        streams.append({"codec_type": "audio", "codec_name": audio_codec})
    return json.dumps(
        {"format": {"format_name": format_name, "duration": duration}, "streams": streams}
    )


def _fake_runner(stdout: str, returncode: int = 0, stderr: str = ""):
    def runner(args, timeout):
        return subprocess.CompletedProcess(args, returncode, stdout, stderr)

    return runner


def test_validate_video_output_passes(tmp_path: Path):
    mp4 = tmp_path / "ok.mp4"
    mp4.write_bytes(b"\x00" * 1024)
    result = validate_video_output(
        mp4,
        OutputConfig(),
        require_audio=True,
        runner=_fake_runner(_ffprobe_json()),
    )
    assert result.video_codec == "h264"
    assert (result.width, result.height, result.fps) == (1080, 1920, 30.0)
    assert result.audio_codec == "aac"
    assert result.duration == 5.0


def test_probe_rejects_missing_or_empty_file(tmp_path: Path):
    with pytest.raises(VideoValidationError, match="does not exist"):
        probe_video(tmp_path / "missing.mp4", runner=_fake_runner(_ffprobe_json()))

    empty = tmp_path / "empty.mp4"
    empty.write_bytes(b"")
    with pytest.raises(VideoValidationError, match="empty"):
        probe_video(empty, runner=_fake_runner(_ffprobe_json()))


def test_probe_rejects_ffprobe_failure_and_bad_json(tmp_path: Path):
    mp4 = tmp_path / "bad.mp4"
    mp4.write_bytes(b"not-a-video")

    with pytest.raises(VideoValidationError, match="ffprobe rejected"):
        probe_video(mp4, runner=_fake_runner("", returncode=1, stderr="Invalid data"))

    with pytest.raises(VideoValidationError, match="invalid JSON"):
        probe_video(mp4, runner=_fake_runner("{broken"))


@pytest.mark.parametrize(
    ("overrides", "require_audio", "expected_msg"),
    [
        ({"format_name": "matroska,webm"}, False, "expected mp4"),
        ({"video_codec": "vp9"}, False, "expected 'h264'"),
        ({"width": 720, "height": 1280}, False, "expected 1080x1920"),
        ({"fps": "24/1"}, False, "expected 30 fps"),
        ({"audio_codec": None}, True, "missing audio stream"),
        ({"audio_codec": "mp3"}, True, "expected 'aac'"),
    ],
)
def test_validate_video_output_catches_mismatches(
    tmp_path: Path, overrides: dict, require_audio: bool, expected_msg: str
):
    mp4 = tmp_path / "bad.mp4"
    mp4.write_bytes(b"\x00" * 512)
    with pytest.raises(VideoValidationError, match=expected_msg):
        validate_video_output(
            mp4,
            OutputConfig(),
            require_audio=require_audio,
            runner=_fake_runner(_ffprobe_json(**overrides)),
        )
