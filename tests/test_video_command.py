from pathlib import Path

import pytest

from kaytiee.modules.video.command import (
    build_filter_complex,
    build_render_command,
    build_scale_pad_filter,
    is_encoder_error,
)
from kaytiee.modules.video.schemas import MediaAsset, OutputConfig, RenderJob


def test_scale_pad_filter_preserves_aspect_ratio():
    filt = build_scale_pad_filter(OutputConfig())
    assert "scale=1080:1920:force_original_aspect_ratio=decrease" in filt
    assert "pad=1080:1920:(ow-iw)/2:(oh-ih)/2:color=black" in filt
    assert "setsar=1" in filt
    assert "fps=30" in filt
    assert "format=yuv420p" in filt


def test_build_filter_complex_multi_asset_with_subtitle(tmp_path: Path):
    sub = tmp_path / "vi sub.srt"
    graph, label = build_filter_complex(2, OutputConfig(), subtitle_path=sub)
    assert "[0:v]" in graph and "[1:v]" in graph
    assert "concat=n=2:v=1:a=0[vcat]" in graph
    assert "subtitles=filename=" in graph
    assert "charenc=UTF-8" in graph
    assert label == "[vout]"


def test_build_render_command_nvenc_with_audio_and_subtitle(tmp_path: Path):
    job = RenderJob(
        assets=[MediaAsset(path=tmp_path / "a.png", duration=5.0)],
        audio_path=tmp_path / "voice.wav",
        subtitle_path=tmp_path / "sub.srt",
        output_path=tmp_path / "out.mp4",
    )
    cmd = build_render_command(
        job,
        ffmpeg_path="ffmpeg",
        encoder="h264_nvenc",
        target_output_path=tmp_path / "tmp.mp4",
    )
    assert cmd[0] == "ffmpeg"
    assert "-loop" in cmd and "5.000" in cmd
    assert "-c:v" in cmd and "h264_nvenc" in cmd
    assert "-c:a" in cmd and "aac" in cmd
    assert "-shortest" in cmd
    assert "-movflags" in cmd and "+faststart" in cmd
    assert cmd[-1] == str(tmp_path / "tmp.mp4")


def test_build_render_command_cpu_without_audio(tmp_path: Path):
    job = RenderJob(
        assets=[MediaAsset(path=tmp_path / "clip.mp4")],
        output_path=tmp_path / "out.mp4",
    )
    cmd = build_render_command(
        job,
        ffmpeg_path="ffmpeg",
        encoder="libx264",
        target_output_path=tmp_path / "tmp.mp4",
    )
    assert "-an" in cmd
    assert "-c:a" not in cmd
    assert "libx264" in cmd
    assert "-crf" in cmd


@pytest.mark.parametrize(
    "stderr",
    [
        "Cannot load nvcuda.dll",
        "[h264_nvenc @ 000001] No capable devices found",
        "Driver does not support the required nvenc API version",
        "OpenEncodeSessionEx failed: incompatible client key",
        "Unknown encoder 'h264_nvenc'",
        "Error while opening encoder for output stream #0:0",
    ],
)
def test_is_encoder_error_true(stderr: str):
    assert is_encoder_error(stderr) is True


@pytest.mark.parametrize(
    "stderr",
    [
        "No such file or directory",
        "Invalid data found when processing input",
        "No such filter: 'badfilter'",
        "Error initializing complex filters",
        "Permission denied",
    ],
)
def test_is_encoder_error_false(stderr: str):
    assert is_encoder_error(stderr) is False
