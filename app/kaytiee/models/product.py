"""Product research data. Every fact carries its provenance so nothing is presented as
verified unless a source backs it, and missing data is explicit rather than invented."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from uuid import uuid4

from pydantic import BaseModel, Field, HttpUrl, model_validator

from kaytiee.models.common import MARKET_DEFAULTS, Market


class InformationStatus(StrEnum):
    VERIFIED = "verified"  # confirmed by a recorded source
    AI_ANALYSIS = "ai_analysis"  # produced by an AI model; needs review
    INFERENCE = "inference"  # reasoned from other facts, not directly stated
    UNVERIFIED = "unverified"  # claimed somewhere, not confirmed
    UNAVAILABLE = "unavailable"  # data could not be obtained; value must be empty


class ProductFact(BaseModel):
    """One piece of product information, e.g. field='price', value='499000'."""

    field: str = Field(min_length=1, max_length=100)
    value: str | None = Field(default=None, max_length=5000)
    status: InformationStatus
    source_url: HttpUrl | None = None
    evidence: str | None = Field(default=None, max_length=1000)
    note: str | None = Field(default=None, max_length=1000)

    @model_validator(mode="after")
    def _check_provenance(self) -> ProductFact:
        if self.status is InformationStatus.UNAVAILABLE and self.value is not None:
            raise ValueError("UNAVAILABLE facts must not carry a value")
        if self.status is not InformationStatus.UNAVAILABLE and not self.value:
            raise ValueError(f"{self.status} facts require a value")
        if self.status is InformationStatus.VERIFIED and self.source_url is None:
            raise ValueError("VERIFIED facts require a source_url")
        return self


class Product(BaseModel):
    id: str = Field(default_factory=lambda: uuid4().hex)
    name: str = Field(min_length=1, max_length=300)
    url: HttpUrl | None = None
    niche: str = Field(min_length=1, max_length=100)
    market: Market
    currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    facts: list[ProductFact] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    @model_validator(mode="after")
    def _default_currency(self) -> Product:
        if self.currency is None:
            self.currency = MARKET_DEFAULTS[self.market][1]
        return self

    def facts_with_status(self, status: InformationStatus) -> list[ProductFact]:
        return [f for f in self.facts if f.status is status]
