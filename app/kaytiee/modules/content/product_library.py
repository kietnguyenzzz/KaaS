"""Persistent Product Library with URL ingestion, source evidence, and manual corrections."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from pydantic import BaseModel, Field, HttpUrl, ValidationError

from kaytiee.core.errors import VideoInputError
from kaytiee.core.paths import resolve_within, validate_filename
from kaytiee.models.common import Market
from kaytiee.models.product import InformationStatus, ProductFact
from kaytiee.modules.content.extractor import PageFetcher, extract_product_page
from kaytiee.modules.content.schemas import ProductSourceExtraction


class SavedProduct(BaseModel):
    """Reusable product record persisted in `<storage_root>/products/<id>.json`."""

    id: str = Field(default_factory=lambda: f"prod_{uuid4().hex[:10]}")
    name: str = Field(min_length=1, max_length=300)
    product_url: HttpUrl | None = None
    canonical_url: str | None = None
    merchant: str | None = None
    niche: str = Field(default="technology", min_length=1, max_length=100)
    market: Market = Market.VN
    description: str | None = Field(default=None, max_length=3000)
    images: list[str] = Field(default_factory=list, max_length=12)
    facts: list[ProductFact] = Field(default_factory=list)
    conflicts: list[dict[str, str]] = Field(default_factory=list)
    extraction: ProductSourceExtraction | None = None
    notes: str | None = Field(default=None, max_length=4000)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class ProductLibrary:
    """Manages reusable imported products and provenance inside `<storage_root>/products`."""

    def __init__(self, storage_root: Path) -> None:
        self._dir = (storage_root / "products").resolve()
        self._dir.mkdir(parents=True, exist_ok=True)

    def _path(self, product_id: str) -> Path:
        if not product_id or len(product_id) > 64:
            raise VideoInputError(f"Invalid product ID: {product_id!r}")
        filename = f"{product_id}.json"
        validate_filename(filename)
        return resolve_within(self._dir, filename)

    def list_products(self, limit: int = 100) -> list[SavedProduct]:
        items: list[SavedProduct] = []
        for path in sorted(self._dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)[
            :limit
        ]:
            try:
                items.append(SavedProduct.model_validate_json(path.read_text(encoding="utf-8")))
            except (OSError, ValidationError):
                continue
        return items

    def get(self, product_id: str) -> SavedProduct | None:
        path = self._path(product_id)
        if not path.is_file():
            return None
        return SavedProduct.model_validate_json(path.read_text(encoding="utf-8"))

    def save(self, product: SavedProduct) -> SavedProduct:
        updated = product.model_copy(update={"updated_at": datetime.now(UTC)})
        self._path(updated.id).write_text(updated.model_dump_json(indent=2), encoding="utf-8")
        return updated

    def delete(self, product_id: str) -> bool:
        path = self._path(product_id)
        if path.is_file():
            path.unlink()
            return True
        return False

    def import_from_url(
        self,
        *,
        product_url: HttpUrl | str,
        name: str | None = None,
        niche: str = "technology",
        market: Market = Market.VN,
        notes: str | None = None,
        fetcher: PageFetcher | None = None,
    ) -> SavedProduct:
        extraction = extract_product_page(product_url, fetcher=fetcher)
        derived_name = (
            (name or "").strip()
            or (extraction.page_title or "").strip()
            or str(product_url).split("/")[-1][:120]
            or "Imported Product"
        )
        desc_fact = next(
            (f.value for f in extraction.extracted_facts if f.field == "product_description"),
            None,
        )
        product = SavedProduct(
            name=derived_name[:300],
            product_url=product_url,  # type: ignore[arg-type]
            canonical_url=extraction.canonical_url,
            merchant=extraction.merchant,
            niche=niche,
            market=market,
            description=desc_fact,
            images=extraction.images,
            facts=list(extraction.extracted_facts),
            conflicts=list(extraction.conflicts),
            extraction=extraction,
            notes=notes,
        )
        return self.save(product)

    def re_extract(
        self, product_id: str, *, fetcher: PageFetcher | None = None
    ) -> SavedProduct | None:
        existing = self.get(product_id)
        if existing is None or existing.product_url is None:
            return None
        extraction = extract_product_page(existing.product_url, fetcher=fetcher)
        # Preserve user-supplied facts while refreshing extracted facts.
        user_facts = [
            f
            for f in existing.facts
            if f.note and "user" in f.note.lower() and f.status is InformationStatus.VERIFIED
        ]
        merged = list(extraction.extracted_facts) + user_facts
        updated = existing.model_copy(
            update={
                "canonical_url": extraction.canonical_url or existing.canonical_url,
                "merchant": extraction.merchant or existing.merchant,
                "images": extraction.images or existing.images,
                "facts": merged,
                "conflicts": list(extraction.conflicts),
                "extraction": extraction,
            }
        )
        return self.save(updated)
