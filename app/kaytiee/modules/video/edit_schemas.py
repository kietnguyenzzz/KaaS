"""Pydantic schemas for the KaaS Essential Video Edit (rough-cut) module."""

from __future__ import annotations

import math
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from uuid import uuid4

from pydantic import BaseModel, Field, field_validator, model_validator

from kaytiee.modules.video.schemas import AUDIO_SUFFIXES, IMAGE_SUFFIXES, VIDEO_SUFFIXES

MAX_SEGMENT_DURATION_MS = 3_600_000  # 1 hour
MAX_SEGMENTS_PER_PROJECT = 50


class EditAspectRatio(StrEnum):
    VERTICAL_9_16 = "9:16"
    LANDSCAPE_16_9 = "16:9"
    SQUARE_1_1 = "1:1"

    def dimensions(self, mode: EditRenderMode) -> tuple[int, int]:
        """Return `(width, height)` for preview or final render."""
        if mode is EditRenderMode.PREVIEW:
            return {
                EditAspectRatio.VERTICAL_9_16: (540, 960),
                EditAspectRatio.LANDSCAPE_16_9: (960, 540),
                EditAspectRatio.SQUARE_1_1: (540, 540),
            }[self]
        return {
            EditAspectRatio.VERTICAL_9_16: (1080, 1920),
            EditAspectRatio.LANDSCAPE_16_9: (1920, 1080),
            EditAspectRatio.SQUARE_1_1: (1080, 1080),
        }[self]


class EditFitMode(StrEnum):
    FIT = "fit"
    FILL = "fill"


class LogoPosition(StrEnum):
    TOP_LEFT = "top-left"
    TOP_RIGHT = "top-right"
    BOTTOM_LEFT = "bottom-left"
    BOTTOM_RIGHT = "bottom-right"


class EditRenderMode(StrEnum):
    PREVIEW = "preview"
    FINAL = "final"


