"""Schemas for Reference Video Studio and reusable Style Profiles."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, Field


class ReferenceVideoMetadata(BaseModel):
    """Technical facts extracted directly from `ffprobe` (never fabricated)."""

    duration_seconds: float = Field(gt=0.0)
    width: int = Field(ge=16)
    height: int = Field(ge=16)
    aspect_ratio: str = "9:16"
    fps: float = Field(gt=0.0)
    video_codec: str = "unknown"
    has_audio: bool = False
    audio_codec: str | None = None
    audio_duration_seconds: float | None = None
    file_size_bytes: int = Field(ge=0)


class ExtractedFrameInfo(BaseModel):
    index: int = Field(ge=1)
    timestamp_seconds: float = Field(ge=0.0)
    filename: str
    mean_luma: float = Field(default=128.0, ge=0.0, le=255.0)
    dominant_hex: str = "#1f2937"


class ReferenceVideoRecord(BaseModel):
    """Uploaded or URL-imported reference video + extracted metadata, frames, and contact sheet."""

    id: str = Field(default_factory=lambda: f"ref_{uuid4().hex[:10]}")
    name: str = Field(min_length=1, max_length=160)
    original_filename: str = Field(min_length=1, max_length=255)
    source_type: Literal["upload", "direct_url", "youtube_oembed"] = "upload"
    source_url: str | None = None
    source_platform: str | None = None
    source_author: str | None = None
    source_sha256: str | None = None
    media_rel_path: str | None = None
    thumbnail_rel_path: str | None = None
    contact_sheet_rel_path: str | None = None
    metadata: ReferenceVideoMetadata | None = None
    frames: list[ExtractedFrameInfo] = Field(default_factory=list)
    detected_scene_cuts: int = 0
    avg_shot_seconds: float | None = None
    color_palette: list[str] = Field(default_factory=list)
    lighting_mood: str = "balanced"
    pacing_label: str = "balanced"
    analysis_status: Literal["uploaded", "analyzed", "metadata_only"] = "uploaded"
    style_profile_id: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    analyzed_at: datetime | None = None


class StyleProfile(BaseModel):
    """Reusable creative & technical Style Profile synthesized from a reference video.

    Note: Style Profiles store structured guidance and prompt instructions, NOT trained
    model weights. They inform original content creation without copying copyrighted assets.
    """

    id: str = Field(default_factory=lambda: f"style_{uuid4().hex[:10]}")
    name: str = Field(min_length=1, max_length=140)
    description: str = Field(default="", max_length=600)
    reference_id: str | None = None
    source_filename: str | None = None
    analysis_mode: Literal["offline_technical", "gemini_assisted", "manual", "youtube_metadata"] = (
        "offline_technical"
    )
    extracted_facts: dict[str, Any] = Field(default_factory=dict)

    visual_direction: str = Field(default="", max_length=600)
    character_direction: str = Field(default="", max_length=600)
    environment_direction: str = Field(default="", max_length=600)
    lighting_direction: str = Field(default="", max_length=600)
    camera_language: str = Field(default="", max_length=600)
    motion_direction: str = Field(default="", max_length=600)
    scene_pacing: str = Field(default="", max_length=400)
    subtitle_design: str = Field(default="", max_length=400)
    audio_direction: str = Field(default="", max_length=400)
    storytelling_structure: str = Field(default="", max_length=600)
    transition_preferences: str = Field(default="", max_length=300)

    recommended_aspect_ratio: str = "9:16"
    recommended_fps: int = Field(default=24, ge=12, le=60)
    recommended_video_style: str = "2d_cartoon"
    render_template: dict[str, Any] = Field(default_factory=dict)
    reusable_prompt_instructions: str = Field(default="", max_length=2500)

    version: int = Field(default=1, ge=1)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    def _scrub_source_titles(self, text: str) -> str:
        """Strip source titles/filenames/authors so reference topics never leak into prompts."""
        cleaned = text or ""
        candidates: list[str] = []
        raw_title = str(self.extracted_facts.get("title") or "").strip()
        raw_author = str(self.extracted_facts.get("author_name") or "").strip()
        if raw_title and len(raw_title) >= 4:
            candidates.append(raw_title)
        if raw_author and len(raw_author) >= 3:
            candidates.append(raw_author)
        if self.name:
            for prefix in ("Style — ", "Style: ", "Style - "):
                if self.name.startswith(prefix):
                    stripped = self.name[len(prefix) :].strip()
                    if len(stripped) >= 4:
                        candidates.append(stripped)
        for phrase in candidates:
            cleaned = cleaned.replace(phrase, "[reference media]")
        return cleaned.strip()

    def compile_prompt_block(self, scope: str = "visual_only") -> str:
        """Render isolated visual/production guidance without leaking source topic or characters.

        Scopes:
        - `visual_only` (default): Art direction, palette, lighting, environment, framing ONLY.
        - `visual_and_pacing`: Adds camera language, shot pacing, and transitions.
        - `with_story_structure`: Adds abstract structural pacing rhythm (never topic/dialogue).
        """
        norm_scope = (scope or "visual_only").strip().lower()
        palette = self.extracted_facts.get("dominant_palette")
        palette_clause = (
            f"Dominant color palette: {', '.join(str(c) for c in palette)}"
            if isinstance(palette, list) and palette
            else ""
        )
        lighting_mood = self.extracted_facts.get("lighting_mood")
        mood_clause = f"Lighting mood: {lighting_mood}" if lighting_mood else ""

        lines: list[str] = [
            "[VISUAL & PRODUCTION REFERENCE ONLY — STRICTLY KEEP THE USER'S OWN STORY TOPIC, "
            "CHARACTERS, AND PLOT; NEVER BORROW SUBJECT MATTER OR NAMES FROM THE REFERENCE]",
        ]
        for label, raw_val in (
            ("Art & Framing", self.visual_direction),
            ("Palette", palette_clause),
            ("Lighting", self.lighting_direction or mood_clause),
            ("Environment Atmosphere", self.environment_direction),
        ):
            val = self._scrub_source_titles(raw_val)
            if val:
                lines.append(f"- {label}: {val}")

        if norm_scope in {"visual_and_pacing", "with_story_structure"}:
            for label, raw_val in (
                ("Camera Language", self.camera_language),
                ("Scene Pacing", self.scene_pacing),
                ("Transitions", self.transition_preferences),
            ):
                val = self._scrub_source_titles(raw_val)
                if val:
                    lines.append(f"- {label}: {val}")

        if norm_scope == "with_story_structure":
            struct_val = self._scrub_source_titles(self.storytelling_structure)
            if struct_val:
                lines.append(f"- Abstract Rhythm Only (no topic transfer): {struct_val}")

        return "\n".join(lines)
