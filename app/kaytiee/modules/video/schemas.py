"""Pydantic schemas for video render jobs, output config, and ffprobe results."""

from __future__ import annotations

from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel, Field, field_validator, model_validator

from kaytiee.config.settings import VideoEncoderPreference

IMAGE_SUFFIXES: frozenset[str] = frozenset({".png", ".jpg", ".jpeg", ".webp", ".bmp"})
VIDEO_SUFFIXES: frozenset[str] = frozenset({".mp4", ".mov", ".mkv", ".webm", ".avi"})
AUDIO_SUFFIXES: frozenset[str] = frozenset({".mp3", ".wav", ".aac", ".m4a", ".ogg", ".flac"})
SUBTITLE_SUFFIXES: frozenset[str] = frozenset({".srt"})


class AssetKind(StrEnum):
    IMAGE = "image"
    VIDEO = "video"


def infer_asset_kind(path: Path) -> AssetKind:
    suffix = path.suffix.lower()
    if suffix in IMAGE_SUFFIXES:
        return AssetKind.IMAGE
    if suffix in VIDEO_SUFFIXES:
        return AssetKind.VIDEO
    supported = sorted(IMAGE_SUFFIXES | VIDEO_SUFFIXES)
    raise ValueError(
        f"Unsupported media extension {suffix or '(none)'} for {path.name}; "
        f"expected one of {supported}"
    )


class MediaAsset(BaseModel):
    """One local image or video clip included in the render timeline."""

    path: Path
    kind: AssetKind | None = None
    duration: float | None = Field(default=None, gt=0, le=600)

    @model_validator(mode="after")
    def _infer_and_validate(self) -> MediaAsset:
        inferred = infer_asset_kind(self.path)
        if self.kind is None:
            self.kind = inferred
        elif self.kind is not inferred:
            raise ValueError(
                f"Asset {self.path.name} has extension {self.path.suffix!r} "
                f"which does not match kind={self.kind}"
            )
        if self.kind is AssetKind.IMAGE and self.duration is None:
            self.duration = 4.0
        return self


class OutputConfig(BaseModel):
    """Target vertical video parameters (defaults: 1080x1920, 30 FPS, H.264/AAC MP4)."""

    width: int = Field(default=1080, ge=16, le=4320)
    height: int = Field(default=1920, ge=16, le=4320)
    fps: int = Field(default=30, ge=1, le=120)
    encoder: VideoEncoderPreference = VideoEncoderPreference.AUTO
    nvenc_preset: str = Field(default="p5", min_length=1, max_length=20)
    nvenc_cq: int = Field(default=23, ge=0, le=51)
    cpu_preset: str = Field(default="medium", min_length=1, max_length=20)
    cpu_crf: int = Field(default=23, ge=0, le=51)
    audio_bitrate: str = Field(default="128k", pattern=r"^\d+[kKmM]$")
    pixel_format: str = Field(default="yuv420p", min_length=1, max_length=32)

    @field_validator("width", "height")
    @classmethod
    def _must_be_even(cls, value: int) -> int:
        if value % 2 != 0:
            raise ValueError(f"Video dimension must be even for yuv420p/H.264, got {value}")
        return value


class RenderJob(BaseModel):
    """Input specification for a single local video render."""

    project_name: str = Field(default="default", min_length=1, max_length=120)
    product_name: str | None = Field(default=None, max_length=300)
    script_text: str | None = Field(default=None, max_length=20_000)
    assets: list[MediaAsset] = Field(min_length=1)
    audio_path: Path | None = None
    subtitle_path: Path | None = None
    output_path: Path
    output: OutputConfig = Field(default_factory=OutputConfig)

    @field_validator("audio_path")
    @classmethod
    def _check_audio_suffix(cls, value: Path | None) -> Path | None:
        if value is not None and value.suffix.lower() not in AUDIO_SUFFIXES:
            raise ValueError(
                f"Unsupported audio extension {value.suffix or '(none)'}; "
                f"expected one of {sorted(AUDIO_SUFFIXES)}"
            )
        return value

    @field_validator("subtitle_path")
    @classmethod
    def _check_subtitle_suffix(cls, value: Path | None) -> Path | None:
        if value is not None and value.suffix.lower() not in SUBTITLE_SUFFIXES:
            raise ValueError(
                f"Unsupported subtitle extension {value.suffix or '(none)'}; "
                f"expected one of {sorted(SUBTITLE_SUFFIXES)}"
            )
        return value

    @field_validator("output_path")
    @classmethod
    def _check_output_suffix(cls, value: Path) -> Path:
        if value.suffix.lower() != ".mp4":
            raise ValueError(f"Output path must end with .mp4, got {value}")
        return value


class VideoProbeResult(BaseModel):
    """Verified metadata returned by ffprobe for a rendered video."""

    path: Path
    size_bytes: int = Field(gt=0)
    format_name: str
    video_codec: str
    width: int = Field(gt=0)
    height: int = Field(gt=0)
    fps: float = Field(gt=0)
    duration: float = Field(gt=0)
    audio_codec: str | None = None


class RenderResult(BaseModel):
    """Final outcome of a validated render job."""

    output_path: Path
    encoder_used: str
    fallback_used: bool = False
    probe: VideoProbeResult
    command: list[str]