class EditSegment(BaseModel):
    """A single trimmed, speed-adjusted clip segment on the rough-cut timeline."""

    id: str = Field(default_factory=lambda: f"seg_{uuid4().hex[:8]}", min_length=1, max_length=64)
    source_path: str = Field(min_length=1, max_length=1000)
    start_ms: int = Field(ge=0)
    end_ms: int = Field(gt=0)
    order: int = Field(default=0, ge=0)
    keep: bool = True
    volume: float = Field(default=1.0, ge=0.0, le=2.0)
    speed: float = Field(default=1.0, ge=0.5, le=2.0)
    label: str | None = Field(default=None, max_length=120)
    transcript_text: str | None = Field(default=None, max_length=2000)

    @field_validator("source_path")
    @classmethod
    def _validate_source_extension(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("source_path must not be empty")
        suffix = Path(cleaned).suffix.lower()
        if suffix not in VIDEO_SUFFIXES:
            raise ValueError(
                f"Unsupported video extension {suffix or '(none)'} for {cleaned!r}; "
                f"expected one of {sorted(VIDEO_SUFFIXES)}"
            )
        return cleaned

    @field_validator("volume", "speed")
    @classmethod
    def _validate_finite(cls, value: float) -> float:
        if not math.isfinite(value):
            raise ValueError("Value must be finite")
        return value

    @model_validator(mode="after")
    def _validate_timestamps(self) -> EditSegment:
        if self.start_ms >= self.end_ms:
            raise ValueError(
                f"Segment {self.id!r} requires 0 <= start_ms < end_ms "
                f"(got start_ms={self.start_ms}, end_ms={self.end_ms})"
            )
        duration = self.end_ms - self.start_ms
        if duration > MAX_SEGMENT_DURATION_MS:
            raise ValueError(
                f"Segment {self.id!r} duration {duration}ms exceeds limit "
                f"{MAX_SEGMENT_DURATION_MS}ms"
            )
        return self

    @property
    def duration_ms(self) -> int:
        return self.end_ms - self.start_ms

    @property
    def effective_duration_ms(self) -> int:
        return max(1, round((self.end_ms - self.start_ms) / self.speed))


class EditCaption(BaseModel):
    """An inline UTF-8 subtitle cue synced to the edited timeline."""

    id: str = Field(default_factory=lambda: f"cap_{uuid4().hex[:8]}", min_length=1, max_length=64)
    start_ms: int = Field(ge=0)
    end_ms: int = Field(gt=0)
    text: str = Field(min_length=1, max_length=500)

    @field_validator("text")
    @classmethod
    def _strip_text(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Caption text must not be empty")
        return cleaned

    @model_validator(mode="after")
    def _validate_range(self) -> EditCaption:
        if self.start_ms >= self.end_ms:
            raise ValueError(
                f"Caption {self.id!r} requires start_ms < end_ms "
                f"(got start_ms={self.start_ms}, end_ms={self.end_ms})"
            )
        return self


class EditAudioMix(BaseModel):
    """Basic audio mixing levels and optional BGM/voiceover tracks."""

    clip_volume: float = Field(default=1.0, ge=0.0, le=2.0)
    bgm_path: str | None = Field(default=None, max_length=1000)
    bgm_volume: float = Field(default=0.15, ge=0.0, le=2.0)
    voice_path: str | None = Field(default=None, max_length=1000)
    voice_volume: float = Field(default=1.0, ge=0.0, le=2.0)

    @field_validator("clip_volume", "bgm_volume", "voice_volume")
    @classmethod
    def _validate_finite(cls, value: float) -> float:
        if not math.isfinite(value):
            raise ValueError("Audio volume must be finite")
        return value

    @field_validator("bgm_path", "voice_path")
    @classmethod
    def _validate_audio_ext(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            return None
        suffix = Path(cleaned).suffix.lower()
        if suffix not in AUDIO_SUFFIXES:
            raise ValueError(
                f"Unsupported audio extension {suffix or '(none)'} for {cleaned!r}; "
                f"expected one of {sorted(AUDIO_SUFFIXES)}"
            )
        return cleaned


class EditFraming(BaseModel):
    """Output aspect ratio, scale/pad/crop mode, blur background, and optional logo watermark."""

    aspect_ratio: EditAspectRatio = EditAspectRatio.VERTICAL_9_16
    fit_mode: EditFitMode = EditFitMode.FIT
    blur_background: bool = False
    logo_path: str | None = Field(default=None, max_length=1000)
    logo_position: LogoPosition = LogoPosition.TOP_RIGHT
    logo_scale: float = Field(default=0.14, ge=0.05, le=0.35)
    logo_opacity: float = Field(default=0.85, ge=0.1, le=1.0)

    @field_validator("logo_path")
    @classmethod
    def _validate_logo_ext(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            return None
        suffix = Path(cleaned).suffix.lower()
        if suffix not in IMAGE_SUFFIXES:
            raise ValueError(
                f"Unsupported logo image extension {suffix or '(none)'} for {cleaned!r}; "
                f"expected one of {sorted(IMAGE_SUFFIXES)}"
            )
        return cleaned


class EditTemplate(BaseModel):
    """Reusable DHB-style render template (framing, blur, logo, audio mix, default hook)."""

    id: str = Field(
        default_factory=lambda: f"tpl_{uuid4().hex[:10]}",
        min_length=1,
        max_length=64,
    )
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=500)
    framing: EditFraming = Field(default_factory=EditFraming)
    audio: EditAudioMix = Field(default_factory=EditAudioMix)
    hook_title_default: str = Field(default="", max_length=200)
    created_at: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())
    updated_at: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())

    @field_validator("name")
    @classmethod
    def _clean_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Template name must not be empty")
        return cleaned


class EditProject(BaseModel):
    """Persistent, non-destructive rough-cut edit project."""

    id: str = Field(
        default_factory=lambda: f"edit_{uuid4().hex[:10]}",
        min_length=1,
        max_length=64,
    )
    title: str = Field(default="Dự án chỉnh sửa mới", min_length=1, max_length=200)
    status: str = Field(default="draft", pattern="^(draft|READY_FOR_REVIEW)$")
    segments: list[EditSegment] = Field(min_length=1, max_length=MAX_SEGMENTS_PER_PROJECT)
    hook_title: str = Field(default="", max_length=200)
    captions: list[EditCaption] = Field(default_factory=list, max_length=500)
    audio: EditAudioMix = Field(default_factory=EditAudioMix)
    framing: EditFraming = Field(default_factory=EditFraming)
    source_render_job_id: str | None = Field(default=None, max_length=64)
    last_preview_job_id: str | None = Field(default=None, max_length=64)
    last_final_job_id: str | None = Field(default=None, max_length=64)
    created_at: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())
    updated_at: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())

    @field_validator("title")
    @classmethod
    def _clean_title(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("title must not be empty")
        return cleaned

    @model_validator(mode="after")
    def _check_unique_segment_ids(self) -> EditProject:
        ids = [seg.id for seg in self.segments]
        if len(ids) != len(set(ids)):
            raise ValueError("Segment IDs must be unique within an EditProject")
        return self

    def ordered_segments(self) -> list[EditSegment]:
        """Return all segments sorted by `(order, original_index)`."""
        return [
            seg
            for _, seg in sorted(
                enumerate(self.segments),
                key=lambda item: (item[1].order, item[0]),
            )
        ]

    def active_segments(self) -> list[EditSegment]:
        """Return only kept (`keep=True`) segments in timeline order."""
        return [seg for seg in self.ordered_segments() if seg.keep]

    def total_effective_duration_ms(self) -> int:
        """Return total duration of all active segments in milliseconds."""
        return sum(seg.effective_duration_ms for seg in self.active_segments())
