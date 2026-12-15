import json
import shutil
import subprocess
from pathlib import Path

import pytest

from kaytiee.cli import main as cli
from kaytiee.config.settings import VideoEncoderPreference, load_settings
from kaytiee.core.errors import EncoderError, FFmpegRenderError, VideoValidationError
from kaytiee.modules.video import pipeline
from kaytiee.modules.video.schemas import MediaAsset, OutputConfig, RenderJob
from kaytiee.modules.video.validator import validate_video_output

ENCODERS_BOTH = """Encoders:
 ------
 V....D libx264              libx264 H.264
 V....D h264_nvenc           NVIDIA NVENC H.264
 A....D aac                  AAC
"""


def _valid_ffprobe_json(has_audio: bool = False) -> str:
    streams = [
        {
            "codec_type": "video",
            "codec_name": "h264",
            "width": 1080,
            "height": 1920,
            "avg_frame_rate": "30/1",
            "r_frame_rate": "30/1",
        }
    ]
    if has_audio:
        streams.append({"codec_type": "audio", "codec_name": "aac"})
    return json.dumps(
        {"format": {"format_name": "mov,mp4,m4a", "duration": "3.0"}, "streams": streams}
    )


class FakePipelineRunner:
    def __init__(
        self,
        *,
        nvenc_error: str | None = None,
        cpu_error: str | None = None,
        ffprobe_json: str | None = None,
        write_output: bool = True,
    ):
        self.nvenc_error = nvenc_error
        self.cpu_error = cpu_error
        self.ffprobe_json = ffprobe_json or _valid_ffprobe_json()
        self.write_output = write_output
        self.calls: list[list[str]] = []

    def __call__(self, args: list[str], timeout: float) -> subprocess.CompletedProcess[str]:
        self.calls.append(args)
        if "-encoders" in args:
            return subprocess.CompletedProcess(args, 0, ENCODERS_BOTH, "")
        if "-show_format" in args:
            return subprocess.CompletedProcess(args, 0, self.ffprobe_json, "")

        # FFmpeg render invocation
        out_file = Path(args[-1])
        if "h264_nvenc" in args and self.nvenc_error is not None:
            if self.write_output:
                out_file.write_bytes(b"partial")
            return subprocess.CompletedProcess(args, 1, "", self.nvenc_error)
        if "libx264" in args and self.cpu_error is not None:
            return subprocess.CompletedProcess(args, 1, "", self.cpu_error)

        if self.write_output:
            out_file.write_bytes(b"\x00" * 2048)
        return subprocess.CompletedProcess(args, 0, "", "")


def _prepare_sample_image(root: Path, rel: str = "assets/sample.png") -> Path:
    img = root / rel
    img.parent.mkdir(parents=True, exist_ok=True)
    img.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64)
    return img


@pytest.fixture
def fake_binaries(monkeypatch):
    monkeypatch.setattr(pipeline.shutil, "which", lambda name: f"C:/tools/{name}.exe")


def test_pipeline_auto_uses_nvenc_and_leaves_no_temp(tmp_path: Path, fake_binaries):
    _prepare_sample_image(tmp_path)
    settings = load_settings(home=tmp_path, log_to_file=False)
    job = RenderJob(
        assets=[MediaAsset(path=Path("assets/sample.png"), duration=3.0)],
        output_path=Path("storage/exports/out.mp4"),
    )
    runner = FakePipelineRunner()
    res = pipeline.render_video(job, settings, runner=runner)

    assert res.encoder_used == "h264_nvenc"
    assert res.fallback_used is False
    assert res.output_path.is_file()
    leftovers = list(res.output_path.parent.glob("*.tmp.mp4"))
    assert leftovers == []


def test_pipeline_auto_falls_back_to_libx264_on_nvenc_error(tmp_path: Path, fake_binaries):
    _prepare_sample_image(tmp_path)
    settings = load_settings(home=tmp_path, log_to_file=False)
    job = RenderJob(
        assets=[MediaAsset(path=Path("assets/sample.png"), duration=3.0)],
        output_path=Path("storage/exports/fallback.mp4"),
    )
    runner = FakePipelineRunner(nvenc_error="[h264_nvenc @ 0x1] No capable devices found")
    res = pipeline.render_video(job, settings, runner=runner)

    assert res.encoder_used == "libx264"
    assert res.fallback_used is True
    assert res.output_path.is_file()


def test_pipeline_does_not_fallback_on_non_encoder_error(tmp_path: Path, fake_binaries):
    _prepare_sample_image(tmp_path)
    settings = load_settings(home=tmp_path, log_to_file=False)
    job = RenderJob(
        assets=[MediaAsset(path=Path("assets/sample.png"), duration=3.0)],
        output_path=Path("storage/exports/fail.mp4"),
    )
    runner = FakePipelineRunner(nvenc_error="Invalid data found when processing input")
    with pytest.raises(FFmpegRenderError, match="Invalid data"):
        pipeline.render_video(job, settings, runner=runner)

    # Confirm libx264 was never attempted and no partial output file exists
    assert not any("libx264" in c for c in runner.calls)
    assert not (tmp_path / "storage/exports/fail.mp4").exists()
    assert list((tmp_path / "storage/exports").glob("*.tmp.mp4")) == []


def test_pipeline_strict_nvenc_raises_encoder_error_without_fallback(tmp_path: Path, fake_binaries):
    _prepare_sample_image(tmp_path)
    settings = load_settings(home=tmp_path, log_to_file=False)
    job = RenderJob(
        assets=[MediaAsset(path=Path("assets/sample.png"), duration=3.0)],
        output_path=Path("storage/exports/strict.mp4"),
        output=OutputConfig(encoder=VideoEncoderPreference.NVENC),
    )
    runner = FakePipelineRunner(nvenc_error="Cannot load nvcuda.dll")
    with pytest.raises(EncoderError, match="fallback disabled"):
        pipeline.render_video(job, settings, runner=runner)
    assert not (tmp_path / "storage/exports/strict.mp4").exists()


