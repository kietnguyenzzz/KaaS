"""Domain schemas for Universal Character Studio, FK Poses, and Multi-Style Storyboards."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, Field, computed_field

from kaytiee.models.review import Actor, ActorKind, ReviewEvent, ReviewStatus
from kaytiee.modules.content.schemas import AIUsageRecord, ContentLanguage
from kaytiee.skills.schemas import VideoStyle


class CharacterStyle(StrEnum):
    STICKMAN = "stickman"
    CARTOON_2D = "2d_cartoon"
    CHIBI = "chibi"
    MASCOT = "mascot"
    ROBOT = "robot"
    CUSTOM = "custom"


class CharacterSpecies(StrEnum):
    STICKMAN = "stickman"
    HUMAN_CARTOON = "human_cartoon"
    MASCOT = "mascot"
    CHIBI = "chibi"
    ANIMAL = "animal"
    FANTASY_CREATURE = "fantasy_creature"
    ROBOT = "robot"
    MONSTER = "monster"
    SUPERHERO = "superhero"
    EDUCATIONAL_AVATAR = "educational_avatar"
    BRAND_CHARACTER = "brand_character"
    CUSTOM = "custom"


class VisualStylePreset(StrEnum):
    MINIMALIST_STICKMAN = "minimalist_stickman"
    FLAT_VECTOR_2D = "2d_flat_vector"
    CARTOON_2D = "2d_cartoon"
    CHIBI = "chibi"
    COMIC_ILLUSTRATION = "comic_illustration"
    STORYBOOK = "storybook"
    CUTOUT_PAPER = "cutout_paper"
    PIXEL_ART = "pixel_art"
    CLAY_INSPIRED = "clay_inspired"
    ANIME_INSPIRED = "anime_inspired"
    MINIMAL_LINE_ART = "minimal_line_art"
    BRAND_MASCOT = "brand_mascot"
    CUSTOM = "custom"


class HeadShape(StrEnum):
    ROUND = "round"
    OVAL = "oval"
    SQUARE = "square"
    ROBOT_BOX = "robot_box"
    CAT_EARS = "cat_ears"
    BEAR_EARS = "bear_ears"


class BodyShape(StrEnum):
    STICK = "stick"
    SLIM = "slim"
    STANDARD = "standard"
    CHIBI = "chibi"
    ROUND_MASCOT = "round_mascot"
    ROBOTIC = "robotic"


class HairStyle(StrEnum):
    NONE = "none"
    SPIKY = "spiky"
    BOB = "bob"
    CURLY = "curly"
    MESSY = "messy"
    PONYTAIL = "ponytail"
    ANTENNA = "antenna"


class EyeStyle(StrEnum):
    DOT = "dot"
    ANIME_SPARKLE = "anime_sparkle"
    EXPRESSIVE_OVAL = "expressive_oval"
    VISOR = "visor"
    CARTOON_BIG = "cartoon_big"


class OutfitStyle(StrEnum):
    NONE = "none"
    HOODIE = "hoodie"
    SUIT = "suit"
    TSHIRT = "tshirt"
    LAB_COAT = "lab_coat"
    ARMOR = "armor"
    CAPE_HERO = "cape_hero"


class CharacterAccessory(StrEnum):
    NONE = "none"
    GLASSES = "glasses"
    TIE = "tie"
    HAT = "hat"
    CAPE = "cape"
    POINTER = "pointer"


class ExpressionName(StrEnum):
    NEUTRAL = "neutral"
    HAPPY = "happy"
    SAD = "sad"
    ANGRY = "angry"
    THINKING = "thinking"
    SURPRISED = "surprised"
    SERIOUS = "serious"
    TALKING = "talking"


class PoseName(StrEnum):
    IDLE = "idle"
    WAVE = "wave"
    POINT_RIGHT = "point_right"
    POINT_UP = "point_up"
    THINK = "think"
    EXPLAIN_OPEN = "explain_open"
    WALK_A = "walk_a"
    WALK_B = "walk_b"
    RUN_A = "run_a"
    RUN_B = "run_b"
    JUMP = "jump"
    SIT = "sit"
    HOLD_OBJECT = "hold_object"
    CELEBRATE = "celebrate"
    SHRUG = "shrug"


class PropName(StrEnum):
    NONE = "none"
    LIGHTBULB = "lightbulb"
    CHART_UP = "chart_up"
    CHECKMARK = "checkmark"
    QUESTION_MARK = "question_mark"
    WARNING = "warning"
    BOX = "box"
    LAPTOP = "laptop"
    HEART = "heart"


class CameraMove(StrEnum):
    STATIC = "static"
    ZOOM_IN = "zoom_in"
    ZOOM_OUT = "zoom_out"
    PAN_LEFT = "pan_left"
    PAN_RIGHT = "pan_right"


class BackgroundTheme(StrEnum):
    CLEAN_LIGHT = "clean_light"
    WARM_PAPER = "warm_paper"
    CHALKBOARD = "chalkboard"
    STUDIO_DARK = "studio_dark"
    PASTEL_BLUE = "pastel_blue"


class RenderMode(StrEnum):
    VECTOR = "vector"
    KEYFRAME_MOTION = "keyframe_motion"
    OMNI_VIDEO = "omni_video"


class ProductionProfile(StrEnum):
    OFFLINE_PREVIEW = "offline_preview"  # Local/free preview — no paid media generation
    AI_PRODUCTION = "ai_production"  # Customer BYOK live AI image/video/voice production


class ContentMode(StrEnum):
    """Separates narrative intent from visual rendering style."""

    STORYTELLING = "storytelling"
    EXPLAINER = "explainer"
    PRODUCT_AD = "product_ad"


class StyleProfileScope(StrEnum):
    """Controls which aspects of a Reference Style Profile influence generation."""

    VISUAL_ONLY = "visual_only"
    VISUAL_AND_PACING = "visual_and_pacing"
    WITH_STORY_STRUCTURE = "with_story_structure"


def infer_content_mode(
    video_style: VideoStyle, explicit_mode: ContentMode | None = None
) -> ContentMode:
    """Resolve content mode cleanly while preserving backward compatibility with legacy styles."""
    if explicit_mode is not None:
        return explicit_mode
    if video_style is VideoStyle.PRODUCT_AD:
        return ContentMode.PRODUCT_AD
    if video_style in {VideoStyle.STICKMAN_EXPLAINER, VideoStyle.GENERAL_EXPLAINER}:
        return ContentMode.EXPLAINER
    return ContentMode.STORYTELLING


class AspectRatio(StrEnum):
    PORTRAIT_9_16 = "9:16"
    LANDSCAPE_16_9 = "16:9"
    SQUARE_1_1 = "1:1"

    def dimensions(self) -> tuple[int, int]:
        if self is AspectRatio.LANDSCAPE_16_9:
            return (1920, 1080)
        if self is AspectRatio.SQUARE_1_1:
            return (1080, 1080)
        return (1080, 1920)

    def internal_dimensions(self) -> tuple[int, int]:
        if self is AspectRatio.LANDSCAPE_16_9:
            return (960, 540)
        if self is AspectRatio.SQUARE_1_1:
            return (540, 540)
        return (540, 960)


class CharacterPalette(BaseModel):
    stroke_color: str = Field(default="#1e293b", pattern=r"^#[0-9a-fA-F]{6}$")
    fill_color: str = Field(default="#f8fafc", pattern=r"^#[0-9a-fA-F]{6}$")
    accent_color: str = Field(default="#4f46e5", pattern=r"^#[0-9a-fA-F]{6}$")
    outfit_color: str = Field(default="#3b82f6", pattern=r"^#[0-9a-fA-F]{6}$")
    hair_color: str = Field(default="#1e293b", pattern=r"^#[0-9a-fA-F]{6}$")


class CharacterProportions(BaseModel):
    head_radius: float = Field(default=34.0, ge=20.0, le=55.0)
    torso_length: float = Field(default=96.0, ge=60.0, le=140.0)
    arm_length: float = Field(default=74.0, ge=45.0, le=110.0)
    leg_length: float = Field(default=92.0, ge=55.0, le=130.0)
    stroke_width: float = Field(default=8.0, ge=4.0, le=16.0)


class CharacterDesignOutput(BaseModel):
    """Structured schema generated by Gemini AI Character Designer for ANY character type."""

    name: str = Field(min_length=1, max_length=80)
    role: str = Field(min_length=1, max_length=160)
    description: str = Field(default="", max_length=600)
    personality: str = Field(default="friendly, clear, engaging", max_length=240)
    age_range: str | None = Field(default=None, max_length=60)
    style: CharacterStyle = CharacterStyle.STICKMAN
    species_type: CharacterSpecies = CharacterSpecies.STICKMAN
    visual_style: VisualStylePreset = VisualStylePreset.MINIMALIST_STICKMAN
    custom_style_description: str | None = Field(default=None, max_length=400)
    head_shape: HeadShape = HeadShape.ROUND
    body_shape: BodyShape = BodyShape.STICK
    hair_style: HairStyle = HairStyle.NONE
    eye_style: EyeStyle = EyeStyle.DOT
    outfit_style: OutfitStyle = OutfitStyle.NONE
    palette: CharacterPalette = Field(default_factory=CharacterPalette)
    proportions: CharacterProportions = Field(default_factory=CharacterProportions)
    accessories: list[CharacterAccessory] = Field(default_factory=list, max_length=4)
    default_expression: ExpressionName = ExpressionName.HAPPY
    default_pose: PoseName = PoseName.EXPLAIN_OPEN
    signature_traits: list[str] = Field(default_factory=list, max_length=8)


class CharacterReferenceAsset(BaseModel):
    """Verified raster reference image owned by a specific character in `storage/characters/`."""

    id: str = Field(default_factory=lambda: f"refimg_{uuid4().hex[:10]}")
    rel_path: str = Field(min_length=1, max_length=300)
    original_filename: str = Field(default="reference.png", max_length=160)
    mime_type: str = Field(default="image/png", max_length=40)
    width: int = Field(default=512, ge=16, le=8192)
    height: int = Field(default=512, ge=16, le=8192)
    size_bytes: int = Field(default=0, ge=0)
    sha256: str = Field(default="", max_length=64)
    is_primary: bool = False
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class CharacterSpec(CharacterDesignOutput):
    """Persistent, reusable, versioned character identity in Kaytiee's Character Library."""

    id: str = Field(
        default_factory=lambda: f"char_{uuid4().hex[:10]}",
        min_length=2,
        max_length=64,
        pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_-]*$",
    )
    version: int = Field(default=1, ge=1)
    created_by: Literal["gemini", "mock", "manual", "preset", "upload"] = "manual"
    model: str | None = None
    voice_profile_id: str | None = None
    reference_images: list[str] = Field(default_factory=list)
    reference_assets: list[CharacterReferenceAsset] = Field(default_factory=list, max_length=6)
    primary_reference_id: str | None = None
    category: str = Field(default="general", max_length=60)
    tags: list[str] = Field(default_factory=list, max_length=12)
    is_favorite: bool = False
    custom_attributes: dict[str, Any] = Field(default_factory=dict)
    version_history: list[dict[str, Any]] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    @property
    def has_uploaded_references(self) -> bool:
        return bool(self.reference_assets or self.reference_images)

    def ordered_reference_rel_paths(self) -> list[str]:
        """Return deduplicated relative paths with the primary reference image strictly first."""
        ordered: list[str] = []
        seen: set[str] = set()
        primary_asset = None
        if self.primary_reference_id:
            primary_asset = next(
                (a for a in self.reference_assets if a.id == self.primary_reference_id), None
            )
        if primary_asset is None:
            primary_asset = next((a for a in self.reference_assets if a.is_primary), None)
        if primary_asset is not None:
            ordered.append(primary_asset.rel_path)
            seen.add(primary_asset.rel_path)
        for asset in self.reference_assets:
            if asset.rel_path not in seen:
                ordered.append(asset.rel_path)
                seen.add(asset.rel_path)
        for legacy_rel in self.reference_images:
            if legacy_rel and legacy_rel not in seen:
                ordered.append(legacy_rel)
                seen.add(legacy_rel)
        return ordered


