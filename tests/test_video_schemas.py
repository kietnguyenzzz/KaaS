from pathlib import Path

import pytest
from pydantic import ValidationError

from kaytiee.config.settings import VideoEncoderPreference
from kaytiee.modules.video.schemas import AssetKind, MediaAsset, OutputConfig, RenderJob


def test_media_asset_infers_kind_and_default_image_duration():
    img = MediaAsset(path=Path("photo.png"))
    assert img.kind is AssetKind.IMAGE
    assert img.duration == 4.0

    vid = MediaAsset(path=Path("clip.mp4"))
    assert vid.kind is AssetKind.VIDEO
    assert vid.duration is None


def test_media_asset_rejects_mismatched_kind_or_bad_extension():
    with pytest.raises(ValidationError):
        MediaAsset(path=Path("photo.png"), kind=AssetKind.VIDEO)
    with pytest.raises(ValidationError):
        MediaAsset(path=Path("doc.pdf"))
    with pytest.raises(ValidationError):
        MediaAsset(path=Path("photo.png"), duration=0)


def test_output_config_defaults_and_validation():
    cfg = OutputConfig()
    assert (cfg.width, cfg.height, cfg.fps) == (1080, 1920, 30)
    assert cfg.encoder is VideoEncoderPreference.AUTO

    with pytest.raises(ValidationError):
        OutputConfig(width=1081)  # odd dimension invalid for yuv420p
    with pytest.raises(ValidationError):
        OutputConfig(audio_bitrate="bad")


def test_render_job_validation():
    job = RenderJob(
        assets=[MediaAsset(path=Path("a.png"))],
        audio_path=Path("voice.wav"),
        subtitle_path=Path("sub.srt"),
        output_path=Path("out.mp4"),
    )
    assert job.output.width == 1080

    with pytest.raises(ValidationError):
        RenderJob(assets=[], output_path=Path("out.mp4"))
    with pytest.raises(ValidationError):
        RenderJob(assets=[MediaAsset(path=Path("a.png"))], output_path=Path("out.mkv"))
    with pytest.raises(ValidationError):
        RenderJob(
            assets=[MediaAsset(path=Path("a.png"))],
            audio_path=Path("voice.txt"),
            output_path=Path("out.mp4"),
        )
    with pytest.raises(ValidationError):
        RenderJob(
            assets=[MediaAsset(path=Path("a.png"))],
            subtitle_path=Path("sub.vtt"),
            output_path=Path("out.mp4"),
        )
