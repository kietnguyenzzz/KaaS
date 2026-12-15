"""Schemas for Kaytiee's local audited Skills Registry and Skill-to-Gemini Compiler."""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, Field

from kaytiee.core.permissions import PermissionTier


class VideoStyle(StrEnum):
    PRODUCT_AD = "product_ad"
    STICKMAN_EXPLAINER = "stickman_explainer"
    STICKMAN_STORYTELLING = "stickman_storytelling"
    CARTOON_2D = "2d_cartoon"
    GENERAL_EXPLAINER = "general_explainer"
    CUSTOM = "custom"


class SkillStage(StrEnum):
    RESEARCH = "research"
    CHARACTER = "character"
    STORYBOARD = "storyboard"
    COPYWRITING = "copywriting"
    ANIMATION = "animation"
    VOICE = "voice"
    EDITING = "editing"
    VIDEO_QA = "video_qa"


class SkillManifest(BaseModel):
    """Parsed YAML frontmatter metadata from a local audited `SKILL.md` file."""

    id: str = Field(min_length=1, max_length=80, pattern=r"^[a-z0-9][a-z0-9_-]*$")
    name: str = Field(min_length=1, max_length=120)
    version: str = Field(default="1.0.0", min_length=1, max_length=32)
    description: str = Field(min_length=1, max_length=500)
    supported_styles: list[VideoStyle] = Field(min_length=1)
    pipeline_stage: SkillStage
    max_context_chars: int = Field(default=1800, ge=200, le=6000)
    requires_tier: PermissionTier = PermissionTier.READ_ONLY
    source_reference: str = Field(default="kaytiee-internal", max_length=200)
    dependencies: list[str] = Field(default_factory=list)
    constraints: list[str] = Field(default_factory=list)
    quality_standards: list[str] = Field(default_factory=list)
    output_schema: str | None = Field(default=None, max_length=120)
    enabled: bool = True
    sha256: str = Field(default="", max_length=64)


class LoadedSkill(BaseModel):
    """Audited local skill content ready for compilation into Gemini context."""

    manifest: SkillManifest
    instructions: str = Field(min_length=1)


class CompiledSkillContext(BaseModel):
    """Compiled prompt context produced by SkillToGeminiCompiler."""

    video_style: VideoStyle
    stage: SkillStage
    applied_skills: list[dict[str, str]] = Field(default_factory=list)
    system_instruction: str
    total_chars: int = Field(ge=0)
