"""FastAPI application for the local-first Kaytiee dashboard."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from dataclasses import asdict
from pathlib import Path
from urllib.parse import unquote
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, HttpUrl, SecretStr, ValidationError

from kaytiee.api.multipart import parse_multipart_request
from kaytiee.config.settings import AIProviderName, Settings, VideoEncoderPreference, load_settings
from kaytiee.core.credentials import (
    BYOKCredentialManager,
    CredentialStorageError,
    CredentialStore,
)
from kaytiee.core.errors import (
    AIAuthError,
    AINetworkError,
    AIRateLimitError,
    AITimeoutError,
    AITokenLimitError,
    KaytieeError,
)
from kaytiee.core.paths import resolve_within
from kaytiee.models.common import Market, Platform
from kaytiee.models.product import ProductFact
from kaytiee.models.review import ReviewStatus
from kaytiee.modules.animation import (
    CharacterLibrary,
    CharacterSpec,
    CharacterStyle,
    StoryboardStore,
    build_character_sheet_svg,
    design_character_with_ai,
    generate_storyboard,
)
from kaytiee.modules.animation.duration import DURATION_PRESETS_SECONDS, plan_duration
from kaytiee.modules.animation.schemas import (
    AspectRatio,
    BodyShape,
    CharacterAccessory,
    CharacterPalette,
    CharacterProportions,
    CharacterSpecies,
    ContentMode,
    ExpressionName,
    EyeStyle,
    HairStyle,
    HeadShape,
    OutfitStyle,
    RenderMode,
    StoryboardScene,
    StyleProfileScope,
    VisualStylePreset,
)
from kaytiee.modules.content.bridge import (
    build_render_job_from_package,
    load_content_package,
    review_content_package,
    save_content_package,
)
from kaytiee.modules.content.extractor import extract_product_page
from kaytiee.modules.content.product_library import ProductLibrary
from kaytiee.modules.content.schemas import ContentLanguage, ProductInput
from kaytiee.modules.content.service import UrlExtractor, generate_content_package
from kaytiee.modules.reference import (
    ReferenceImportError,
    ReferenceLibrary,
    import_reference_from_url,
)
from kaytiee.modules.reference.analyzer import enrich_style_profile_with_gemini_vision
from kaytiee.modules.reference.library import MAX_REFERENCE_UPLOAD_BYTES
from kaytiee.modules.reference.url_importer import (
    DnsResolver,
    StreamOpener,
    _default_dns_resolver,
)
from kaytiee.modules.video.edit_schemas import (
    EditAudioMix,
    EditCaption,
    EditFraming,
    EditProject,
    EditRenderMode,
    EditSegment,
    EditTemplate,
)
from kaytiee.modules.video.editor import generate_ai_captions_for_edit
from kaytiee.modules.video.paths import validate_audio_path, validate_media_asset_path
from kaytiee.modules.video.schemas import VIDEO_SUFFIXES, AssetKind, MediaAsset, OutputConfig
from kaytiee.modules.video.validator import probe_video
from kaytiee.modules.voice import (
    DeliveryStyle,
    GeminiTTSProvider,
    VoiceDirectionPlan,
    VoiceProfile,
    VoiceProfileLibrary,
    VoiceSegment,
    WindowsSAPITTSProvider,
)
from kaytiee.providers.ai.factory import create_ai_provider
from kaytiee.providers.ai.gemini import (
    HttpGetTransport,
    HttpTransport,
    _default_urllib_get_transport,
    _default_urllib_transport,
    check_gemini_connection,
    list_gemini_models,
)
from kaytiee.providers.ai.openai import check_openai_connection, list_openai_models
from kaytiee.providers.registry import PROVIDER_CATALOG, build_provider_summary
from kaytiee.services.job_worker import DurableJobWorker
from kaytiee.skills import SkillLoader, SkillsRegistry, SkillToGeminiCompiler, VideoStyle
from kaytiee.skills.schemas import SkillManifest, SkillStage

log = logging.getLogger(__name__)


class GenerateRequest(BaseModel):
    product_name: str = Field(min_length=1, max_length=300)
    product_url: HttpUrl | None = None
    niche: str = Field(default="technology", min_length=1, max_length=100)
    market: Market = Market.VN
    language: ContentLanguage = ContentLanguage.VI
    platforms: list[Platform] = Field(
        default_factory=lambda: [
            Platform.TIKTOK,
            Platform.FACEBOOK,
            Platform.YOUTUBE_SHORTS,
            Platform.THREADS,
        ],
        min_length=1,
    )
    provided_facts: list[ProductFact] = Field(default_factory=list, max_length=30)
    notes: str | None = Field(default=None, max_length=4000)
    target_duration_seconds: float | None = Field(default=None, ge=10.0, le=600.0)
    style_profile_id: str | None = Field(default=None, max_length=64)
    provider: AIProviderName | None = None


class ReviewRequest(BaseModel):
    action: str = Field(pattern="^(approve|request-changes)$")
    reviewer: str = Field(min_length=1, max_length=100)
    note: str | None = Field(default=None, max_length=2000)


class RenderRequest(BaseModel):
    assets: list[str] = Field(min_length=1, max_length=20)
    audio: str | None = None
    subtitle: str | None = None
    encoder: VideoEncoderPreference = VideoEncoderPreference.AUTO
    width: int = Field(default=1080, ge=16, le=4320)
    height: int = Field(default=1920, ge=16, le=4320)
    fps: int = Field(default=30, ge=1, le=120)


class EditCreateSegmentInput(BaseModel):
    source_path: str = Field(min_length=1, max_length=1000)
    start_ms: int = Field(default=0, ge=0)
    end_ms: int | None = Field(default=None, gt=0)
    volume: float = Field(default=1.0, ge=0.0, le=2.0)
    speed: float = Field(default=1.0, ge=0.5, le=2.0)
    label: str | None = Field(default=None, max_length=120)
    transcript_text: str | None = Field(default=None, max_length=2000)


class EditCreateRequest(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    source_paths: list[str] = Field(default_factory=list, max_length=50)
    segments: list[EditCreateSegmentInput] = Field(default_factory=list, max_length=50)
    source_render_job_id: str | None = Field(default=None, max_length=64)
    hook_title: str = Field(default="", max_length=200)
    captions: list[EditCaption] = Field(default_factory=list, max_length=500)
    audio: EditAudioMix = Field(default_factory=EditAudioMix)
    framing: EditFraming = Field(default_factory=EditFraming)


class EditUpdateRequest(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    segments: list[EditSegment] = Field(min_length=1, max_length=50)
    hook_title: str = Field(default="", max_length=200)
    captions: list[EditCaption] = Field(default_factory=list, max_length=500)
    audio: EditAudioMix = Field(default_factory=EditAudioMix)
    framing: EditFraming = Field(default_factory=EditFraming)


class EditRenderRequest(BaseModel):
    mode: EditRenderMode = EditRenderMode.PREVIEW
    encoder: VideoEncoderPreference = VideoEncoderPreference.AUTO
    fps: int = Field(default=30, ge=1, le=120)


class EditTemplateCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=500)
    framing: EditFraming = Field(default_factory=EditFraming)
    audio: EditAudioMix = Field(default_factory=EditAudioMix)
    hook_title_default: str = Field(default="", max_length=200)


class EditAutoCaptionsRequest(BaseModel):
    topic_hint: str = Field(default="", max_length=600)
    target_language: str = Field(default="vi", max_length=16)
    provider: AIProviderName | None = None


class EditBatchRenderRequest(BaseModel):
    edit_ids: list[str] = Field(min_length=1, max_length=30)
    template_id: str | None = Field(default=None, max_length=64)
    mode: EditRenderMode = EditRenderMode.FINAL
    encoder: VideoEncoderPreference = VideoEncoderPreference.AUTO
    fps: int = Field(default=30, ge=1, le=120)


class CharacterDesignRequest(BaseModel):
    concept: str = Field(min_length=2, max_length=300)
    style: CharacterStyle = CharacterStyle.STICKMAN
    video_style: VideoStyle = VideoStyle.STICKMAN_EXPLAINER
    language: ContentLanguage = ContentLanguage.VI
    character_id: str | None = Field(default=None, pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_-]{1,63}$")
    provider: AIProviderName | None = None


class StoryboardCreateRequest(BaseModel):
    topic: str = Field(min_length=2, max_length=300)
    video_style: VideoStyle = VideoStyle.STICKMAN_EXPLAINER
    content_mode: ContentMode | None = None
    visual_style: VisualStylePreset | None = None
    custom_style_prompt: str | None = Field(default=None, max_length=400)
    aspect_ratio: AspectRatio = AspectRatio.PORTRAIT_9_16
    character_id: str = Field(default="kay_explainer", min_length=2, max_length=64)
    secondary_character_id: str | None = Field(default=None, max_length=64)
    voice_profile_id: str | None = Field(default="vi_energetic_kore", max_length=64)
    product_id: str | None = Field(default=None, max_length=64)
    target_duration_seconds: float | None = Field(default=30.0, ge=10.0, le=600.0)
    style_profile_id: str | None = Field(default=None, max_length=64)
    style_profile_scope: StyleProfileScope = StyleProfileScope.VISUAL_ONLY
    language: ContentLanguage = ContentLanguage.VI
    notes: str | None = Field(default=None, max_length=2000)
    provider: AIProviderName | None = None


class ReferenceAnalyzeRequest(BaseModel):
    profile_name: str | None = Field(default=None, max_length=140)


class StyleProfileUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=140)
    description: str | None = Field(default=None, max_length=600)
    visual_direction: str | None = Field(default=None, max_length=600)
    character_direction: str | None = Field(default=None, max_length=600)
    environment_direction: str | None = Field(default=None, max_length=600)
    lighting_direction: str | None = Field(default=None, max_length=600)
    camera_language: str | None = Field(default=None, max_length=600)
    scene_pacing: str | None = Field(default=None, max_length=400)
    storytelling_structure: str | None = Field(default=None, max_length=600)
    recommended_aspect_ratio: str | None = None
    recommended_video_style: str | None = None
    reusable_prompt_instructions: str | None = Field(default=None, max_length=2500)


class StoryboardUpdateRequest(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    hook_banner: str | None = Field(default=None, max_length=120)
    aspect_ratio: AspectRatio | None = None
    voice_profile_id: str | None = None
    scenes: list[StoryboardScene] | None = None


class StoryboardRenderRequest(BaseModel):
    audio: str | None = None
    bgm: str | None = None
    voice_profile_id: str | None = None
    render_mode: RenderMode = RenderMode.VECTOR
    environment_background: str | None = Field(default=None, max_length=160)
    hook_banner: str | None = Field(default=None, max_length=120)
    use_live_gemini: bool = False
    allow_fallback: bool = False
    encoder: VideoEncoderPreference = VideoEncoderPreference.AUTO
    fps: int = Field(default=24, ge=12, le=60)


class ProductImportRequest(BaseModel):
    product_url: HttpUrl
    name: str | None = Field(default=None, max_length=300)
    niche: str = Field(default="technology", min_length=1, max_length=100)
    market: Market = Market.VN
    notes: str | None = Field(default=None, max_length=4000)


class ProductUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=300)
    description: str | None = Field(default=None, max_length=3000)
    notes: str | None = Field(default=None, max_length=4000)
    facts: list[ProductFact] | None = None


class CharacterManualRequest(BaseModel):
    id: str | None = Field(default=None, pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_-]{1,63}$")
    name: str = Field(min_length=1, max_length=80)
    role: str = Field(default="Original Character", min_length=1, max_length=160)
    description: str = Field(default="", max_length=600)
    personality: str = Field(default="friendly, expressive", max_length=240)
    style: CharacterStyle = CharacterStyle.CARTOON_2D
    species_type: CharacterSpecies = CharacterSpecies.HUMAN_CARTOON
    visual_style: VisualStylePreset = VisualStylePreset.CARTOON_2D
    custom_style_description: str | None = Field(default=None, max_length=400)
    head_shape: HeadShape = HeadShape.ROUND
    body_shape: BodyShape = BodyShape.STANDARD
    hair_style: HairStyle = HairStyle.MESSY
    eye_style: EyeStyle = EyeStyle.CARTOON_BIG
    outfit_style: OutfitStyle = OutfitStyle.HOODIE
    palette: CharacterPalette = Field(default_factory=CharacterPalette)
    proportions: CharacterProportions = Field(default_factory=CharacterProportions)
    accessories: list[CharacterAccessory] = Field(default_factory=list, max_length=4)
    default_expression: ExpressionName = ExpressionName.HAPPY
    voice_profile_id: str | None = None
    category: str = Field(default="custom", max_length=60)
    is_favorite: bool = False


class CharacterReviseRequest(BaseModel):
    name: str | None = None
    role: str | None = None
    description: str | None = None
    personality: str | None = None
    style: CharacterStyle | None = None
    species_type: CharacterSpecies | None = None
    visual_style: VisualStylePreset | None = None
    custom_style_description: str | None = None
    head_shape: HeadShape | None = None
    body_shape: BodyShape | None = None
    hair_style: HairStyle | None = None
    eye_style: EyeStyle | None = None
    outfit_style: OutfitStyle | None = None
    palette: CharacterPalette | None = None
    accessories: list[CharacterAccessory] | None = None
    default_expression: ExpressionName | None = None
    voice_profile_id: str | None = None
    is_favorite: bool | None = None
    note: str = Field(default="Edited in Character Studio", max_length=300)


class VoicePreviewRequest(BaseModel):
    text: str = Field(min_length=2, max_length=600)
    voice_profile_id: str = Field(default="vi_energetic_kore", max_length=64)
    emotion: str = Field(default="warm and engaging", max_length=120)
    delivery_style: DeliveryStyle = DeliveryStyle.CONVERSATIONAL
    speaking_rate: str = Field(default="normal", pattern="^(slow|normal|brisk)$")


class ProviderCredentialRequest(BaseModel):
    api_key: SecretStr


class ProviderConfigUpdateRequest(BaseModel):
    enabled: bool | None = None
    selected_models: dict[str, str] | None = None
    custom_pricing: dict[str, float] | None = None


class CustomModelRequest(BaseModel):
    id: str = Field(min_length=2, max_length=120, pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._:-]{1,119}$")
    label: str | None = Field(default=None, max_length=160)
    capability: str = Field(default="text", pattern="^(text|image|video|tts)$")
    notes: str = Field(default="Model tùy chỉnh do người dùng thêm.", max_length=300)
    select_immediately: bool = True


class SkillUpsertRequest(BaseModel):
    id: str | None = Field(default=None, pattern=r"^[a-z0-9][a-z0-9_-]{0,79}$")
    name: str = Field(min_length=1, max_length=120)
    version: str = Field(default="1.0.0", min_length=1, max_length=32)
    description: str = Field(min_length=1, max_length=500)
    supported_styles: list[VideoStyle] = Field(
        default_factory=lambda: [VideoStyle.STICKMAN_EXPLAINER, VideoStyle.CARTOON_2D],
        min_length=1,
    )
    pipeline_stage: SkillStage = SkillStage.STORYBOARD
    max_context_chars: int = Field(default=1800, ge=200, le=6000)
    enabled: bool = True
    instructions: str = Field(min_length=10, max_length=12000)


class AffiliateRenderVideoRequest(BaseModel):
    character_id: str = Field(default="milo_cartoon", min_length=2, max_length=64)
    voice_profile_id: str | None = Field(default="vi_energetic_kore", max_length=64)
    aspect_ratio: AspectRatio = AspectRatio.PORTRAIT_9_16
    render_mode: RenderMode = RenderMode.KEYFRAME_MOTION
    environment_background: str | None = Field(default=None, max_length=160)
    use_live_gemini: bool = True
    allow_fallback: bool = False
    approve_now: bool = True
    fps: int = Field(default=24, ge=12, le=60)


class BillingConfigUpdateRequest(BaseModel):
    mode: str | None = Field(default=None, pattern="^(byok_free|credit_enforced)$")
    rates: dict[str, int] | None = None


class CreditTopupRequest(BaseModel):
    amount: int = Field(ge=1, le=1_000_000)
    note: str = Field(default="Nạp credit thủ công (Admin/Local)", max_length=300)


class CreditEstimateRequest(BaseModel):
    render_mode: RenderMode = RenderMode.KEYFRAME_MOTION
    scenes_count: int = Field(default=5, ge=1, le=200)
    duration_seconds: float = Field(default=30.0, ge=5.0, le=600.0)
    use_live_gemini: bool = True
    voice_profile_id: str | None = None


class ReferenceUrlImportRequest(BaseModel):
    url: str = Field(min_length=1, max_length=2048)
    display_name: str | None = Field(default=None, max_length=160)
    auto_analyze: bool = True


def _has_api_key(config: Settings) -> bool:
    return bool(config.gemini_api_key and config.gemini_api_key.get_secret_value().strip())


def create_app(
    settings: Settings | None = None,
    *,
    gemini_transport: HttpTransport = _default_urllib_transport,
    gemini_get_transport: HttpGetTransport = _default_urllib_get_transport,
    url_extractor: UrlExtractor = extract_product_page,
    credential_store: CredentialStore | None = None,
    skills_dir: Path | None = None,
    start_worker: bool = True,
    reference_url_opener: StreamOpener | None = None,
    reference_dns_resolver: DnsResolver = _default_dns_resolver,
) -> FastAPI:
    config = settings or load_settings()
    config.ensure_directories()
    from kaytiee.api.store import LocalStore

    store = LocalStore(
        config.storage_root / "kaytiee.sqlite3",
        database_url=(
            config.database_url.get_secret_value() if config.database_url is not None else None
        ),
    )
    credentials = BYOKCredentialManager(
        os_store=credential_store,
        env_fallbacks={"gemini": config.gemini_api_key},
    )
    worker = DurableJobWorker(store=store, config=config, credentials=credentials)
    skills_registry = SkillsRegistry(library_dir=skills_dir)
    skill_compiler = SkillToGeminiCompiler(loader=SkillLoader(skills_registry))
    character_library = CharacterLibrary(config.storage_root)
    storyboard_store = StoryboardStore(config.storage_root)
    product_library = ProductLibrary(config.storage_root)
    voice_library = VoiceProfileLibrary(config.storage_root)
    reference_library = ReferenceLibrary(config.storage_root)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if start_worker:
            worker.start()
        try:
            yield
        finally:
            if start_worker:
                worker.stop()

    app = FastAPI(
        title="KaaS — AI Creative Studio",
        version="1.0.0",
        docs_url="/api/docs",
        redoc_url=None,
        lifespan=lifespan,
    )
    static_dir = Path(__file__).parent / "static"
    app.mount("/static", StaticFiles(directory=static_dir), name="static")
    app.state.settings = config
    app.state.store = store
    app.state.credentials = credentials
    app.state.worker = worker
    app.state.gemini_transport = gemini_transport
    app.state.gemini_get_transport = gemini_get_transport
    app.state.url_extractor = url_extractor

    def effective_config() -> Settings:
        secret = credentials.resolve_secret("gemini")
        prefs = store.get_provider_config("gemini") or {}
        models = prefs.get("selected_models") or {}
        openai_secret = credentials.resolve_secret("openai")
        openai_prefs = store.get_provider_config("openai") or {}
        openai_models = openai_prefs.get("selected_models") or {}
        updates: dict[str, object] = {}
        if secret is not None:
            updates["gemini_api_key"] = secret
            if prefs.get("enabled", True):
                updates["ai_provider"] = AIProviderName.GEMINI
        else:
            updates["gemini_api_key"] = None
        if openai_secret is not None:
            updates["openai_api_key"] = openai_secret
            if "ai_provider" not in updates and openai_prefs.get("enabled", True):
                updates["ai_provider"] = AIProviderName.OPENAI
        else:
            updates["openai_api_key"] = None
        if models.get("text"):
            updates["gemini_model"] = models["text"]
        if models.get("image"):
            updates["gemini_image_model"] = models["image"]
        if models.get("video"):
            updates["gemini_video_model"] = models["video"]
        if models.get("tts"):
            updates["gemini_tts_model"] = models["tts"]
        if openai_models.get("text"):
            updates["openai_model"] = openai_models["text"]
        if openai_models.get("tts"):
            updates["openai_tts_model"] = openai_models["tts"]
        return config.model_copy(update=updates)

    allowed_host_set = {h.strip().lower() for h in config.allowed_hosts.split(",") if h.strip()}

    @app.middleware("http")
    async def local_only(request: Request, call_next):
        host = request.headers.get("host", "").split(":", 1)[0].strip("[]").lower()
        if "*" not in allowed_host_set and host not in allowed_host_set:
            return JSONResponse(
                status_code=403,
                content={"detail": "Host not allowed by KAYTIEE_ALLOWED_HOSTS"},
            )
        origin = request.headers.get("origin")
        if origin and "*" not in allowed_host_set:
            origin_host = (
                origin.split("://", 1)[-1].split("/", 1)[0].split(":", 1)[0].strip("[]").lower()
            )
            if origin_host not in allowed_host_set:
                return JSONResponse(
                    status_code=403,
                    content={"detail": "Cross-origin requests are not allowed"},
                )
        response = await call_next(request)
        if request.url.path.startswith(("/api/", "/static/")) or request.url.path == "/":
            response.headers["Cache-Control"] = "no-store"
        return response

    def package_path(package_id: str) -> Path:
        if (
            not package_id
            or len(package_id) > 64
            or not all(ch.isalnum() or ch in {"_", "-"} for ch in package_id)
        ):
            raise HTTPException(status_code=404, detail="Content package not found")
        return resolve_within(config.projects_dir.resolve(), f"{package_id}.json")

    def read_package(package_id: str):
        path = package_path(package_id)
        if not path.is_file():
            raise HTTPException(status_code=404, detail="Content package not found")
        try:
            return load_content_package(path, config.home.resolve())
        except KaytieeError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.get("/")
    def dashboard():
        return FileResponse(static_dir / "index.html")

    @app.get("/favicon.ico", include_in_schema=False)
    def favicon_ico():
        ico_path = static_dir / "favicon.ico"
        if ico_path.is_file():
            return FileResponse(ico_path, media_type="image/x-icon")
        return FileResponse(static_dir / "favicon.svg", media_type="image/svg+xml")

    @app.get("/api/health")
    def health():
        eff = effective_config()
        return {
            "status": "ok",
            "brand": "KaaS — AI Creative Studio",
            "provider": eff.ai_provider.value,
            "model": eff.gemini_model
            if eff.ai_provider is AIProviderName.GEMINI
            else "mock-affiliate-v1",
            "gemini_configured": _has_api_key(eff),
            "credential_backend": credentials.backend_name,
            "database_dialect": store.dialect,
            "database_target": eff.masked_database_url,
            "storage": str(config.storage_root),
            "mode": "local",
        }

    @app.get("/api/database/status")
    def database_status():
        from kaytiee.db import check_database_connection

        res = check_database_connection(config)
        return asdict(res)

    @app.get("/api/ai/status")
    def ai_status():
        """Return safe, read-only AI provider configuration status (never calls Gemini API)."""
        eff = effective_config()
        key_configured = _has_api_key(eff)
        env_file_present = (config.home.resolve() / ".env").is_file() or Path(".env").is_file()
        return {
            "configured_provider": eff.ai_provider.value,
            "env": eff.env,
            "env_file_present": env_file_present,
            "credential_backend": credentials.backend_name,
            "gemini": {
                "api_key_configured": key_configured,
                "model": eff.gemini_model,
                "image_model": eff.gemini_image_model,
                "video_model": eff.gemini_video_model,
                "tts_model": eff.gemini_tts_model,
                "base_url": eff.gemini_api_base_url,
                "api_revision": eff.gemini_api_revision,
                "timeout_seconds": eff.ai_timeout_seconds,
                "max_retries": eff.ai_max_retries,
                "max_requests_per_run": eff.ai_max_requests_per_run,
                "https_only": eff.gemini_api_base_url.lower().startswith("https://"),
            },
            "mock": {
                "model": "mock-affiliate-v1",
                "purpose": "Offline demo & technical verification only (not real AI output).",
            },
            "research_capabilities": {
                "gemini_generation": True,
                "product_page_extraction": True,
                "external_web_research": False,
                "verified_facts_source": "operator_supplied_and_product_url_extraction",
                "limitation_notice": (
                    "Hệ thống hỗ trợ trích xuất HTML tĩnh / JSON-LD / meta từ product_url (có "
                    "nguồn & bằng chứng). Nếu trang chặn bot hoặc render bằng JavaScript, trạng "
                    "thái không truy xuất được sẽ được ghi rõ. AI không tự tra cứu web bên ngoài "
                    "và không được phép tự biến suy luận thành Verified."
                ),
            },
            "test_method": {
                "endpoint": "GET /models/{model}",
                "consumes_generation_quota": False,
                "note": (
                    "Kiểm tra API key và khả dụng của model qua endpoint metadata chính thức "
                    "(không gửi prompt sinh nội dung và không tạo ContentPackage giả)."
                ),
            },
        }

    @app.post("/api/ai/test-connection")
    def ai_test_connection():
        """Explicit user-triggered Gemini API key + per-capability model check (zero quota)."""
        eff = effective_config()
        try:
            text_res = check_gemini_connection(
                api_key=eff.gemini_api_key,
                model=eff.gemini_model,
                base_url=eff.gemini_api_base_url,
                timeout_seconds=min(eff.ai_timeout_seconds, 15.0),
                get_transport=app.state.gemini_get_transport,
            )
            payload = asdict(text_res)
            cap_models = {
                "text": eff.gemini_model,
                "image": eff.gemini_image_model,
                "video": eff.gemini_video_model,
                "tts": eff.gemini_tts_model,
            }
            checked_cache: dict[str, dict[str, object]] = {
                eff.gemini_model: {
                    "model": eff.gemini_model,
                    "ok": bool(text_res.ok),
                    "status": text_res.status,
                    "message": text_res.message,
                    "http_status": text_res.http_status,
                }
            }
            cap_results: dict[str, dict[str, object]] = {"text": checked_cache[eff.gemini_model]}
            if text_res.status not in {"missing_key", "auth_error", "network_error", "invalid_url"}:
                for cap_name in ("image", "video", "tts"):
                    mid = cap_models[cap_name]
                    if mid not in checked_cache:
                        c_res = check_gemini_connection(
                            api_key=eff.gemini_api_key,
                            model=mid,
                            base_url=eff.gemini_api_base_url,
                            timeout_seconds=min(eff.ai_timeout_seconds, 15.0),
                            get_transport=app.state.gemini_get_transport,
                        )
                        checked_cache[mid] = {
                            "model": mid,
                            "ok": bool(c_res.ok),
                            "status": c_res.status,
                            "message": c_res.message,
                            "http_status": c_res.http_status,
                        }
                    cap_results[cap_name] = checked_cache[mid]
            else:
                for cap_name in ("image", "video", "tts"):
                    cap_results[cap_name] = {
                        "model": cap_models[cap_name],
                        "ok": False,
                        "status": text_res.status,
                        "message": text_res.message,
                        "http_status": text_res.http_status,
                    }

            payload["capabilities"] = cap_results
            unavailable = [
                f"{cap.upper()} ({info['model']})"
                for cap, info in cap_results.items()
                if not info["ok"]
            ]
            if text_res.ok and unavailable:
                payload["message"] = (
                    f"{text_res.message} Lưu ý: các model chưa khả dụng trên API key này: "
                    f"{', '.join(unavailable)}."
                )

            store.upsert_provider_config(
                "gemini",
                last_test_ok=bool(payload.get("ok")),
                last_test_status=str(payload.get("status") or ""),
                last_test_message=str(payload.get("message") or ""),
                last_test_at=store.now(),
            )
            return payload
        except Exception as exc:
            log.exception("Unexpected error during Gemini connection test")
            return {
                "ok": False,
                "status": "internal_error",
                "message": f"Lỗi nội bộ khi kiểm tra kết nối: {type(exc).__name__}",
                "provider": "gemini",
                "model": eff.gemini_model,
                "base_url": eff.gemini_api_base_url,
                "method": "GET /models/{model}",
                "consumes_generation_quota": False,
                "http_status": None,
                "latency_ms": None,
                "model_display_name": None,
                "input_token_limit": None,
                "output_token_limit": None,
            }

    @app.get("/api/projects")
    def list_projects():
        items = []
        for path in sorted(
            config.projects_dir.glob("*.json"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )[:100]:
            try:
                pkg = load_content_package(path, config.home.resolve())
                provider_name = pkg.resolved_provider
                model_name = pkg.resolved_model
                total_tokens = sum(
                    u.total_tokens
                    if u.total_tokens is not None
                    else (u.input_tokens or 0) + (u.output_tokens or 0) + (u.thought_tokens or 0)
                    for u in pkg.usage
                )
                items.append(
                    {
                        "id": pkg.id,
                        "product_name": pkg.research.product_name,
                        "status": pkg.project.status.value,
                        "created_at": pkg.created_at.isoformat(),
                        "provider": provider_name,
                        "model": model_name,
                        "is_mock": provider_name == "mock",
                        "language": pkg.language.value,
                        "market": pkg.market.value,
                        "verified_facts": len(pkg.research.verified_facts),
                        "unverified_claims": len(pkg.research.unverified_claims),
                        "captions": len(pkg.captions),
                        "total_tokens": total_tokens,
                        "source_extraction_status": (
                            pkg.source_extraction.status
                            if pkg.source_extraction is not None
                            else "not_provided"
                        ),
                    }
                )
            except Exception:
                log.exception("Skipping invalid content package %s", path.name)
        return {"items": items, "count": len(items)}

    @app.post("/api/projects", status_code=201)
    def generate_project(body: GenerateRequest):
        try:
            merged_notes = (body.notes or "").strip()
            extra_hints: list[str] = []
            if body.target_duration_seconds is not None:
                dplan = plan_duration(body.target_duration_seconds, language=body.language.value)
                extra_hints.append(
                    f"[Target Duration: {dplan.target_duration_seconds}s | "
                    f"Narration budget: {dplan.min_words}-{dplan.max_words} words]"
                )
            if body.style_profile_id:
                prof = reference_library.get_profile(body.style_profile_id)
                if prof is not None:
                    extra_hints.append(
                        f"[Style Profile '{prof.name}']: {prof.compile_prompt_block()}"
                    )
            final_notes = "\n".join(p for p in [merged_notes, *extra_hints] if p) or None
            product_input = ProductInput(
                product_name=body.product_name,
                product_url=body.product_url,
                niche=body.niche,
                market=body.market,
                language=body.language,
                provided_facts=body.provided_facts,
                platforms=body.platforms,
                notes=final_notes,
            )
            # Never silently fall back from Gemini to Mock on failure.
            eff = effective_config()
            provider = create_ai_provider(
                eff,
                override_provider=body.provider,
                gemini_transport=app.state.gemini_transport,
                gemini_get_transport=app.state.gemini_get_transport,
            )
            package = generate_content_package(
                product_input,
                provider,
                url_extractor=app.state.url_extractor,
            )
            path = save_content_package(
                package, config.projects_dir / f"{package.id}.json", config.home.resolve()
            )
            in_tok = sum(u.input_tokens or 0 for u in package.usage)
            out_tok = sum(u.output_tokens or 0 for u in package.usage)
            tot_tok = sum(
                u.total_tokens
                if u.total_tokens is not None
                else (u.input_tokens or 0) + (u.output_tokens or 0) + (u.thought_tokens or 0)
                for u in package.usage
            )
            store.record_usage(
                provider=provider.provider_name,
                model=provider.model_name,
                capability="text",
                project_id=package.id,
                request_count=max(1, len(package.usage)),
                input_tokens=in_tok,
                output_tokens=out_tok,
                total_tokens=tot_tok,
            )
        except AIAuthError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        except AIRateLimitError as exc:
            raise HTTPException(status_code=429, detail=str(exc)) from exc
        except AITimeoutError as exc:
            raise HTTPException(status_code=504, detail=str(exc)) from exc
        except AINetworkError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        except AITokenLimitError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except (ValidationError, KaytieeError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        total_tokens = sum(
            u.total_tokens
            if u.total_tokens is not None
            else (u.input_tokens or 0) + (u.output_tokens or 0) + (u.thought_tokens or 0)
            for u in package.usage
        )
        return {
            "id": package.id,
            "status": package.project.status.value,
            "product_name": package.research.product_name,
            "provider": provider.provider_name,
            "model": provider.model_name,
            "is_mock": provider.provider_name == "mock",
            "total_tokens": total_tokens,
            "source_extraction_status": (
                package.source_extraction.status
                if package.source_extraction is not None
                else "not_provided"
            ),
            "path": path.name,
            "package": package.model_dump(mode="json"),
        }

    @app.get("/api/projects/{package_id}")
    def get_project(package_id: str):
        return read_package(package_id).model_dump(mode="json")

    @app.delete("/api/projects/bulk")
    def bulk_delete_projects(scope: str = "all"):
        """Bulk delete affiliate projects and/or storyboards plus their review history."""
        if scope not in {"all", "affiliate", "storyboards"}:
            raise HTTPException(
                status_code=422, detail="scope phải là 'all', 'affiliate', hoặc 'storyboards'."
            )
        deleted_affiliate = 0
        deleted_storyboards = 0
        if scope in {"all", "affiliate"}:
            for path in list(config.projects_dir.glob("*.json")):
                pkg_id = path.stem
                try:
                    path.unlink()
                    store.delete_reviews(entity_type="project", entity_id=pkg_id)
                    deleted_affiliate += 1
                except OSError:
                    continue
        if scope in {"all", "storyboards"}:
            for sb in storyboard_store.list_all():
                if storyboard_store.delete(sb.id):
                    store.delete_reviews(entity_type="storyboard", entity_id=sb.id)
                    deleted_storyboards += 1
        return {
            "deleted": True,
            "scope": scope,
            "deleted_affiliate": deleted_affiliate,
            "deleted_storyboards": deleted_storyboards,
            "total_deleted": deleted_affiliate + deleted_storyboards,
        }

    @app.delete("/api/projects/{package_id}")
    def delete_project(package_id: str):
        path = package_path(package_id)
        if not path.is_file():
            raise HTTPException(status_code=404, detail="Content package not found")
        path.unlink()
        store.delete_reviews(entity_type="project", entity_id=package_id)
        return {"deleted": True, "id": package_id}

    @app.post("/api/projects/{package_id}/render-video", status_code=202)
    def render_affiliate_package_to_video(package_id: str, body: AffiliateRenderVideoRequest):
        """Convert an Affiliate ContentPackage into a Product Ad Storyboard and queue MP4 render."""
        from kaytiee.modules.animation.schemas import (
            CameraMove,
            PoseName,
            Storyboard,
        )

        package = read_package(package_id)
        if body.approve_now and package.project.status is not ReviewStatus.APPROVED:
            package = review_content_package(
                package,
                target_status=ReviewStatus.APPROVED,
                reviewer_name="Studio Operator",
                note="Approved for Affiliate Video production",
            )
            save_content_package(package, package_path(package_id), config.home.resolve())
            store.record_review(
                entity_type="project",
                entity_id=package_id,
                action="approve",
                status=package.project.status.value,
                reviewer="Studio Operator",
                note="Approved for Affiliate Video production",
            )
        if package.project.status is not ReviewStatus.APPROVED:
            raise HTTPException(
                status_code=422,
                detail="Gói Affiliate cần được phê duyệt trước khi tạo video.",
            )

        character = character_library.get(body.character_id)
        if character is None:
            chars = character_library.list_characters()
            if not chars:
                raise HTTPException(status_code=404, detail="Character not found")
            character = chars[0]

        if body.environment_background:
            bg_candidate = resolve_within(
                config.backgrounds_dir.resolve(), body.environment_background
            )
            if not bg_candidate.is_file():
                raise HTTPException(status_code=404, detail="Background image not found.")

        script = package.script
        raw_segments: list[tuple[str, str, PoseName, ExpressionName, CameraMove]] = []
        hook_text = (script.intro or "").strip()
        if hook_text:
            raw_segments.append(
                ("hook", hook_text, PoseName.WAVE, ExpressionName.HAPPY, CameraMove.ZOOM_IN)
            )
        body_points = [p.strip() for p in (script.body_points or []) if p and p.strip()]
        if not body_points and script.full_text:
            body_points = [p.strip() for p in script.full_text.split("\n") if p.strip()]
        for i, ch in enumerate(body_points[:6], start=1):
            raw_segments.append(
                (
                    f"benefit_{i}",
                    ch,
                    PoseName.EXPLAIN_OPEN if i % 2 == 1 else PoseName.HOLD_OBJECT,
                    ExpressionName.HAPPY,
                    CameraMove.PAN_RIGHT if i % 2 == 1 else CameraMove.ZOOM_OUT,
                )
            )
        cta_text = (script.cta or "").strip()
        if cta_text:
            raw_segments.append(
                ("cta", cta_text, PoseName.POINT_UP, ExpressionName.HAPPY, CameraMove.ZOOM_IN)
            )
        if not raw_segments:
            raw_segments.append(
                (
                    "showcase",
                    f"Giới thiệu {package.research.product_name}",
                    PoseName.EXPLAIN_OPEN,
                    ExpressionName.HAPPY,
                    CameraMove.ZOOM_IN,
                )
            )

        target_dur = max(15.0, float(script.estimated_duration_seconds or 30.0))
        per_scene = max(3.0, min(10.0, round(target_dur / len(raw_segments), 1)))
        prod_name = package.research.product_name
        scenes = [
            StoryboardScene(
                scene_index=idx,
                duration_seconds=per_scene,
                story_beat=beat,
                scene_goal=f"Product showcase segment ({beat})",
                narration=text[:600],
                on_screen_text=text[:120],
                character_action=f"{character.name} giới thiệu {prod_name}",
                visual_prompt=(
                    f"Clean commercial 2D product showcase of '{prod_name}' with {character.name}: "
                    f"{text[:220]}"
                ),
                environment_prompt="Bright modern commercial studio table with soft key lighting",
                pose=pose,
                expression=expr,
                camera=cam,
            )
            for idx, (beat, text, pose, expr, cam) in enumerate(raw_segments, start=1)
        ]

        sb = Storyboard(
            topic=prod_name[:300],
            title=f"Affiliate Video: {prod_name}"[:200],
            hook_summary=(hook_text or prod_name)[:400],
            video_style=VideoStyle.PRODUCT_AD,
            content_mode=ContentMode.PRODUCT_AD,
            visual_style=character.visual_style,
            target_duration_seconds=target_dur,
            aspect_ratio=body.aspect_ratio,
            language=package.language,
            character_id=character.id,
            character_name=character.name,
            voice_profile_id=body.voice_profile_id,
            affiliate_disclosure=script.affiliate_disclosure,
            scenes=scenes,
            provider=package.provider,
            model=package.model,
        )
        sb.apply_human_review(
            target=ReviewStatus.APPROVED,
            reviewer_name="Studio Operator",
            note=f"Generated from approved Affiliate package {package_id}",
        )
        storyboard_store.save(sb)

        job_id = uuid4().hex
        vp_obj = voice_library.get(body.voice_profile_id) if body.voice_profile_id else None
        credit_est = store.estimate_render_credits(
            render_mode=body.render_mode.value,
            scenes_count=len(sb.scenes),
            duration_seconds=sb.total_duration_seconds,
            use_live_gemini=body.use_live_gemini,
            uses_ai_tts=bool(vp_obj and vp_obj.provider == "gemini_tts" and body.use_live_gemini),
        )
        charged_credits = int(credit_est["charged_in_current_mode"])
        if charged_credits > 0:
            ok_reserve, cur_bal = store.reserve_credits_for_job(
                job_id=job_id,
                amount=charged_credits,
                note=f"Affiliate Video '{prod_name[:80]}' ({body.render_mode.value})",
            )
            if not ok_reserve:
                raise HTTPException(
                    status_code=402,
                    detail=(
                        f"Không đủ credit để render: cần {charged_credits} credit, "
                        f"hiện có {cur_bal} credit."
                    ),
                )

        output = config.exports_dir / f"aff_{package_id[:8]}_{uuid4().hex[:6]}.mp4"
        store.create_job(
            job_id,
            sb.id,
            output,
            job_type="storyboard_render",
            render_mode=body.render_mode.value,
            title=sb.title,
            payload={
                "storyboard_id": sb.id,
                "voice_profile_id": body.voice_profile_id,
                "render_mode": body.render_mode.value,
                "environment_background": body.environment_background,
                "use_live_gemini": body.use_live_gemini,
                "allow_fallback": body.allow_fallback,
                "credits_reserved": charged_credits,
                "encoder": VideoEncoderPreference.AUTO.value,
                "fps": body.fps,
            },
        )
        worker.notify()
        wallet = store.get_credit_wallet(limit=1)
        return {
            "id": job_id,
            "storyboard_id": sb.id,
            "package_id": package_id,
            "status": "queued",
            "render_mode": body.render_mode.value,
            "credits_charged": charged_credits,
            "credit_balance": wallet["balance"],
        }

    @app.post("/api/projects/{package_id}/review")
    def review_project(package_id: str, body: ReviewRequest):
        package = read_package(package_id)
        target = (
            ReviewStatus.APPROVED if body.action == "approve" else ReviewStatus.CHANGES_REQUESTED
        )
        try:
            updated = review_content_package(
                package,
                target_status=target,
                reviewer_name=body.reviewer,
                note=body.note,
            )
            path = save_content_package(updated, package_path(package_id), config.home.resolve())
            store.record_review(
                entity_type="project",
                entity_id=updated.id,
                action=body.action,
                status=updated.project.status.value,
                reviewer=body.reviewer,
                note=body.note,
            )
        except KaytieeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"id": updated.id, "status": updated.project.status.value, "path": path.name}

    @app.post("/api/projects/{package_id}/renders", status_code=202)
    def create_render(package_id: str, body: RenderRequest):
        package = read_package(package_id)
        try:
            assets = [
                MediaAsset(path=resolve_within(config.home.resolve(), item)) for item in body.assets
            ]
            audio = resolve_within(config.home.resolve(), body.audio) if body.audio else None
            subtitle = (
                resolve_within(config.home.resolve(), body.subtitle) if body.subtitle else None
            )
            output = config.exports_dir / f"{package_id}_{uuid4().hex[:8]}.mp4"
            # Validate approval and inputs upfront before enqueueing.
            build_render_job_from_package(
                package,
                assets=assets,
                output_path=output,
                audio_path=audio,
                subtitle_path=subtitle,
                output_config=OutputConfig(
                    width=body.width,
                    height=body.height,
                    fps=body.fps,
                    encoder=body.encoder,
                ),
                require_approved=True,
            )
        except (KaytieeError, ValidationError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        job_id = uuid4().hex
        store.create_job(
            job_id,
            package_id,
            output,
            job_type="package_render",
            render_mode="keyframe_motion",
            title=package.research.product_name,
            payload={
                "assets": body.assets,
                "audio": body.audio,
                "subtitle": body.subtitle,
                "encoder": body.encoder.value,
                "width": body.width,
                "height": body.height,
                "fps": body.fps,
            },
        )
        worker.notify()
        return {"id": job_id, "status": "queued", "stage": "queued", "output_path": str(output)}

    @app.get("/api/renders")
    def list_renders():
        items = store.list_jobs()
        for item in items:
            out_p = Path(item["output_path"])
            item["download_url"] = (
                f"/api/renders/{item['id']}/download"
                if item["status"] == "completed" and out_p.is_file()
                else None
            )
            thumb = (item.get("result") or {}).get("thumbnail_path")
            item["thumbnail_url"] = (
                f"/api/renders/{item['id']}/thumbnail" if thumb and Path(thumb).is_file() else None
            )
        return {"items": items, "count": len(items)}

    @app.get("/api/renders/{job_id}")
    def get_render(job_id: str):
        job = store.get_job(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Render job not found")
        out_p = Path(job["output_path"])
        job["download_url"] = (
            f"/api/renders/{job['id']}/download"
            if job["status"] == "completed" and out_p.is_file()
            else None
        )
        thumb = (job.get("result") or {}).get("thumbnail_path")
        job["thumbnail_url"] = (
            f"/api/renders/{job['id']}/thumbnail" if thumb and Path(thumb).is_file() else None
        )
        return job

    @app.post("/api/renders/{job_id}/cancel")
    def cancel_render(job_id: str):
        updated = store.request_cancel(job_id)
        if updated is None:
            raise HTTPException(status_code=404, detail="Render job not found")
        if updated.get("status") == "cancelled":
            store.refund_job_credits(
                job_id=job_id, reason="Hoàn credit tự động do người dùng hủy job"
            )
        return updated

    @app.post("/api/renders/{job_id}/retry")
    def retry_render(job_id: str):
        existing = store.get_job(job_id)
        if existing is None:
            raise HTTPException(status_code=404, detail="Render job not found")
        retried = store.retry_job(job_id)
        if retried is None:
            raise HTTPException(
                status_code=409,
                detail="Legacy job cannot be retried automatically (missing payload).",
            )
        worker.notify()
        return retried

    @app.delete("/api/renders/bulk")
    def bulk_delete_renders(scope: str = "finished", delete_files: bool = False):
        """Bulk delete non-running render jobs (finished, failed, or all non-running)."""
        if scope not in {"finished", "failed", "all"}:
            raise HTTPException(
                status_code=422, detail="scope phải là 'finished', 'failed', hoặc 'all'."
            )
        deleted_count, deleted_jobs = store.bulk_delete_jobs(scope=scope)
        files_deleted = 0
        if delete_files:
            exports_root = config.exports_dir.resolve()
            for job in deleted_jobs:
                for cand in (
                    job.get("output_path"),
                    (job.get("result") or {}).get("thumbnail_path"),
                ):
                    if not cand:
                        continue
                    try:
                        safe_p = resolve_within(exports_root, str(cand))
                        if safe_p.is_file():
                            safe_p.unlink()
                            files_deleted += 1
                    except (KaytieeError, PermissionError, OSError):
                        pass
        return {
            "deleted": True,
            "scope": scope,
            "deleted_count": deleted_count,
            "files_deleted": files_deleted,
        }

    @app.delete("/api/renders/{job_id}")
    def delete_render_record(job_id: str):
        """Delete a render queue/history record safely (preserves exported MP4 & project data)."""
        outcome, job = store.delete_job(job_id)
        if outcome == "not_found":
            raise HTTPException(status_code=404, detail="Render job not found")
        if outcome == "running_blocked":
            raise HTTPException(
                status_code=409,
                detail=(
                    "Không thể xóa job đang chạy (running) để tránh lỗi ghi file. "
                    "Hãy bấm Hủy (Cancel) trước khi xóa."
                ),
            )
        log.info(
            "render job record deleted",
            extra={"job_id": job_id, "previous_status": job["status"] if job else "unknown"},
        )
        return {
            "deleted": True,
            "id": job_id,
            "exported_file_preserved": True,
        }

    @app.delete("/api/renders/{job_id}/file")
    def delete_render_exported_file(job_id: str):
        """Explicit separate action to delete the exported MP4 & thumbnail on disk."""
        job = store.get_job(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Render job not found")
        if job["status"] == "running":
            raise HTTPException(
                status_code=409,
                detail="Không thể xóa file video khi job đang chạy.",
            )
        try:
            safe_mp4 = resolve_within(config.exports_dir.resolve(), job["output_path"])
        except KaytieeError as exc:
            raise HTTPException(status_code=403, detail="Invalid export path") from exc
        removed_mp4 = False
        if safe_mp4.is_file():
            try:
                safe_mp4.unlink()
                removed_mp4 = True
            except PermissionError as exc:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        "File MP4 đang được trình duyệt hoặc ứng dụng khác mở. "
                        "Hãy đóng trình phát video và thử lại."
                    ),
                ) from exc
        thumb = (job.get("result") or {}).get("thumbnail_path")
        if thumb:
            try:
                safe_thumb = resolve_within(config.exports_dir.resolve(), thumb)
                if safe_thumb.is_file():
                    safe_thumb.unlink()
            except (KaytieeError, PermissionError):
                pass
        return {"deleted_file": removed_mp4, "id": job_id}

    @app.get("/api/renders/{job_id}/download")
    def download_render(job_id: str, download: bool = False):
        job = store.get_job(job_id)
        if job is None or job["status"] != "completed":
            raise HTTPException(status_code=404, detail="Completed render output not found")
        try:
            safe_path = resolve_within(config.exports_dir.resolve(), job["output_path"])
        except KaytieeError as exc:
            raise HTTPException(status_code=403, detail="Invalid export path") from exc
        if not safe_path.is_file():
            raise HTTPException(status_code=404, detail="Rendered video file is missing on disk")
        if download:
            return FileResponse(safe_path, media_type="video/mp4", filename=safe_path.name)
        return FileResponse(safe_path, media_type="video/mp4")

    @app.get("/api/renders/{job_id}/thumbnail")
    def download_render_thumbnail(job_id: str):
        job = store.get_job(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Render job not found")
        thumb = (job.get("result") or {}).get("thumbnail_path")
        if not thumb:
            raise HTTPException(status_code=404, detail="Thumbnail not available")
        try:
            safe_path = resolve_within(config.exports_dir.resolve(), thumb)
        except KaytieeError as exc:
            raise HTTPException(status_code=403, detail="Invalid thumbnail path") from exc
        if not safe_path.is_file():
            raise HTTPException(status_code=404, detail="Thumbnail file is missing on disk")
        return FileResponse(safe_path, media_type="image/jpeg")

    # ==================== P0 / P1: SKILLS, CHARACTERS, STORYBOARDS & ANIMATION ====================

    @app.get("/api/skills")
    def list_skills():
        manifests = skills_registry.list_manifests()
        return {
            "items": [m.model_dump(mode="json") for m in manifests],
            "count": len(manifests),
            "styles": [s.value for s in VideoStyle],
            "stages": [s.value for s in SkillStage],
            "runtime_mcp_enabled": False,
        }

    @app.get("/api/skills/{skill_id}")
    def get_skill_detail(skill_id: str):
        loaded = skills_registry.get(skill_id)
        if loaded is None:
            raise HTTPException(status_code=404, detail="Skill not found")
        return {
            **loaded.manifest.model_dump(mode="json"),
            "instructions": loaded.instructions,
        }

    @app.post("/api/skills", status_code=201)
    def create_skill(body: SkillUpsertRequest):
        if not body.id:
            raise HTTPException(
                status_code=422, detail="Skill ID is required (lowercase a-z0-9_-)."
            )
        if skills_registry.get(body.id) is not None:
            raise HTTPException(status_code=409, detail=f"Skill '{body.id}' already exists.")
        try:
            manifest = SkillManifest(
                id=body.id,
                name=body.name,
                version=body.version,
                description=body.description,
                supported_styles=body.supported_styles,
                pipeline_stage=body.pipeline_stage,
                max_context_chars=body.max_context_chars,
                source_reference="user-custom",
                enabled=body.enabled,
            )
            loaded = skills_registry.save_skill(manifest, body.instructions)
        except (ValidationError, KaytieeError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {
            **loaded.manifest.model_dump(mode="json"),
            "instructions": loaded.instructions,
        }

    @app.put("/api/skills/{skill_id}")
    def update_skill(skill_id: str, body: SkillUpsertRequest):
        existing = skills_registry.get(skill_id)
        if existing is None:
            raise HTTPException(status_code=404, detail="Skill not found")
        try:
            manifest = existing.manifest.model_copy(
                update={
                    "name": body.name,
                    "version": body.version,
                    "description": body.description,
                    "supported_styles": body.supported_styles,
                    "pipeline_stage": body.pipeline_stage,
                    "max_context_chars": body.max_context_chars,
                    "enabled": body.enabled,
                }
            )
            loaded = skills_registry.save_skill(manifest, body.instructions)
        except (ValidationError, KaytieeError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {
            **loaded.manifest.model_dump(mode="json"),
            "instructions": loaded.instructions,
        }

    @app.delete("/api/skills/{skill_id}")
    def delete_skill(skill_id: str):
        try:
            removed = skills_registry.delete_skill(skill_id)
        except KaytieeError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if not removed:
            raise HTTPException(status_code=404, detail="Skill not found")
        return {"deleted": True, "id": skill_id}

    def _serialize_character(char: CharacterSpec) -> dict[str, object]:
        """Serialize a character for API clients without exposing internal filesystem paths."""
        data = char.model_dump(mode="json")
        sheet_url = f"/api/characters/{char.id}/sheet.svg"
        safe_assets: list[dict[str, object]] = []
        primary_url: str | None = None
        for asset in char.reference_assets:
            asset_url = f"/api/characters/{char.id}/reference-images/{asset.id}"
            if asset.is_primary and primary_url is None:
                primary_url = asset_url
            safe_assets.append(
                {
                    "id": asset.id,
                    "original_filename": asset.original_filename,
                    "mime_type": asset.mime_type,
                    "width": asset.width,
                    "height": asset.height,
                    "size_bytes": asset.size_bytes,
                    "is_primary": asset.is_primary,
                    "created_at": asset.created_at.isoformat(),
                    "uploaded_at": asset.created_at.isoformat(),
                    "url": asset_url,
                }
            )
        if primary_url is None and safe_assets:
            primary_url = str(safe_assets[0]["url"])
        data["reference_assets"] = safe_assets
        data["reference_images"] = [str(a["url"]) for a in safe_assets]
        data["reference_count"] = len(safe_assets)
        data["has_uploaded_references"] = bool(safe_assets)
        data["primary_image_url"] = primary_url
        data["sheet_svg_url"] = sheet_url
        data["preview_url"] = primary_url or sheet_url
        return data

    @app.get("/api/characters")
    def list_characters():
        items = character_library.list_characters()
        return {
            "items": [_serialize_character(c) for c in items],
            "count": len(items),
        }

    @app.post("/api/characters/import", status_code=201)
    async def import_character_upload(request: Request):
        """Upload-first character creation from 1..6 validated PNG/JPG/WEBP reference images."""
        form = await parse_multipart_request(request)
        if not form.files:
            raise HTTPException(
                status_code=422,
                detail="Vui lòng chọn ít nhất 1 ảnh tham chiếu nhân vật (PNG, JPG hoặc WEBP).",
            )
        name = form.get_str("name")
        role = form.get_str("role", "Original Uploaded Character")
        description = form.get_str("description", "")
        personality = form.get_str("personality", "expressive, consistent")
        custom_style_description = form.get_optional_str("custom_style_description")
        raw_species = form.get_str("species_type", CharacterSpecies.HUMAN_CARTOON.value)
        raw_visual = form.get_str("visual_style", VisualStylePreset.CARTOON_2D.value)
        raw_primary_idx = form.get_str("primary_index", "0")
        try:
            species_type = CharacterSpecies(raw_species)
        except ValueError as exc:
            raise HTTPException(
                status_code=422, detail=f"Loại nhân vật không hợp lệ: {raw_species}"
            ) from exc
        try:
            visual_style = VisualStylePreset(raw_visual)
        except ValueError as exc:
            raise HTTPException(
                status_code=422, detail=f"Phong cách hình ảnh không hợp lệ: {raw_visual}"
            ) from exc
        try:
            primary_index = int(raw_primary_idx)
        except ValueError:
            primary_index = 0

        try:
            saved, _ = character_library.import_character(
                name=name,
                files=[(f.filename, f.data) for f in form.files],
                role=role,
                description=description,
                personality=personality,
                species_type=species_type,
                visual_style=visual_style,
                custom_style_description=custom_style_description,
                primary_index=primary_index,
            )
        except (ValidationError, KaytieeError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return _serialize_character(saved)

    @app.get("/api/characters/{character_id}")
    def get_character(character_id: str):
        try:
            char = character_library.get(character_id)
        except KaytieeError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if char is None:
            raise HTTPException(status_code=404, detail="Character not found")
        return _serialize_character(char)

    @app.get("/api/characters/{character_id}/reference-images")
    def list_character_reference_images(character_id: str):
        try:
            char = character_library.get(character_id)
        except KaytieeError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if char is None:
            raise HTTPException(status_code=404, detail="Character not found")
        serialized = _serialize_character(char)
        return {
            "character_id": char.id,
            "primary_reference_id": char.primary_reference_id,
            "items": serialized["reference_assets"],
            "count": serialized["reference_count"],
        }

    @app.post("/api/characters/{character_id}/reference-images", status_code=201)
    async def upload_character_reference_images(character_id: str, request: Request):
        form = await parse_multipart_request(request)
        if not form.files:
            raise HTTPException(
                status_code=422, detail="Vui lòng chọn ít nhất 1 ảnh tham chiếu hợp lệ."
            )
        replace_primary = form.get_str("replace_primary", "").lower() in {"1", "true", "yes"}
        make_first_primary = form.get_str("make_first_primary", "").lower() in {"1", "true", "yes"}
        try:
            if replace_primary:
                first = form.files[0]
                updated, _ = character_library.replace_primary_reference(
                    character_id, first.filename, first.data
                )
                if len(form.files) > 1:
                    updated, _ = character_library.add_reference_images(
                        character_id, [(f.filename, f.data) for f in form.files[1:]]
                    )
            else:
                updated, _ = character_library.add_reference_images(
                    character_id,
                    [(f.filename, f.data) for f in form.files],
                    make_first_primary=make_first_primary,
                )
        except (ValidationError, KaytieeError) as exc:
            status_code = 404 if "not found" in str(exc).lower() else 422
            raise HTTPException(status_code=status_code, detail=str(exc)) from exc
        return _serialize_character(updated)

    @app.get("/api/characters/{character_id}/reference-images/{image_id}")
    def get_character_reference_image(character_id: str, image_id: str):
        try:
            found = character_library.get_reference_asset(character_id, image_id)
        except KaytieeError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if found is None:
            raise HTTPException(status_code=404, detail="Reference image not found")
        asset, abs_path = found
        return FileResponse(abs_path, media_type=asset.mime_type)

    @app.put("/api/characters/{character_id}/reference-images/{image_id}/primary")
    def set_character_primary_reference(character_id: str, image_id: str):
        try:
            updated, _ = character_library.set_primary_reference(character_id, image_id)
        except KaytieeError as exc:
            status_code = 404 if "not found" in str(exc).lower() else 422
            raise HTTPException(status_code=status_code, detail=str(exc)) from exc
        return _serialize_character(updated)

    @app.delete("/api/characters/{character_id}/reference-images/{image_id}")
    def delete_character_reference_image(character_id: str, image_id: str):
        try:
            updated, _ = character_library.remove_reference_image(character_id, image_id)
        except KaytieeError as exc:
            status_code = 404 if "not found" in str(exc).lower() else 422
            raise HTTPException(status_code=status_code, detail=str(exc)) from exc
        return _serialize_character(updated)

    @app.get("/api/characters/{character_id}/sheet.svg")
    def get_character_sheet_svg(character_id: str):
        try:
            char = character_library.get(character_id)
        except KaytieeError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if char is None:
            raise HTTPException(status_code=404, detail="Character not found")
        svg_text = build_character_sheet_svg(char)
        return Response(content=svg_text, media_type="image/svg+xml")

    @app.post("/api/characters", status_code=201)
    def create_character(body: CharacterDesignRequest):
        try:
            eff = effective_config()
            provider = create_ai_provider(
                eff,
                override_provider=body.provider,
                gemini_transport=app.state.gemini_transport,
                gemini_get_transport=app.state.gemini_get_transport,
            )
            spec, usage = design_character_with_ai(
                concept=body.concept,
                style=body.style,
                video_style=body.video_style,
                language=body.language,
                provider=provider,
                compiler=skill_compiler,
                character_id=body.character_id,
            )
            saved, _ = character_library.save(spec)
            store.record_usage(
                provider=provider.provider_name,
                model=provider.model_name,
                capability="text",
                project_id=saved.id,
                input_tokens=usage.input_tokens or 0,
                output_tokens=usage.output_tokens or 0,
                total_tokens=usage.total_tokens or 0,
            )
        except AIAuthError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        except AIRateLimitError as exc:
            raise HTTPException(status_code=429, detail=str(exc)) from exc
        except AITimeoutError as exc:
            raise HTTPException(status_code=504, detail=str(exc)) from exc
        except AINetworkError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        except (AITokenLimitError, ValidationError, KaytieeError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {
            **_serialize_character(saved),
            "usage": usage.model_dump(mode="json"),
        }

    @app.get("/api/storyboards")
    def list_storyboards():
        items = storyboard_store.list_all()
        return {
            "items": [
                {
                    "id": sb.id,
                    "title": sb.title,
                    "topic": sb.topic,
                    "video_style": sb.video_style.value,
                    "content_mode": sb.resolved_content_mode.value,
                    "visual_style": sb.visual_style.value if sb.visual_style is not None else None,
                    "style_profile_scope": (
                        sb.style_profile_scope.value
                        if sb.style_profile_scope is not None
                        else StyleProfileScope.VISUAL_ONLY.value
                    ),
                    "language": sb.language.value,
                    "character_id": sb.character_id,
                    "character_name": sb.character_name,
                    "scenes_count": len(sb.scenes),
                    "target_duration_seconds": sb.target_duration_seconds,
                    "total_duration_seconds": sb.total_duration_seconds,
                    "style_profile_id": sb.style_profile_id,
                    "style_profile_name": sb.style_profile_name,
                    "status": sb.status.value,
                    "provider": sb.provider,
                    "model": sb.model,
                    "is_mock": sb.is_mock,
                    "created_at": sb.created_at.isoformat(),
                }
                for sb in items
            ],
            "count": len(items),
        }

    @app.get("/api/storyboards/{storyboard_id}")
    def get_storyboard(storyboard_id: str):
        try:
            sb = storyboard_store.get(storyboard_id)
        except KaytieeError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if sb is None:
            raise HTTPException(status_code=404, detail="Storyboard not found")
        return sb.model_dump(mode="json")

    @app.delete("/api/storyboards/{storyboard_id}")
    def delete_storyboard(storyboard_id: str):
        try:
            removed = storyboard_store.delete(storyboard_id)
        except KaytieeError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if not removed:
            raise HTTPException(status_code=404, detail="Storyboard not found")
        store.delete_reviews(entity_type="storyboard", entity_id=storyboard_id)
        return {"deleted": True, "id": storyboard_id}

    @app.post("/api/storyboards", status_code=201)
    def create_storyboard(body: StoryboardCreateRequest):
        try:
            character = character_library.get(body.character_id)
        except KaytieeError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if character is None:
            raise HTTPException(
                status_code=404, detail=f"Character '{body.character_id}' not found."
            )
        try:
            secondary_char = (
                character_library.get(body.secondary_character_id)
                if body.secondary_character_id
                else None
            )
            style_prof = (
                reference_library.get_profile(body.style_profile_id)
                if body.style_profile_id
                else None
            )
            eff = effective_config()
            provider = create_ai_provider(
                eff,
                override_provider=body.provider,
                gemini_transport=app.state.gemini_transport,
                gemini_get_transport=app.state.gemini_get_transport,
            )
            style_source_title = None
            if style_prof is not None:
                style_source_title = (
                    str(
                        style_prof.extracted_facts.get("title") or style_prof.source_filename or ""
                    ).strip()
                    or None
                )
            sb = generate_storyboard(
                topic=body.topic,
                video_style=body.video_style,
                content_mode=body.content_mode,
                visual_style=body.visual_style,
                character=character,
                language=body.language,
                provider=provider,
                notes=body.notes,
                aspect_ratio=body.aspect_ratio,
                custom_style_prompt=body.custom_style_prompt,
                secondary_character=secondary_char,
                voice_profile_id=body.voice_profile_id,
                product_id=body.product_id,
                target_duration_seconds=body.target_duration_seconds,
                style_profile_id=style_prof.id if style_prof else None,
                style_profile_name=style_prof.name if style_prof else None,
                style_profile_scope=body.style_profile_scope,
                style_profile_instructions=(
                    style_prof.compile_prompt_block(scope=body.style_profile_scope.value)
                    if style_prof
                    else None
                ),
                style_profile_source_title=style_source_title,
                compiler=skill_compiler,
            )
            storyboard_store.save(sb)
            store.record_usage(
                provider=provider.provider_name,
                model=provider.model_name,
                capability="text",
                project_id=sb.id,
                input_tokens=sum(u.input_tokens or 0 for u in sb.usage),
                output_tokens=sum(u.output_tokens or 0 for u in sb.usage),
                total_tokens=sum(u.total_tokens or 0 for u in sb.usage),
            )
        except AIAuthError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        except AIRateLimitError as exc:
            raise HTTPException(status_code=429, detail=str(exc)) from exc
        except AITimeoutError as exc:
            raise HTTPException(status_code=504, detail=str(exc)) from exc
        except AINetworkError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        except (AITokenLimitError, ValidationError, KaytieeError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return sb.model_dump(mode="json")

    @app.post("/api/storyboards/{storyboard_id}/review")
    def review_storyboard(storyboard_id: str, body: ReviewRequest):
        try:
            sb = storyboard_store.get(storyboard_id)
        except KaytieeError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if sb is None:
            raise HTTPException(status_code=404, detail="Storyboard not found")
        target = (
            ReviewStatus.APPROVED if body.action == "approve" else ReviewStatus.CHANGES_REQUESTED
        )
        try:
            sb.apply_human_review(target=target, reviewer_name=body.reviewer, note=body.note)
            storyboard_store.save(sb)
            store.record_review(
                entity_type="storyboard",
                entity_id=sb.id,
                action=body.action,
                status=sb.status.value,
                reviewer=body.reviewer,
                note=body.note,
            )
        except KaytieeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"id": sb.id, "status": sb.status.value}

    @app.post("/api/storyboards/{storyboard_id}/render", status_code=202)
    def create_storyboard_render(
        storyboard_id: str,
        body: StoryboardRenderRequest,
    ):
        try:
            sb = storyboard_store.get(storyboard_id)
        except KaytieeError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if sb is None:
            raise HTTPException(status_code=404, detail="Storyboard not found")
        if not sb.is_approved:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"Storyboard '{sb.id}' is '{sb.status.value}'. "
                    "Human approval is required before rendering production animated video."
                ),
            )
        character = character_library.get(sb.character_id)
        if character is None:
            raise HTTPException(status_code=404, detail="Linked character not found")

        try:
            if body.audio:
                resolve_within(config.home.resolve(), body.audio)
            if body.bgm:
                resolve_within(config.home.resolve(), body.bgm)
            if body.environment_background:
                bg_candidate = resolve_within(
                    config.backgrounds_dir.resolve(), body.environment_background
                )
                if not bg_candidate.is_file():
                    raise HTTPException(
                        status_code=404,
                        detail=f"Background image '{body.environment_background}' not found.",
                    )
            target_w, target_h = sb.aspect_ratio.dimensions()
            OutputConfig(width=target_w, height=target_h, fps=body.fps, encoder=body.encoder)
        except HTTPException:
            raise
        except (KaytieeError, ValidationError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        output = (
            config.exports_dir / f"anim_{sb.video_style.value}_{sb.id[:8]}_{uuid4().hex[:6]}.mp4"
        )
        job_id = uuid4().hex
        vp_id = body.voice_profile_id or sb.voice_profile_id
        vp_obj = voice_library.get(vp_id) if vp_id else None
        credit_est = store.estimate_render_credits(
            render_mode=body.render_mode.value,
            scenes_count=len(sb.scenes),
            duration_seconds=sb.total_duration_seconds,
            use_live_gemini=body.use_live_gemini,
            uses_ai_tts=bool(vp_obj and vp_obj.provider == "gemini_tts" and body.use_live_gemini),
        )
        charged_credits = int(credit_est["charged_in_current_mode"])
        if charged_credits > 0:
            ok_reserve, cur_bal = store.reserve_credits_for_job(
                job_id=job_id,
                amount=charged_credits,
                note=f"Render '{sb.title[:80]}' ({body.render_mode.value})",
            )
            if not ok_reserve:
                raise HTTPException(
                    status_code=402,
                    detail=(
                        f"Không đủ credit để render: cần {charged_credits} credit, "
                        f"số dư hiện tại {cur_bal} credit. "
                        "Vui lòng nạp thêm trong Cài đặt → Ví Credit."
                    ),
                )

        store.create_job(
            job_id,
            sb.id,
            output,
            job_type="storyboard_render",
            render_mode=body.render_mode.value,
            title=sb.title,
            payload={
                "storyboard_id": sb.id,
                "audio": body.audio,
                "bgm": body.bgm,
                "voice_profile_id": vp_id,
                "render_mode": body.render_mode.value,
                "environment_background": body.environment_background,
                "hook_banner": body.hook_banner,
                "use_live_gemini": body.use_live_gemini,
                "allow_fallback": body.allow_fallback,
                "credits_reserved": charged_credits,
                "encoder": body.encoder.value,
                "fps": body.fps,
            },
        )
        worker.notify()
        wallet = store.get_credit_wallet(limit=1)
        return {
            "id": job_id,
            "status": "queued",
            "stage": "queued",
            "render_mode": body.render_mode.value,
            "output_path": str(output),
            "credits_charged": charged_credits,
            "credit_balance": wallet["balance"],
        }

    @app.get("/api/backgrounds")
    def list_local_backgrounds():
        config.ensure_directories()
        bg_dir = config.backgrounds_dir
        suffixes = {".png", ".jpg", ".jpeg", ".webp"}
        files = sorted(
            p.name for p in bg_dir.iterdir() if p.is_file() and p.suffix.lower() in suffixes
        )
        details = [
            {
                "filename": name,
                "url": f"/api/backgrounds/{name}",
                "size_bytes": (bg_dir / name).stat().st_size,
            }
            for name in files
        ]
        return {
            "directory": str(bg_dir),
            "items": files,
            "details": details,
            "count": len(files),
        }

    @app.post("/api/backgrounds/upload", status_code=201)
    async def upload_local_background(request: Request):
        """Upload 1..6 validated PNG/JPG/WEBP environment/background images for AI composition."""
        from kaytiee.modules.animation.image_validator import validate_character_image_bytes

        config.ensure_directories()
        form = await parse_multipart_request(request)
        if not form.files:
            raise HTTPException(
                status_code=422,
                detail="Vui lòng chọn ít nhất 1 ảnh bối cảnh (PNG, JPG hoặc WEBP).",
            )
        saved_items: list[dict[str, object]] = []
        bg_root = config.backgrounds_dir.resolve()
        for f in form.files:
            try:
                info = validate_character_image_bytes(f.data, filename=f.filename)
            except KaytieeError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            stem_clean = (
                "".join(
                    ch if ch.isalnum() or ch in {"-", "_"} else "_"
                    for ch in Path(f.filename or "scene_bg").stem[:40]
                ).strip("_")
                or "scene_bg"
            )
            fname = f"bg_{stem_clean}_{uuid4().hex[:8]}{info.extension}"
            dest = resolve_within(bg_root, fname)
            dest.write_bytes(f.data)
            saved_items.append(
                {
                    "filename": fname,
                    "url": f"/api/backgrounds/{fname}",
                    "mime_type": info.mime_type,
                    "width": info.width,
                    "height": info.height,
                    "size_bytes": info.size_bytes,
                }
            )
        return {"uploaded": saved_items, "count": len(saved_items)}

    @app.get("/api/backgrounds/{filename}")
    def get_local_background(filename: str):
        config.ensure_directories()
        try:
            safe_p = resolve_within(config.backgrounds_dir.resolve(), filename)
        except KaytieeError as exc:
            raise HTTPException(status_code=404, detail="Background not found") from exc
        if not safe_p.is_file():
            raise HTTPException(status_code=404, detail="Background not found")
        ext = safe_p.suffix.lower()
        media = (
            "image/jpeg"
            if ext in {".jpg", ".jpeg"}
            else ("image/webp" if ext == ".webp" else "image/png")
        )
        return FileResponse(safe_p, media_type=media)

    @app.delete("/api/backgrounds")
    def bulk_delete_backgrounds():
        """Delete all uploaded background/environment images safely."""
        config.ensure_directories()
        suffixes = {".png", ".jpg", ".jpeg", ".webp"}
        removed = 0
        for p in list(config.backgrounds_dir.iterdir()):
            if p.is_file() and p.suffix.lower() in suffixes:
                try:
                    p.unlink()
                    removed += 1
                except OSError:
                    continue
        return {"deleted": True, "deleted_count": removed}

    @app.delete("/api/backgrounds/{filename}")
    def delete_local_background(filename: str):
        config.ensure_directories()
        try:
            safe_p = resolve_within(config.backgrounds_dir.resolve(), filename)
        except KaytieeError as exc:
            raise HTTPException(status_code=404, detail="Background not found") from exc
        if not safe_p.is_file():
            raise HTTPException(status_code=404, detail="Background not found")
        safe_p.unlink(missing_ok=True)
        return {"deleted": True, "filename": filename}

    # ==================== PRODUCT LIBRARY, CHARACTER EDITOR & VOICE STUDIO ====================

    @app.get("/api/products")
    def list_saved_products():
        items = product_library.list_products()
        return {"items": [p.model_dump(mode="json") for p in items], "count": len(items)}

    @app.post("/api/products/import", status_code=201)
    def import_product_url(body: ProductImportRequest):
        try:
            saved = product_library.import_from_url(
                product_url=body.product_url,
                name=body.name,
                niche=body.niche,
                market=body.market,
                notes=body.notes,
            )
        except (ValidationError, KaytieeError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return saved.model_dump(mode="json")

    @app.get("/api/products/{product_id}")
    def get_saved_product(product_id: str):
        prod = product_library.get(product_id)
        if prod is None:
            raise HTTPException(status_code=404, detail="Product not found")
        return prod.model_dump(mode="json")

    @app.put("/api/products/{product_id}")
    def update_saved_product(product_id: str, body: ProductUpdateRequest):
        prod = product_library.get(product_id)
        if prod is None:
            raise HTTPException(status_code=404, detail="Product not found")
        updates = body.model_dump(exclude_none=True)
        updated = product_library.save(prod.model_copy(update=updates))
        return updated.model_dump(mode="json")

    @app.post("/api/products/{product_id}/re-extract")
    def re_extract_saved_product(product_id: str):
        updated = product_library.re_extract(product_id)
        if updated is None:
            raise HTTPException(status_code=404, detail="Product or URL not found")
        return updated.model_dump(mode="json")

    @app.post("/api/characters/manual", status_code=201)
    def create_character_manual(body: CharacterManualRequest):
        try:
            data = body.model_dump(exclude_none=True)
            spec = CharacterSpec(**data, created_by="manual")
            saved, _ = character_library.save(spec)
        except (ValidationError, KaytieeError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return _serialize_character(saved)

    @app.put("/api/characters/{character_id}")
    def revise_character(character_id: str, body: CharacterReviseRequest):
        try:
            updates = body.model_dump(exclude_none=True)
            note = str(updates.pop("note", "Edited in Character Studio"))
            revised, _ = character_library.revise(character_id, updates, note=note)
        except (ValidationError, KaytieeError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return _serialize_character(revised)

    @app.post("/api/characters/{character_id}/duplicate", status_code=201)
    def duplicate_character(character_id: str):
        try:
            cloned, _ = character_library.duplicate(character_id)
        except KaytieeError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return _serialize_character(cloned)

    @app.delete("/api/characters/{character_id}")
    def delete_character(character_id: str):
        try:
            removed = character_library.delete(character_id)
        except KaytieeError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if not removed:
            raise HTTPException(status_code=404, detail="Character not found")
        return {"deleted": True, "id": character_id}

    @app.put("/api/storyboards/{storyboard_id}")
    def update_storyboard(storyboard_id: str, body: StoryboardUpdateRequest):
        sb = storyboard_store.get(storyboard_id)
        if sb is None:
            raise HTTPException(status_code=404, detail="Storyboard not found")
        updates: dict[str, object] = {}
        if body.title is not None:
            updates["title"] = body.title
        if body.hook_banner is not None:
            updates["hook_banner"] = body.hook_banner
        if body.aspect_ratio is not None:
            updates["aspect_ratio"] = body.aspect_ratio
        if body.voice_profile_id is not None:
            updates["voice_profile_id"] = body.voice_profile_id
        if body.scenes is not None:
            updates["scenes"] = body.scenes
        updated = sb.model_copy(update=updates)
        storyboard_store.save(updated)
        return updated.model_dump(mode="json")

    @app.get("/api/voices")
    def list_voices():
        items = voice_library.list_profiles()
        return {"items": [v.model_dump(mode="json") for v in items], "count": len(items)}

    @app.post("/api/voices", status_code=201)
    def create_voice_profile(body: VoiceProfile):
        saved = voice_library.save(body)
        return saved.model_dump(mode="json")

    @app.post("/api/voices/preview")
    def preview_voice(body: VoicePreviewRequest):
        profile = voice_library.get(body.voice_profile_id)
        if profile is None:
            raise HTTPException(status_code=404, detail="Voice profile not found")
        plan = VoiceDirectionPlan(
            language=profile.language,
            segments=[
                VoiceSegment(
                    segment_index=1,
                    spoken_text=body.text,
                    emotion=body.emotion,
                    delivery_style=body.delivery_style,
                    speaking_rate=body.speaking_rate,  # type: ignore[arg-type]
                )
            ],
        )
        eff = effective_config()
        selected_tts_model = eff.gemini_tts_model or profile.model
        preview_wav = config.temp_dir / f"preview_{uuid4().hex[:10]}.wav"
        try:
            if profile.provider == "gemini_tts":
                provider = GeminiTTSProvider(
                    api_key=eff.gemini_api_key,
                    model=selected_tts_model,
                    base_url=eff.gemini_api_base_url,
                    timeout_seconds=max(eff.ai_timeout_seconds, 45.0),
                    transport=app.state.gemini_transport,
                )
                synth = provider.synthesize(plan, profile, preview_wav)
            else:
                synth = WindowsSAPITTSProvider().synthesize(plan, profile, preview_wav)
            wav_bytes = synth.wav_path.read_bytes()
            store.record_usage(
                provider=synth.provider,
                model=(
                    selected_tts_model
                    if profile.provider == "gemini_tts"
                    else "windows-sapi-offline"
                ),
                capability="tts",
                audio_seconds=float(synth.duration_seconds),
            )
        except AIAuthError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        except AIRateLimitError as exc:
            raise HTTPException(status_code=429, detail=str(exc)) from exc
        except AINetworkError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        except (ValidationError, KaytieeError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        finally:
            preview_wav.unlink(missing_ok=True)

        return Response(
            content=wav_bytes,
            media_type="audio/wav",
            headers={
                "X-Kaytiee-Voice-Provider": synth.provider,
                "X-Kaytiee-Voice-Model": (
                    selected_tts_model
                    if profile.provider == "gemini_tts"
                    else "windows-sapi-offline"
                ),
                "X-Kaytiee-Voice-Expressive": str(synth.expressive).lower(),
                "X-Kaytiee-Voice-Duration": str(synth.duration_seconds),
            },
        )

    # ==================== BYOK PROVIDERS, USAGE LEDGER & REVIEW AUDIT ====================

    @app.get("/api/providers")
    def list_providers():
        eff = effective_config()
        items = [
            build_provider_summary(
                pid,
                config=eff,
                credentials=credentials,
                saved_prefs=store.get_provider_config(pid),
            )
            for pid in PROVIDER_CATALOG
        ]
        return {
            "items": items,
            "count": len(items),
            "credential_backend": credentials.backend_name,
            "credential_writable": credentials.is_writable,
        }

    @app.put("/api/providers/{provider_id}/credential")
    def save_provider_credential(provider_id: str, body: ProviderCredentialRequest):
        spec = PROVIDER_CATALOG.get(provider_id)
        if spec is None:
            raise HTTPException(status_code=404, detail="Provider not found")
        if not spec.requires_api_key:
            raise HTTPException(
                status_code=400, detail=f"Provider '{provider_id}' does not require an API key."
            )
        raw_key = body.api_key.get_secret_value().strip()
        if provider_id == "gemini" and raw_key.startswith("sk-"):
            raise HTTPException(
                status_code=422,
                detail=(
                    "Key bắt đầu bằng 'sk-' là OpenAI/ChatGPT API key, không phải Gemini key. "
                    "Hãy dán vào thẻ 'OpenAI / ChatGPT API' bên dưới."
                ),
            )
        if provider_id == "openai" and raw_key.startswith("AIza"):
            raise HTTPException(
                status_code=422,
                detail=(
                    "Key bắt đầu bằng 'AIza' là Google Gemini API key, không phải OpenAI key. "
                    "Hãy dán vào thẻ 'Google Gemini Developer API'."
                ),
            )
        try:
            status = credentials.save_secret(provider_id, raw_key)
        except CredentialStorageError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        # Best-effort automatic model discovery immediately after saving a key.
        discovered_count = 0
        eff = effective_config()
        try:
            if provider_id == "gemini":
                discovered = list_gemini_models(
                    api_key=eff.gemini_api_key,
                    base_url=eff.gemini_api_base_url,
                    timeout_seconds=min(eff.ai_timeout_seconds, 10.0),
                    get_transport=app.state.gemini_get_transport,
                )
            elif provider_id == "openai":
                discovered = list_openai_models(
                    api_key=eff.openai_api_key,
                    base_url=eff.openai_api_base_url,
                    timeout_seconds=min(eff.ai_timeout_seconds, 10.0),
                    get_transport=app.state.gemini_get_transport,
                )
            else:
                discovered = []
            if discovered:
                prefs = store.get_provider_config(provider_id) or {}
                manual_only = [
                    m for m in (prefs.get("custom_models") or []) if m.get("source") != "discovered"
                ]
                store.upsert_provider_config(provider_id, custom_models=[*manual_only, *discovered])
                discovered_count = len(discovered)
        except Exception:
            # Keep credential saved cleanly even when offline or in unit tests.
            discovered_count = 0

        return {
            "provider_id": provider_id,
            "configured": status.configured,
            "source": status.source,
            "masked_hint": status.masked_hint,
            "storage_backend": credentials.backend_name,
            "discovered_count": discovered_count,
        }

    @app.delete("/api/providers/{provider_id}/credential")
    def delete_provider_credential(provider_id: str):
        if provider_id not in PROVIDER_CATALOG:
            raise HTTPException(status_code=404, detail="Provider not found")
        try:
            removed, status = credentials.remove_secret(provider_id)
        except CredentialStorageError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {
            "provider_id": provider_id,
            "removed": removed,
            "configured": status.configured,
            "source": status.source,
            "masked_hint": status.masked_hint,
        }

    @app.put("/api/providers/{provider_id}/config")
    def update_provider_config(provider_id: str, body: ProviderConfigUpdateRequest):
        if provider_id not in PROVIDER_CATALOG:
            raise HTTPException(status_code=404, detail="Provider not found")
        store.upsert_provider_config(
            provider_id,
            enabled=body.enabled,
            selected_models=body.selected_models,
            custom_pricing=body.custom_pricing,
        )
        eff = effective_config()
        return build_provider_summary(
            provider_id,
            config=eff,
            credentials=credentials,
            saved_prefs=store.get_provider_config(provider_id),
        )

    @app.post("/api/providers/{provider_id}/models", status_code=201)
    def add_provider_custom_model(provider_id: str, body: CustomModelRequest):
        if provider_id not in PROVIDER_CATALOG:
            raise HTTPException(status_code=404, detail="Provider not found")
        prefs = store.get_provider_config(provider_id) or {}
        existing = list(prefs.get("custom_models") or [])
        filtered = [
            m
            for m in existing
            if not (m.get("id") == body.id and m.get("capability") == body.capability)
        ]
        filtered.append(
            {
                "id": body.id,
                "label": body.label or f"{body.id} (Tùy chỉnh)",
                "capability": body.capability,
                "notes": body.notes,
                "pricing_status": "unknown",
                "source": "custom",
            }
        )
        selected_update = {body.capability: body.id} if body.select_immediately else None
        store.upsert_provider_config(
            provider_id,
            custom_models=filtered,
            selected_models=selected_update,
        )
        eff = effective_config()
        return build_provider_summary(
            provider_id,
            config=eff,
            credentials=credentials,
            saved_prefs=store.get_provider_config(provider_id),
        )

    @app.delete("/api/providers/{provider_id}/models/{model_id}")
    def delete_provider_custom_model(provider_id: str, model_id: str):
        if provider_id not in PROVIDER_CATALOG:
            raise HTTPException(status_code=404, detail="Provider not found")
        prefs = store.get_provider_config(provider_id) or {}
        existing = list(prefs.get("custom_models") or [])
        kept = [m for m in existing if m.get("id") != model_id]
        if len(kept) == len(existing):
            raise HTTPException(status_code=404, detail="Custom model not found")
        store.upsert_provider_config(provider_id, custom_models=kept)
        eff = effective_config()
        return build_provider_summary(
            provider_id,
            config=eff,
            credentials=credentials,
            saved_prefs=store.get_provider_config(provider_id),
        )

    @app.post("/api/providers/{provider_id}/discover-models")
    def discover_provider_models(provider_id: str):
        if provider_id not in PROVIDER_CATALOG:
            raise HTTPException(status_code=404, detail="Provider not found")
        if provider_id not in {"gemini", "openai"}:
            raise HTTPException(
                status_code=400,
                detail=f"Provider '{provider_id}' does not support remote model discovery.",
            )
        eff = effective_config()
        try:
            if provider_id == "gemini":
                discovered = list_gemini_models(
                    api_key=eff.gemini_api_key,
                    base_url=eff.gemini_api_base_url,
                    timeout_seconds=min(eff.ai_timeout_seconds, 15.0),
                    get_transport=app.state.gemini_get_transport,
                )
            else:
                discovered = list_openai_models(
                    api_key=eff.openai_api_key,
                    base_url=eff.openai_api_base_url,
                    timeout_seconds=min(eff.ai_timeout_seconds, 15.0),
                    get_transport=app.state.gemini_get_transport,
                )
        except AIAuthError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        except AINetworkError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        except KaytieeError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        prefs = store.get_provider_config(provider_id) or {}
        manual_only = [
            m for m in (prefs.get("custom_models") or []) if m.get("source") != "discovered"
        ]
        merged_custom = [*manual_only, *discovered]
        store.upsert_provider_config(provider_id, custom_models=merged_custom)
        summary = build_provider_summary(
            provider_id,
            config=eff,
            credentials=credentials,
            saved_prefs=store.get_provider_config(provider_id),
        )
        return {
            "discovered_count": len(discovered),
            "provider": summary,
        }

    @app.post("/api/providers/{provider_id}/test")
    def test_provider_connection(provider_id: str):
        if provider_id not in PROVIDER_CATALOG:
            raise HTTPException(status_code=404, detail="Provider not found")
        if provider_id == "gemini":
            return ai_test_connection()
        if provider_id == "openai":
            eff = effective_config()
            try:
                res = check_openai_connection(
                    api_key=eff.openai_api_key,
                    model=eff.openai_model,
                    base_url=eff.openai_api_base_url,
                    timeout_seconds=min(eff.ai_timeout_seconds, 15.0),
                    get_transport=app.state.gemini_get_transport,
                )
                store.upsert_provider_config(
                    "openai",
                    last_test_ok=True,
                    last_test_status="ok",
                    last_test_message=res["message"],
                )
                return res
            except (AIAuthError, AINetworkError, AITimeoutError, KaytieeError) as exc:
                store.upsert_provider_config(
                    "openai",
                    last_test_ok=False,
                    last_test_status="failed",
                    last_test_message=str(exc),
                )
                raise HTTPException(status_code=422, detail=str(exc)) from exc
        if provider_id == "local_ffmpeg":
            from kaytiee.services.environment import CheckStatus, run_healthcheck

            results = run_healthcheck(config, gpu_test=False)
            ok = all(
                c.status is not CheckStatus.FAIL for c in results if c.name in {"ffmpeg", "ffprobe"}
            )
            msg = (
                "FFmpeg & ffprobe sẵn sàng trên máy cục bộ (miễn phí, không tốn quota AI)."
                if ok
                else "Không tìm thấy FFmpeg/ffprobe. Vui lòng cài đặt FFmpeg và thêm vào PATH."
            )
            store.upsert_provider_config(
                provider_id,
                last_test_ok=ok,
                last_test_status="ok" if ok else "missing_ffmpeg",
                last_test_message=msg,
                last_test_at=store.now(),
            )
            return {
                "ok": ok,
                "status": "ok" if ok else "missing_ffmpeg",
                "message": msg,
                "provider": provider_id,
                "consumes_generation_quota": False,
            }
        msg = "Offline Mock sẵn sàng cho kiểm thử kỹ thuật (không phải AI thật, không tốn phí)."
        store.upsert_provider_config(
            provider_id,
            last_test_ok=True,
            last_test_status="ok",
            last_test_message=msg,
            last_test_at=store.now(),
        )
        return {
            "ok": True,
            "status": "ok",
            "message": msg,
            "provider": provider_id,
            "consumes_generation_quota": False,
        }

    # ==================== COMMERCIAL CREDIT WALLET & BILLING ====================

    @app.get("/api/billing/credits")
    def get_billing_credits(limit: int = 30):
        return store.get_credit_wallet(limit=max(1, min(100, limit)))

    @app.put("/api/billing/config")
    def update_billing_config_api(body: BillingConfigUpdateRequest):
        updated = store.update_billing_config(mode=body.mode, rates=body.rates)
        wallet = store.get_credit_wallet(limit=15)
        return {**wallet, **updated}

    @app.post("/api/billing/topup", status_code=201)
    def topup_billing_credits(body: CreditTopupRequest):
        return store.topup_credits(body.amount, note=body.note)

    @app.post("/api/billing/estimate")
    def estimate_billing_credits(body: CreditEstimateRequest):
        vp_obj = voice_library.get(body.voice_profile_id) if body.voice_profile_id else None
        est = store.estimate_render_credits(
            render_mode=body.render_mode.value,
            scenes_count=body.scenes_count,
            duration_seconds=body.duration_seconds,
            use_live_gemini=body.use_live_gemini,
            uses_ai_tts=bool(vp_obj and vp_obj.provider == "gemini_tts" and body.use_live_gemini),
        )
        wallet = store.get_credit_wallet(limit=1)
        return {
            **est,
            "current_balance": wallet["balance"],
            "sufficient": wallet["balance"] >= est["charged_in_current_mode"],
        }

    @app.get("/api/usage")
    def get_usage(limit: int = 50):
        bounded = max(1, min(200, limit))
        return {
            "summary": store.summarize_usage(),
            "events": store.list_usage(limit=bounded),
        }

    @app.get("/api/reviews")
    def list_reviews(entity_type: str | None = None, limit: int = 50):
        bounded = max(1, min(200, limit))
        items = store.list_reviews(entity_type=entity_type, limit=bounded)
        return {"items": items, "count": len(items)}

    # ==================== DURATION PLANNER & REFERENCE VIDEO STUDIO ====================

    @app.get("/api/duration/plan")
    def get_duration_plan(
        seconds: float = 30.0,
        language: str = "vi",
        speaking_rate: str = "normal",
    ):
        plan = plan_duration(seconds, language=language, speaking_rate=speaking_rate)
        return {
            **asdict(plan),
            "presets_seconds": list(DURATION_PRESETS_SECONDS),
        }

    def _serialize_reference(rec) -> dict[str, object]:
        return {
            **rec.model_dump(mode="json"),
            "thumbnail_url": (
                f"/api/references/{rec.id}/thumbnail" if rec.thumbnail_rel_path else None
            ),
            "contact_sheet_url": (
                f"/api/references/{rec.id}/contact-sheet" if rec.contact_sheet_rel_path else None
            ),
        }

    @app.get("/api/references")
    def list_references():
        items = reference_library.list_references()
        return {"items": [_serialize_reference(r) for r in items], "count": len(items)}

    @app.get("/api/references/{ref_id}")
    def get_reference(ref_id: str):
        try:
            rec = reference_library.get_reference(ref_id)
        except KaytieeError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if rec is None:
            raise HTTPException(status_code=404, detail="Reference video not found")
        return _serialize_reference(rec)

    @app.post("/api/references/upload", status_code=201)
    async def upload_reference_video(request: Request):
        raw_filename = unquote(request.headers.get("x-filename") or "reference.mp4")
        display_name = unquote(request.headers.get("x-display-name") or "").strip() or None
        temp_upload = (
            config.temp_dir
            / f"upload_{uuid4().hex[:12]}{Path(raw_filename).suffix.lower() or '.mp4'}"
        )
        total_written = 0
        try:
            with temp_upload.open("wb") as fh:
                async for chunk in request.stream():
                    if not chunk:
                        continue
                    total_written += len(chunk)
                    if total_written > MAX_REFERENCE_UPLOAD_BYTES:
                        raise HTTPException(
                            status_code=413,
                            detail="File exceeds maximum reference upload size (200 MB).",
                        )
                    fh.write(chunk)
            rec = reference_library.register_uploaded_file(
                temp_file=temp_upload,
                original_filename=raw_filename,
                display_name=display_name,
                ffprobe_path=config.ffprobe_path,
            )
            return _serialize_reference(rec)
        except HTTPException:
            temp_upload.unlink(missing_ok=True)
            raise
        except (ValidationError, KaytieeError) as exc:
            temp_upload.unlink(missing_ok=True)
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except Exception as exc:
            temp_upload.unlink(missing_ok=True)
            raise HTTPException(status_code=500, detail=f"Upload failed: {exc}") from exc

    @app.post("/api/references/import-url", status_code=201)
    def import_reference_url_endpoint(body: ReferenceUrlImportRequest):
        try:
            result = import_reference_from_url(
                url=body.url,
                library=reference_library,
                temp_dir=config.temp_dir,
                display_name=body.display_name,
                auto_analyze=body.auto_analyze,
                ffprobe_path=config.ffprobe_path,
                ffmpeg_path=config.ffmpeg_path,
                dns_resolver=reference_dns_resolver,
                opener=reference_url_opener,
            )
        except ReferenceImportError as exc:
            raise HTTPException(
                status_code=exc.http_status,
                detail={
                    "message": str(exc),
                    "error_code": exc.error_code,
                    "existing_reference_id": exc.existing_reference_id,
                },
            ) from exc
        except (ValidationError, KaytieeError) as exc:
            raise HTTPException(
                status_code=422,
                detail={"message": str(exc), "error_code": "invalid_url"},
            ) from exc
        return {
            "reference": _serialize_reference(result.reference),
            "style_profile": (
                result.style_profile.model_dump(mode="json")
                if result.style_profile is not None
                else None
            ),
            "source_kind": result.source_kind,
            "message": result.message,
        }

    @app.post("/api/references/{ref_id}/analyze")
    def analyze_reference_endpoint(ref_id: str, body: ReferenceAnalyzeRequest | None = None):
        try:
            analyzed, profile = reference_library.analyze_and_create_profile(
                ref_id,
                profile_name=body.profile_name if body else None,
                ffmpeg_path=config.ffmpeg_path,
            )
        except KaytieeError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        eff = effective_config()
        if eff.gemini_api_key is not None and analyzed.contact_sheet_rel_path:
            sheet_path = reference_library.resolve_asset_path(analyzed.contact_sheet_rel_path)
            enriched = enrich_style_profile_with_gemini_vision(
                profile,
                sheet_path,
                api_key=eff.gemini_api_key,
                model=eff.gemini_model,
                base_url=eff.gemini_api_base_url,
                timeout_seconds=min(eff.ai_timeout_seconds, 25.0),
                transport=app.state.gemini_transport,
            )
            if enriched.analysis_mode == "gemini_assisted":
                profile = reference_library.save_profile(enriched)

        return {
            "reference": _serialize_reference(analyzed),
            "style_profile": profile.model_dump(mode="json"),
        }

    @app.delete("/api/references/{ref_id}")
    def delete_reference_endpoint(ref_id: str):
        try:
            removed = reference_library.delete_reference(ref_id)
        except KaytieeError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if not removed:
            raise HTTPException(status_code=404, detail="Reference video not found")
        return {"deleted": True, "id": ref_id}

    @app.get("/api/references/{ref_id}/thumbnail")
    def get_reference_thumbnail(ref_id: str):
        try:
            rec = reference_library.get_reference(ref_id)
        except KaytieeError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if rec is None:
            raise HTTPException(status_code=404, detail="Reference video not found")
        path = reference_library.resolve_asset_path(rec.thumbnail_rel_path)
        if path is None:
            raise HTTPException(status_code=404, detail="Thumbnail not yet generated")
        return FileResponse(path, media_type="image/jpeg")

    @app.get("/api/references/{ref_id}/contact-sheet")
    def get_reference_contact_sheet(ref_id: str):
        try:
            rec = reference_library.get_reference(ref_id)
        except KaytieeError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if rec is None:
            raise HTTPException(status_code=404, detail="Reference video not found")
        path = reference_library.resolve_asset_path(rec.contact_sheet_rel_path)
        if path is None:
            raise HTTPException(status_code=404, detail="Contact sheet not yet generated")
        return FileResponse(path, media_type="image/jpeg")

    @app.get("/api/style-profiles")
    def list_style_profiles():
        items = reference_library.list_profiles()
        return {"items": [p.model_dump(mode="json") for p in items], "count": len(items)}

    @app.get("/api/style-profiles/{profile_id}")
    def get_style_profile(profile_id: str):
        try:
            prof = reference_library.get_profile(profile_id)
        except KaytieeError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if prof is None:
            raise HTTPException(status_code=404, detail="Style profile not found")
        return prof.model_dump(mode="json")

    @app.put("/api/style-profiles/{profile_id}")
    def update_style_profile(profile_id: str, body: StyleProfileUpdateRequest):
        try:
            updated = reference_library.update_profile(
                profile_id, body.model_dump(exclude_none=True)
            )
        except (ValidationError, KaytieeError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if updated is None:
            raise HTTPException(status_code=404, detail="Style profile not found")
        return updated.model_dump(mode="json")

    @app.post("/api/style-profiles/{profile_id}/duplicate", status_code=201)
    def duplicate_style_profile(profile_id: str):
        try:
            cloned = reference_library.duplicate_profile(profile_id)
        except KaytieeError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if cloned is None:
            raise HTTPException(status_code=404, detail="Style profile not found")
        return cloned.model_dump(mode="json")

    @app.delete("/api/style-profiles/{profile_id}")
    def delete_style_profile(profile_id: str):
        try:
            removed = reference_library.delete_profile(profile_id)
        except KaytieeError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if not removed:
            raise HTTPException(status_code=404, detail="Style profile not found")
        return {"deleted": True, "id": profile_id}

    # -------------------- Essential Video Edit (Rough-Cut) --------------------

    def _probe_duration_ms(video_path: Path) -> int:
        try:
            info = probe_video(video_path, ffprobe_path=config.ffprobe_path)
            return max(500, round(info.duration * 1000))
        except Exception:
            return 5000

    def _validate_edit_workspace_paths(
        segments: list[EditSegment],
        audio: EditAudioMix,
        framing: EditFraming | None = None,
    ) -> None:
        workspace = config.home.resolve()
        for seg in segments:
            _, kind = validate_media_asset_path(workspace, seg.source_path)
            if kind is not AssetKind.VIDEO:
                raise HTTPException(
                    status_code=422,
                    detail=f"Segment '{seg.id}' must reference a video file.",
                )
        if audio.bgm_path:
            validate_audio_path(workspace, audio.bgm_path)
        if audio.voice_path:
            validate_audio_path(workspace, audio.voice_path)
        if framing is not None and framing.logo_path:
            _, logo_kind = validate_media_asset_path(workspace, framing.logo_path)
            if logo_kind is not AssetKind.IMAGE:
                raise HTTPException(
                    status_code=422,
                    detail="Logo watermark must be a supported image file.",
                )

    @app.get("/api/edits")
    def list_edits():
        items = [p.model_dump(mode="json") for p in store.list_edit_projects()]
        return {"items": items, "count": len(items)}

    @app.post("/api/edits", status_code=201)
    def create_edit(body: EditCreateRequest):
        workspace = config.home.resolve()
        built_segments: list[EditSegment] = []
        title = (body.title or "").strip()

        raw_inputs = list(body.segments)
        if not raw_inputs and body.source_paths:
            raw_inputs = [EditCreateSegmentInput(source_path=p) for p in body.source_paths]

        if not raw_inputs and body.source_render_job_id:
            render_job = store.get_job(body.source_render_job_id)
            if render_job is None:
                raise HTTPException(status_code=404, detail="Source render job not found")
            if render_job["status"] != "completed":
                raise HTTPException(
                    status_code=409,
                    detail="Source render job is not completed yet",
                )
            raw_inputs = [
                EditCreateSegmentInput(
                    source_path=render_job["output_path"],
                    label=render_job.get("title") or "Clip gốc",
                )
            ]
            if not title:
                title = f"Edit · {render_job.get('title') or render_job['id']}"

        if not raw_inputs:
            raise HTTPException(
                status_code=422,
                detail="Provide segments, source_paths, or source_render_job_id.",
            )

        try:
            for idx, item in enumerate(raw_inputs):
                resolved, kind = validate_media_asset_path(workspace, item.source_path)
                if kind is not AssetKind.VIDEO:
                    raise HTTPException(
                        status_code=422,
                        detail=f"Source '{item.source_path}' is not a supported video file.",
                    )
                end_ms = (
                    item.end_ms
                    if item.end_ms is not None
                    else max(item.start_ms + 500, _probe_duration_ms(resolved))
                )
                rel_path = resolved.relative_to(workspace).as_posix()
                built_segments.append(
                    EditSegment(
                        source_path=rel_path,
                        start_ms=item.start_ms,
                        end_ms=end_ms,
                        order=idx,
                        keep=True,
                        volume=item.volume,
                        speed=item.speed,
                        label=item.label or f"Đoạn {idx + 1}",
                        transcript_text=item.transcript_text,
                    )
                )
            if body.audio.bgm_path:
                validate_audio_path(workspace, body.audio.bgm_path)
            if body.audio.voice_path:
                validate_audio_path(workspace, body.audio.voice_path)
            project = EditProject(
                title=title or f"Edit · {Path(built_segments[0].source_path).stem}",
                segments=built_segments,
                hook_title=body.hook_title,
                captions=body.captions,
                audio=body.audio,
                framing=body.framing,
                source_render_job_id=body.source_render_job_id,
            )
        except HTTPException:
            raise
        except (ValidationError, KaytieeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        created = store.create_edit_project(project)
        return created.model_dump(mode="json")

    @app.post("/api/edits/upload", status_code=201)
    async def upload_edit_video(request: Request):
        content_type = request.headers.get("content-type", "")
        raw_body = await request.body()
        max_bytes = 250 * 1024 * 1024
        if len(raw_body) > max_bytes:
            raise HTTPException(status_code=413, detail="Video upload exceeds 250 MB limit")
        try:
            fields, files = parse_multipart_request(content_type, raw_body)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        upload = next((f for f in files if f.field_name == "file"), None) or (
            files[0] if files else None
        )
        if upload is None or not upload.data:
            raise HTTPException(status_code=422, detail="Missing video file upload")

        orig_name = Path(upload.filename or "clip.mp4").name
        suffix = Path(orig_name).suffix.lower()
        if suffix not in VIDEO_SUFFIXES:
            raise HTTPException(
                status_code=422,
                detail=f"Unsupported video format {suffix or '(none)'}",
            )

        edit_uploads_dir = config.storage_root / "edit_uploads"
        edit_uploads_dir.mkdir(parents=True, exist_ok=True)
        saved_name = f"edit_{uuid4().hex[:10]}{suffix}"
        saved_path = resolve_within(config.home.resolve(), edit_uploads_dir / saved_name)
        saved_path.write_bytes(upload.data)

        workspace = config.home.resolve()
        rel_path = saved_path.relative_to(workspace).as_posix()
        dur_ms = _probe_duration_ms(saved_path)
        title = (fields.get("title") or "").strip() or f"Edit · {Path(orig_name).stem}"
        project = EditProject(
            title=title,
            segments=[
                EditSegment(
                    source_path=rel_path,
                    start_ms=0,
                    end_ms=dur_ms,
                    order=0,
                    keep=True,
                    label=Path(orig_name).stem[:60] or "Clip 1",
                )
            ],
        )
        created = store.create_edit_project(project)
        return created.model_dump(mode="json")

    @app.get("/api/edits/{edit_id}")
    def get_edit(edit_id: str):
        project = store.get_edit_project(edit_id)
        if project is None:
            raise HTTPException(status_code=404, detail="Edit project not found")
        return project.model_dump(mode="json")

    @app.put("/api/edits/{edit_id}")
    def update_edit(edit_id: str, body: EditUpdateRequest):
        existing = store.get_edit_project(edit_id)
        if existing is None:
            raise HTTPException(status_code=404, detail="Edit project not found")
        try:
            _validate_edit_workspace_paths(body.segments, body.audio, body.framing)
            updated_model = existing.model_copy(
                update={
                    "title": body.title or existing.title,
                    "status": "draft",
                    "segments": body.segments,
                    "hook_title": body.hook_title,
                    "captions": body.captions,
                    "audio": body.audio,
                    "framing": body.framing,
                }
            )
            # Re-validate full EditProject invariants (unique segment IDs, etc.)
            validated = EditProject.model_validate(updated_model.model_dump())
            saved = store.update_edit_project(validated)
        except HTTPException:
            raise
        except (ValidationError, KaytieeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return saved.model_dump(mode="json")

    @app.delete("/api/edits/{edit_id}")
    def delete_edit(edit_id: str):
        removed = store.delete_edit_project(edit_id)
        if not removed:
            raise HTTPException(status_code=404, detail="Edit project not found")
        return {"deleted": True, "id": edit_id}

    @app.get("/api/edits/{edit_id}/source")
    def get_edit_source_video(edit_id: str, segment_id: str | None = None):
        project = store.get_edit_project(edit_id)
        if project is None:
            raise HTTPException(status_code=404, detail="Edit project not found")
        seg = (
            next((s for s in project.segments if s.id == segment_id), None)
            if segment_id
            else (project.ordered_segments()[0] if project.segments else None)
        )
        if seg is None:
            raise HTTPException(status_code=404, detail="Segment not found")
        try:
            safe_path, _ = validate_media_asset_path(config.home.resolve(), seg.source_path)
        except KaytieeError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        return FileResponse(safe_path, media_type="video/mp4")

    @app.post("/api/edits/{edit_id}/render", status_code=202)
    def render_edit(edit_id: str, body: EditRenderRequest):
        project = store.get_edit_project(edit_id)
        if project is None:
            raise HTTPException(status_code=404, detail="Edit project not found")
        if not project.active_segments():
            raise HTTPException(
                status_code=422,
                detail="Không thể render khi tất cả segment đều bị xóa (keep=false).",
            )
        try:
            _validate_edit_workspace_paths(project.segments, project.audio, project.framing)
        except KaytieeError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        job_id = uuid4().hex[:12]
        suffix = "preview" if body.mode is EditRenderMode.PREVIEW else "final"
        output = config.exports_dir / f"edit_{edit_id}_{suffix}_{job_id}.mp4"
        store.create_job(
            job_id,
            edit_id,
            output,
            job_type="edit_render",
            render_mode=f"edit_{suffix}",
            title=f"{project.title} ({'Preview' if suffix == 'preview' else 'Final 1080p'})",
            payload={
                "edit_id": edit_id,
                "mode": body.mode.value,
                "encoder": body.encoder.value,
                "fps": body.fps,
            },
        )
        worker.notify()
        return {
            "id": job_id,
            "job_id": job_id,
            "edit_id": edit_id,
            "mode": body.mode.value,
            "status": "queued",
            "stage": "queued",
            "output_path": str(output),
            "poll_url": f"/api/renders/{job_id}",
        }

    @app.post("/api/edits/{edit_id}/auto-captions")
    def auto_captions_edit(edit_id: str, body: EditAutoCaptionsRequest):
        project = store.get_edit_project(edit_id)
        if project is None:
            raise HTTPException(status_code=404, detail="Edit project not found")
        eff = effective_config()
        chosen = body.provider
        if chosen is None:
            if eff.gemini_api_key is not None:
                chosen = AIProviderName.GEMINI
            elif eff.openai_api_key is not None:
                chosen = AIProviderName.OPENAI
            else:
                raise HTTPException(
                    status_code=422,
                    detail=(
                        "Chưa cấu hình API Key AI (Gemini hoặc OpenAI). "
                        "Hãy nhập API Key trong tab Cài đặt BYOK để tạo/dịch phụ đề tự động."
                    ),
                )
        try:
            provider = create_ai_provider(
                eff,
                override_provider=chosen,
                gemini_transport=app.state.gemini_transport,
                gemini_get_transport=app.state.gemini_get_transport,
            )
            hook, captions = generate_ai_captions_for_edit(
                project,
                provider,
                topic_hint=body.topic_hint,
                target_language=body.target_language,
            )
            updated = store.update_edit_project(
                project.model_copy(
                    update={
                        "hook_title": hook or project.hook_title,
                        "captions": captions or project.captions,
                    }
                )
            )
        except (AIAuthError, AIRateLimitError, AINetworkError, AITimeoutError, KaytieeError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return updated.model_dump(mode="json")

    @app.post("/api/edits/batch-render", status_code=202)
    def batch_render_edits(body: EditBatchRenderRequest):
        template: EditTemplate | None = None
        if body.template_id:
            template = store.get_edit_template(body.template_id)
            if template is None:
                raise HTTPException(status_code=404, detail="Render template not found")

        queued_jobs: list[dict[str, object]] = []
        suffix = "preview" if body.mode is EditRenderMode.PREVIEW else "final"
        for edit_id in body.edit_ids:
            project = store.get_edit_project(edit_id)
            if project is None:
                raise HTTPException(status_code=404, detail=f"Edit project '{edit_id}' not found")
            if template is not None:
                project = store.update_edit_project(
                    project.model_copy(
                        update={
                            "framing": template.framing,
                            "audio": template.audio,
                            "hook_title": project.hook_title or template.hook_title_default,
                        }
                    )
                )
            if not project.active_segments():
                raise HTTPException(
                    status_code=422,
                    detail=f"Edit project '{edit_id}' has zero kept segments.",
                )
            try:
                _validate_edit_workspace_paths(project.segments, project.audio, project.framing)
            except KaytieeError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc

            job_id = uuid4().hex[:12]
            output = config.exports_dir / f"edit_{edit_id}_{suffix}_{job_id}.mp4"
            store.create_job(
                job_id,
                edit_id,
                output,
                job_type="edit_render",
                render_mode=f"edit_{suffix}",
                title=f"[Batch] {project.title}",
                payload={
                    "edit_id": edit_id,
                    "mode": body.mode.value,
                    "encoder": body.encoder.value,
                    "fps": body.fps,
                },
            )
            queued_jobs.append(
                {
                    "id": job_id,
                    "job_id": job_id,
                    "edit_id": edit_id,
                    "status": "queued",
                    "poll_url": f"/api/renders/{job_id}",
                }
            )
        worker.notify()
        return {"jobs": queued_jobs, "count": len(queued_jobs), "mode": body.mode.value}

    # -------------------- Reusable Render Templates --------------------

    @app.get("/api/edit-templates")
    def list_edit_templates():
        items = [t.model_dump(mode="json") for t in store.list_edit_templates()]
        return {"items": items, "count": len(items)}

    @app.post("/api/edit-templates", status_code=201)
    def create_edit_template(body: EditTemplateCreateRequest):
        workspace = config.home.resolve()
        try:
            if body.audio.bgm_path:
                validate_audio_path(workspace, body.audio.bgm_path)
            if body.audio.voice_path:
                validate_audio_path(workspace, body.audio.voice_path)
            if body.framing.logo_path:
                _, kind = validate_media_asset_path(workspace, body.framing.logo_path)
                if kind is not AssetKind.IMAGE:
                    raise HTTPException(status_code=422, detail="Logo must be an image file")
            tpl = EditTemplate(
                name=body.name,
                description=body.description,
                framing=body.framing,
                audio=body.audio,
                hook_title_default=body.hook_title_default,
            )
        except HTTPException:
            raise
        except (ValidationError, KaytieeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        saved = store.create_edit_template(tpl)
        return saved.model_dump(mode="json")

    @app.delete("/api/edit-templates/{template_id}")
    def delete_edit_template(template_id: str):
        removed = store.delete_edit_template(template_id)
        if not removed:
            raise HTTPException(status_code=404, detail="Render template not found")
        return {"deleted": True, "id": template_id}

    return app