class StoryboardScene(BaseModel):
    """One animated shot in a multi-aspect storyboard (supports multi-character + voice cues)."""

    scene_index: int = Field(ge=1, le=80)
    duration_seconds: float = Field(default=3.5, ge=1.5, le=15.0)
    narration: str = Field(min_length=1, max_length=600)
    on_screen_text: str = Field(min_length=1, max_length=140)
    pose: PoseName = PoseName.EXPLAIN_OPEN
    next_pose: PoseName = PoseName.POINT_RIGHT
    expression: ExpressionName = ExpressionName.TALKING
    prop: PropName = PropName.NONE
    camera: CameraMove = CameraMove.STATIC
    background_theme: BackgroundTheme = BackgroundTheme.CLEAN_LIGHT
    secondary_character_id: str | None = Field(default=None, max_length=64)
    secondary_pose: PoseName = PoseName.IDLE
    voice_emotion: str = Field(default="warm and engaging", max_length=80)
    voice_delivery_style: str = Field(default="conversational", max_length=80)
    speaker: str | None = Field(default=None, max_length=80)
    story_beat: str | None = Field(default=None, max_length=80)
    scene_goal: str | None = Field(default=None, max_length=260)
    character_action: str | None = Field(default=None, max_length=320)
    sound_effects: str | None = Field(default=None, max_length=200)
    transition_description: str | None = Field(default=None, max_length=160)
    visual_prompt: str | None = Field(default=None, max_length=1000)
    environment_prompt: str | None = Field(default=None, max_length=400)
    keyframe_image_path: str | None = Field(default=None, max_length=500)
    video_clip_path: str | None = Field(default=None, max_length=500)


