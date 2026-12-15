"""FastAPI application for the local-first Kaytiee dashboard."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from dataclasses import asdict
from pathlib import Path
from urllib.parse import unquote
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, HttpUrl, SecretStr, ValidationError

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
    ExpressionName,
    EyeStyle,
    HairStyle,
    HeadShape,
    OutfitStyle,
    RenderMode,
    StoryboardScene,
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
from kaytiee.modules.reference.library import MAX_REFERENCE_UPLOAD_BYTES
from kaytiee.modules.reference.url_importer import (
    DnsResolver,
    StreamOpener,
    _default_dns_resolver,
)
from kaytiee.modules.video.schemas import MediaAsset, OutputConfig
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
    custom_style_prompt: str | None = Field(default=None, max_length=400)
    aspect_ratio: AspectRatio = AspectRatio.PORTRAIT_9_16
    character_id: str = Field(default="kay_explainer", min_length=2, max_length=64)
    secondary_character_id: str | None = Field(default=None, max_length=64)
    voice_profile_id: str | None = Field(default="vi_energetic_kore", max_length=64)
    product_id: str | None = Field(default=None, max_length=64)
    target_duration_seconds: float | None = Field(default=30.0, ge=10.0, le=600.0)
    style_profile_id: str | None = Field(default=None, max_length=64)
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
    hook_banner: str | None = Field(default=None, max_length=120)
    use_live_gemini: bool = False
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
        updates: dict[str, object] = {}
        if secret is not None:
            updates["gemini_api_key"] = secret
        else:
            updates["gemini_api_key"] = None
        if models.get("text"):
            updates["gemini_model"] = models["text"]
        if models.get("image"):
            updates["gemini_image_model"] = models["image"]
        if models.get("video"):
            updates["gemini_video_model"] = models["video"]
        if models.get("tts"):
            updates["gemini_tts_model"] = models["tts"]
        return config.model_copy(update=updates)

    @app.middleware("http")
    async def local_only(request: Request, call_next):
        # This dashboard is deliberately local-only. Do not expose it on a LAN interface.
        host = request.headers.get("host", "").split(":", 1)[0].strip("[]").lower()
        if host not in {"127.0.0.1", "localhost", "testserver"}:
            raise HTTPException(status_code=403, detail="Local dashboard only")
        origin = request.headers.get("origin")
        if origin and not any(
            origin.startswith(prefix) for prefix in ("http://127.0.0.1:", "http://localhost:")
        ):
            raise HTTPException(status_code=403, detail="Cross-origin requests are not allowed")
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
        """Explicit user-triggered Gemini API key + model check (lightweight metadata GET)."""
        eff = effective_config()
        try:
            result = check_gemini_connection(
                api_key=eff.gemini_api_key,
                model=eff.gemini_model,
                base_url=eff.gemini_api_base_url,
                timeout_seconds=min(eff.ai_timeout_seconds, 15.0),
                get_transport=app.state.gemini_get_transport,
            )
            payload = asdict(result)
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

    @app.delete("/api/projects/{package_id}")
    def delete_project(package_id: str):
        path = package_path(package_id)
        if not path.is_file():
            raise HTTPException(status_code=404, detail="Content package not found")
        path.unlink()
        store.delete_reviews(entity_type="project", entity_id=package_id)
        return {"deleted": True, "id": package_id}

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

    @app.get("/api/characters")
    def list_characters():
        items = character_library.list_characters()
        return {
            "items": [
                {
                    **c.model_dump(mode="json"),
                    "sheet_svg_url": f"/api/characters/{c.id}/sheet.svg",
                }
                for c in items
            ],
            "count": len(items),
        }

    @app.get("/api/characters/{character_id}")
    def get_character(character_id: str):
        try:
            char = character_library.get(character_id)
        except KaytieeError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if char is None:
            raise HTTPException(status_code=404, detail="Character not found")
        return {
            **char.model_dump(mode="json"),
            "sheet_svg_url": f"/api/characters/{char.id}/sheet.svg",
        }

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
            **saved.model_dump(mode="json"),
            "sheet_svg_url": f"/api/characters/{saved.id}/sheet.svg",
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
            sb = generate_storyboard(
                topic=body.topic,
                video_style=body.video_style,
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
                style_profile_instructions=style_prof.compile_prompt_block()
                if style_prof
                else None,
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
            target_w, target_h = sb.aspect_ratio.dimensions()
            OutputConfig(width=target_w, height=target_h, fps=body.fps, encoder=body.encoder)
        except (KaytieeError, ValidationError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        output = (
            config.exports_dir / f"anim_{sb.video_style.value}_{sb.id[:8]}_{uuid4().hex[:6]}.mp4"
        )
        job_id = uuid4().hex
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
                "voice_profile_id": body.voice_profile_id or sb.voice_profile_id,
                "render_mode": body.render_mode.value,
                "hook_banner": body.hook_banner,
                "use_live_gemini": body.use_live_gemini,
                "encoder": body.encoder.value,
                "fps": body.fps,
            },
        )
        worker.notify()
        return {
            "id": job_id,
            "status": "queued",
            "stage": "queued",
            "render_mode": body.render_mode.value,
            "output_path": str(output),
        }

    @app.get("/api/backgrounds")
    def list_local_backgrounds():
        config.ensure_directories()
        bg_dir = config.backgrounds_dir
        suffixes = {".png", ".jpg", ".jpeg", ".webp"}
        files = sorted(
            p.name for p in bg_dir.iterdir() if p.is_file() and p.suffix.lower() in suffixes
        )
        return {"directory": str(bg_dir), "items": files, "count": len(files)}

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
        return {
            **saved.model_dump(mode="json"),
            "sheet_svg_url": f"/api/characters/{saved.id}/sheet.svg",
        }

    @app.put("/api/characters/{character_id}")
    def revise_character(character_id: str, body: CharacterReviseRequest):
        try:
            updates = body.model_dump(exclude_none=True)
            note = str(updates.pop("note", "Edited in Character Studio"))
            revised, _ = character_library.revise(character_id, updates, note=note)
        except (ValidationError, KaytieeError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {
            **revised.model_dump(mode="json"),
            "sheet_svg_url": f"/api/characters/{revised.id}/sheet.svg",
        }

    @app.post("/api/characters/{character_id}/duplicate", status_code=201)
    def duplicate_character(character_id: str):
        try:
            cloned, _ = character_library.duplicate(character_id)
        except KaytieeError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {
            **cloned.model_dump(mode="json"),
            "sheet_svg_url": f"/api/characters/{cloned.id}/sheet.svg",
        }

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
        updates = body.model_dump(exclude_none=True)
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
        preview_wav = config.temp_dir / f"preview_{uuid4().hex[:10]}.wav"
        try:
            if profile.provider == "gemini_tts":
                provider = GeminiTTSProvider(
                    api_key=eff.gemini_api_key,
                    model=profile.model or eff.gemini_tts_model,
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
                model=profile.model or eff.gemini_tts_model,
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
        try:
            status = credentials.save_secret(provider_id, body.api_key.get_secret_value())
        except CredentialStorageError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {
            "provider_id": provider_id,
            "configured": status.configured,
            "source": status.source,
            "masked_hint": status.masked_hint,
            "storage_backend": credentials.backend_name,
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
        if provider_id != "gemini":
            raise HTTPException(
                status_code=400,
                detail=f"Provider '{provider_id}' does not support remote model discovery.",
            )
        eff = effective_config()
        try:
            discovered = list_gemini_models(
                api_key=eff.gemini_api_key,
                base_url=eff.gemini_api_base_url,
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

    return app
