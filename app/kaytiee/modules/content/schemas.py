"""Structured domain/application schemas for the AI Content Engine."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, Field, HttpUrl, field_validator, model_validator

from kaytiee.models.common import Market, Platform
from kaytiee.models.content import ContentProject
from kaytiee.models.product import InformationStatus, ProductFact


class ContentLanguage(StrEnum):
    VI = "vi"
    EN = "en"


ALL_PLATFORMS: tuple[Platform, ...] = (
    Platform.TIKTOK,
    Platform.FACEBOOK,
    Platform.YOUTUBE_SHORTS,
    Platform.THREADS,
)


class ProductInput(BaseModel):
    """User-supplied product information entering the AI Content Engine."""

    product_name: str = Field(min_length=1, max_length=300)
    product_url: HttpUrl | None = None
    niche: str = Field(default="technology", min_length=1, max_length=100)
    market: Market = Market.VN
    language: ContentLanguage = ContentLanguage.VI
    provided_facts: list[ProductFact] = Field(default_factory=list)
    notes: str | None = Field(default=None, max_length=4000)
    platforms: list[Platform] = Field(default_factory=lambda: list(ALL_PLATFORMS), min_length=1)

    @field_validator("platforms")
    @classmethod
    def _deduplicate_platforms(cls, value: list[Platform]) -> list[Platform]:
        seen: list[Platform] = []
        for item in value:
            if item not in seen:
                seen.append(item)
        return seen


class ProductResearchResult(BaseModel):
    """Structured product research separating verified facts from unverified/missing claims."""

    product_name: str = Field(min_length=1, max_length=300)
    summary: str = Field(min_length=1, max_length=3000)
    verified_facts: list[ProductFact] = Field(default_factory=list)
    unverified_claims: list[ProductFact] = Field(default_factory=list)
    target_audience: list[str] = Field(min_length=1)
    benefits: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_fact_buckets(self) -> ProductResearchResult:
        for fact in self.verified_facts:
            if fact.status is not InformationStatus.VERIFIED:
                raise ValueError(
                    f"verified_facts may only contain VERIFIED facts, got {fact.status}"
                )
        for fact in self.unverified_claims:
            if fact.status is InformationStatus.VERIFIED:
                raise ValueError("unverified_claims must not contain VERIFIED facts")
        return self


class VideoHook(BaseModel):
    angle: str = Field(min_length=1, max_length=80)
    text: str = Field(min_length=1, max_length=500)


class HookGenerationResult(BaseModel):
    hooks: list[VideoHook] = Field(min_length=1)


class VideoScript(BaseModel):
    intro: str = Field(min_length=1, max_length=1000)
    body_points: list[str] = Field(min_length=1)
    limitations_note: str = Field(min_length=1, max_length=1000)
    cta: str = Field(min_length=1, max_length=500)
    affiliate_disclosure: str = Field(min_length=1, max_length=1000)
    full_text: str = Field(min_length=1, max_length=10000)
    estimated_duration_seconds: int = Field(ge=5, le=180)


class PlatformCaption(BaseModel):
    platform: Platform
    title: str = Field(min_length=1, max_length=300)
    hook: str = Field(default="", max_length=500)
    script: str = Field(default="", max_length=4000)
    caption: str = Field(min_length=1, max_length=3000)
    hashtags: list[str] = Field(default_factory=list)
    cta: str = Field(min_length=1, max_length=500)
    affiliate_disclosure: str = Field(min_length=1, max_length=1000)


class CaptionGenerationResult(BaseModel):
    captions: list[PlatformCaption] = Field(min_length=1)


class ProductSourceExtraction(BaseModel):
    """Audit record of attempting to fetch and extract structured data from `product_url`."""

    url: str | None = None
    status: Literal["extracted", "partial", "failed", "not_provided"] = "not_provided"
    fetched_at: datetime | None = None
    http_status: int | None = None
    final_url: str | None = None
    canonical_url: str | None = None
    page_title: str | None = None
    merchant: str | None = None
    category: str | None = None
    sku: str | None = None
    images: list[str] = Field(default_factory=list)
    conflicts: list[dict[str, str]] = Field(default_factory=list)
    extracted_facts: list[ProductFact] = Field(default_factory=list)
    raw_excerpt: str | None = Field(default=None, max_length=4000)
    error_reason: str | None = Field(default=None, max_length=1000)


class AIUsageRecord(BaseModel):
    """Per-request audit telemetry (never stores credentials or sensitive payloads)."""

    provider: str
    model: str
    prompt_name: str
    prompt_version: str
    status: Literal["ok", "failed"]
    attempts: int = Field(ge=1)
    latency_ms: int = Field(ge=0)
    input_tokens: int | None = None
    output_tokens: int | None = None
    thought_tokens: int | None = None
    total_tokens: int | None = None
    interaction_id: str | None = None
    error_type: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class GenerationHistoryEntry(BaseModel):
    """One recorded step in the AI content generation lifecycle."""

    step: str = Field(min_length=1, max_length=80)
    provider: str
    model: str
    prompt_name: str | None = None
    prompt_version: str | None = None
    status: Literal["ok", "failed", "skipped"]
    attempts: int = Field(default=1, ge=0)
    latency_ms: int = Field(default=0, ge=0)
    input_tokens: int | None = None
    output_tokens: int | None = None
    thought_tokens: int | None = None
    total_tokens: int | None = None
    interaction_id: str | None = None
    note: str | None = Field(default=None, max_length=1000)
    at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class ContentPackage(BaseModel):
    """Complete structured affiliate content bundle awaiting human review before rendering/pub."""

    id: str = Field(default_factory=lambda: uuid4().hex)
    language: ContentLanguage
    market: Market
    provider: str | None = None
    model: str | None = None
    research: ProductResearchResult
    source_extraction: ProductSourceExtraction | None = None
    hooks: list[VideoHook] = Field(min_length=1)
    script: VideoScript
    cta: str = Field(min_length=1, max_length=500)
    affiliate_disclosure: str = Field(min_length=1, max_length=1000)
    captions: list[PlatformCaption] = Field(min_length=1)
    project: ContentProject
    usage: list[AIUsageRecord] = Field(default_factory=list)
    generation_history: list[GenerationHistoryEntry] = Field(default_factory=list)
    prompt_versions: dict[str, str] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    @property
    def resolved_provider(self) -> str:
        if self.provider:
            return self.provider
        return self.usage[0].provider if self.usage else "unknown"

    @property
    def resolved_model(self) -> str:
        if self.model:
            return self.model
        return self.usage[0].model if self.usage else "unknown"

    def caption_for(self, platform: Platform) -> PlatformCaption | None:
        return next((c for c in self.captions if c.platform is platform), None)