class StoryboardGenerationOutput(BaseModel):
    """Structured JSON schema returned by Gemini/Mock for a multi-scene storyboard."""

    title: str = Field(min_length=1, max_length=200)
    hook_summary: str = Field(min_length=1, max_length=400)
    hook_banner: str | None = Field(default=None, max_length=120)
    affiliate_disclosure: str | None = Field(default=None, max_length=600)
    scenes: list[StoryboardScene] = Field(min_length=2, max_length=60)


class Storyboard(BaseModel):
    """Persisted multi-style animated storyboard bound to reusable CharacterSpec(s)."""

    id: str = Field(default_factory=lambda: uuid4().hex)
    topic: str = Field(min_length=1, max_length=300)
    title: str = Field(min_length=1, max_length=200)
    hook_summary: str = Field(min_length=1, max_length=400)
    hook_banner: str | None = Field(default=None, max_length=120)
    video_style: VideoStyle
    content_mode: ContentMode | None = None
    visual_style: VisualStylePreset | None = None
    custom_style_prompt: str | None = Field(default=None, max_length=400)
    style_profile_id: str | None = Field(default=None, max_length=64)
    style_profile_name: str | None = Field(default=None, max_length=120)
    style_profile_scope: StyleProfileScope = StyleProfileScope.VISUAL_ONLY
    target_duration_seconds: float | None = Field(default=None, ge=10.0, le=600.0)
    aspect_ratio: AspectRatio = AspectRatio.PORTRAIT_9_16
    language: ContentLanguage = ContentLanguage.VI
    character_id: str = Field(min_length=1, max_length=64)
    character_name: str = Field(min_length=1, max_length=80)
    secondary_character_id: str | None = None
    voice_profile_id: str | None = None
    product_id: str | None = None
    affiliate_disclosure: str | None = None
    scenes: list[StoryboardScene] = Field(min_length=1)
    status: ReviewStatus = ReviewStatus.READY_FOR_REVIEW
    review_history: list[ReviewEvent] = Field(default_factory=list)
    provider: str = "mock"
    model: str = "mock-affiliate-v1"
    applied_skills: list[dict[str, str]] = Field(default_factory=list)
    usage: list[AIUsageRecord] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    @computed_field  # type: ignore[prop-decorator]
    @property
    def total_duration_seconds(self) -> float:
        return round(sum(s.duration_seconds for s in self.scenes), 3)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def is_mock(self) -> bool:
        return self.provider == "mock"

    @property
    def resolved_content_mode(self) -> ContentMode:
        return infer_content_mode(self.video_style, self.content_mode)

    @property
    def is_approved(self) -> bool:
        return self.status is ReviewStatus.APPROVED

    def apply_human_review(
        self, *, target: ReviewStatus, reviewer_name: str, note: str | None = None
    ) -> None:
        from kaytiee.core.errors import InvalidTransitionError

        if target not in {ReviewStatus.APPROVED, ReviewStatus.CHANGES_REQUESTED}:
            raise InvalidTransitionError(f"Unsupported storyboard review target: {target}")
        if target is ReviewStatus.CHANGES_REQUESTED and not (note and note.strip()):
            raise InvalidTransitionError("Requesting changes requires an explanation note.")
        actor = Actor(kind=ActorKind.HUMAN, name=reviewer_name)
        self.review_history.append(
            ReviewEvent(from_status=self.status, to_status=target, actor=actor, note=note)
        )
        self.status = target