def test_pipeline_validator_failure_removes_temp_and_blocks_output(tmp_path: Path, fake_binaries):
    _prepare_sample_image(tmp_path)
    settings = load_settings(home=tmp_path, log_to_file=False)
    job = RenderJob(
        assets=[MediaAsset(path=Path("assets/sample.png"), duration=3.0)],
        output_path=Path("storage/exports/invalid.mp4"),
    )
    bad_probe = json.dumps(
        {
            "format": {"format_name": "mp4", "duration": "3.0"},
            "streams": [
                {
                    "codec_type": "video",
                    "codec_name": "h264",
                    "width": 720,
                    "height": 1280,
                    "avg_frame_rate": "30/1",
                }
            ],
        }
    )
    runner = FakePipelineRunner(ffprobe_json=bad_probe)
    with pytest.raises(VideoValidationError, match="expected 1080x1920"):
        pipeline.render_video(job, settings, runner=runner)

    assert not (tmp_path / "storage/exports/invalid.mp4").exists()
    assert list((tmp_path / "storage/exports").glob("*.tmp.mp4")) == []


def test_cli_render_returns_1_on_missing_asset(capsys):
    code = cli.main(["render", "--asset", "nope.png", "--output", "storage/exports/x.mp4"])
    assert code == 1
    assert "Error:" in capsys.readouterr().err


# --- Integration tests (require real FFmpeg + ffprobe) ---


def _create_real_test_media(base: Path) -> tuple[Path, Path, Path, Path]:
    """Generate a real PNG, short MP4 clip, WAV audio, and UTF-8 Vietnamese SRT in Unicode paths."""
    ffmpeg = shutil.which("ffmpeg")
    assert ffmpeg is not None
    media_dir = base / "tài nguyên mẫu"
    media_dir.mkdir(parents=True, exist_ok=True)

    img = media_dir / "ảnh sản phẩm 01.png"
    clip = media_dir / "clip dọc 02.mp4"
    audio = media_dir / "giọng đọc mẫu.wav"
    srt = media_dir / "phụ đề tiếng việt.srt"

    subprocess.run(
        [
            ffmpeg,
            "-hide_banner",
            "-y",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=#1e293b:s=1280x720:d=1",
            "-frames:v",
            "1",
            str(img),
        ],
        check=True,
    )
    subprocess.run(
        [
            ffmpeg,
            "-hide_banner",
            "-y",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=640x480:rate=25:duration=2",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(clip),
        ],
        check=True,
    )
    subprocess.run(
        [
            ffmpeg,
            "-hide_banner",
            "-y",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=4",
            str(audio),
        ],
        check=True,
    )
    srt.write_text(
        "1\n"
        "00:00:00,200 --> 00:00:02,000\n"
        "Đánh giá nhanh phụ kiện công nghệ\n\n"
        "2\n"
        "00:00:02,100 --> 00:00:03,800\n"
        "Tiếng Việt có dấu: ă â đ ê ô ơ ư!\n",
        encoding="utf-8",
    )
    return img, clip, audio, srt


@pytest.mark.integration
@pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="FFmpeg/ffprobe not installed",
)
def test_real_render_auto_with_image_video_audio_vietnamese_subtitles(tmp_path: Path):
    img, clip, audio, srt = _create_real_test_media(tmp_path)
    settings = load_settings(home=tmp_path, log_to_file=False)
    job = RenderJob(
        project_name="integration-auto",
        product_name="Bàn phím cơ mini",
        assets=[
            MediaAsset(path=img, duration=2.0),
            MediaAsset(path=clip),
        ],
        audio_path=audio,
        subtitle_path=srt,
        output_path=tmp_path / "storage" / "exports" / "xuất bản thử nghiệm.mp4",
        output=OutputConfig(encoder=VideoEncoderPreference.AUTO),
    )

    res = pipeline.render_video(job, settings)
    assert res.output_path.is_file()
    assert res.encoder_used in {"h264_nvenc", "libx264"}
    assert res.probe.video_codec == "h264"
    assert (res.probe.width, res.probe.height) == (1080, 1920)
    assert abs(res.probe.fps - 30.0) <= 0.1
    assert res.probe.audio_codec == "aac"
    assert res.probe.duration >= 3.5

    # Re-verify independently with ffprobe
    verified = validate_video_output(res.output_path, job.output, require_audio=True)
    assert verified.size_bytes > 0


@pytest.mark.integration
@pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="FFmpeg/ffprobe not installed",
)
def test_real_render_cpu_libx264_and_cli(tmp_path: Path, capsys):
    img, _, audio, srt = _create_real_test_media(tmp_path)
    out = tmp_path / "storage" / "exports" / "cli_cpu_demo.mp4"

    code = cli.main(
        [
            "render",
            "--asset",
            str(img),
            "--asset-duration",
            "3",
            "--audio",
            str(audio),
            "--subtitle",
            str(srt),
            "--output",
            str(out),
            "--encoder",
            "libx264",
            "--json",
        ]
    )
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["encoder_used"] == "libx264"
    assert payload["fallback_used"] is False
    assert payload["probe"]["width"] == 1080
    assert payload["probe"]["height"] == 1920
    assert payload["probe"]["video_codec"] == "h264"
    assert payload["probe"]["audio_codec"] == "aac"
    assert out.is_file()
