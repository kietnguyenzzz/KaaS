"""Schemas for Kaytiee's Expressive Voice Engine (Voice Direction Plans & Reusable Profiles)."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, Field


class DeliveryStyle(StrEnum):
    CONVERSATIONAL = "conversational"
    ENERGETIC = "energetic"
    STORYTELLING = "storytelling"
    SUSPENSEFUL = "suspenseful"
    EDUCATIONAL = "educational"
    PERSUASIVE = "persuasive"
    EMOTIONAL = "emotional"
    CALM = "calm"
    HUMOROUS = "humorous"
    SERIOUS = "serious"
    DRAMATIC = "dramatic"
    FRIENDLY = "friendly"


class VoiceSegment(BaseModel):
    """One directed speech turn with independent emotion, delivery style, and pacing."""

    segment_index: int = Field(ge=1)
    spoken_text: str = Field(min_length=1, max_length=1500)
    emotion: str = Field(default="warm and engaging", max_length=120)
    delivery_style: DeliveryStyle = DeliveryStyle.CONVERSATIONAL
    speaking_rate: Literal["slow", "normal", "brisk"] = "normal"
    emphasis_words: list[str] = Field(default_factory=list, max_length=10)
    pause_before_ms: int = Field(default=0, ge=0, le=3000)
    pause_after_ms: int = Field(default=250, ge=0, le=3000)
    pronunciation_hints: dict[str, str] = Field(default_factory=dict)


class VoiceDirectionPlan(BaseModel):
    """Complete multi-segment voice direction plan for a video or preview."""

    language: Literal["vi", "en"] = "vi"
    segments: list[VoiceSegment] = Field(min_length=1)


class VoiceProfile(BaseModel):
    """Reusable voice identity persisted in `<storage_root>/voices/<id>.json`."""

    id: str = Field(
        default_factory=lambda: f"voice_{uuid4().hex[:8]}",
        min_length=2,
        max_length=64,
        pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_-]*$",
    )
    name: str = Field(min_length=1, max_length=100)
    provider: Literal["gemini_tts", "windows_sapi", "ambient_fallback"] = "gemini_tts"
    model: str = Field(default="gemini-3.8-flash-tts", max_length=100)
    voice_name: str = Field(default="Kore", max_length=80)
    language: Literal["vi", "en"] = "vi"
    description: str = Field(default="", max_length=300)
    default_emotion: str = Field(default="warm and friendly", max_length=120)
    delivery_style: DeliveryStyle = DeliveryStyle.CONVERSATIONAL
    speaking_rate: Literal["slow", "normal", "brisk"] = "normal"
    pronunciation_dictionary: dict[str, str] = Field(default_factory=dict)
    expressive_supported: bool = True
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class VoiceSynthesisResult(BaseModel):
    """Measured output of a real TTS synthesis call."""

    wav_path: Path
    duration_seconds: float = Field(gt=0)
    provider: str
    model: str
    voice_name: str
    expressive: bool
    note: str = ""
