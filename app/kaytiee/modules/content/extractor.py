"""Safe, stdlib-only product page extractor for `product_url` provenance.

Fetches static HTML from a user-supplied `product_url` (with SSRF protection, size cap, and
timeout), extracts structured metadata (JSON-LD Product, OpenGraph, meta tags) and a clean
visible text excerpt, and attaches explicit `source_url` + `evidence` to every extracted fact.

When a page cannot be fetched (blocked by anti-bot, timeout, non-HTML, JS-only shell, or
network error), extraction never fabricates data: it returns `status="failed"` with a clear
`error_reason` so downstream prompts and human reviewers see the exact limitation.
"""

from __future__ import annotations

import ipaddress
import json
import re
import socket
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from html.parser import HTMLParser
from typing import Any

from pydantic import HttpUrl, TypeAdapter, ValidationError

from kaytiee.core.logging import get_logger
from kaytiee.models.product import InformationStatus, ProductFact
from kaytiee.modules.content.schemas import ProductSourceExtraction

log = get_logger("content.extractor")

_MAX_RESPONSE_BYTES = 1_500_000
_MAX_EXCERPT_CHARS = 3000
_MIN_USEFUL_TEXT_CHARS = 120
_MAX_REDIRECTS = 5
_ALLOWED_PORTS = frozenset({80, 443, None})
_DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/134.0.0.0 Safari/537.36"
)
_IGNORED_TAGS = frozenset({"script", "style", "noscript", "svg", "nav", "footer", "iframe"})
_WHITESPACE_RE = re.compile(r"\s+")
_HTTP_URL_ADAPTER = TypeAdapter(HttpUrl)


@dataclass(frozen=True)
class FetchedPage:
    """Raw HTTP page response returned by the injectable URL fetcher."""

    status_code: int
    final_url: str
    content_type: str
    body: str


PageFetcher = Callable[[str, float], FetchedPage]


def _is_blocked_ip(ip_str: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip_str)
    except ValueError:
        return True
    return (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
    )


def _validate_public_url(url: str, *, require_https: bool = False) -> str | None:
    """Return an error reason if `url` is not a safe public HTTP(S) URL, else None."""
    parsed = urllib.parse.urlparse(url)
    scheme = parsed.scheme.lower()
    if scheme not in {"http", "https"}:
        return f"URL không hỗ trợ giao thức '{parsed.scheme}' (chỉ hỗ trợ http/https)."
    if require_https and scheme != "https":
        return "Từ chối hạ cấp HTTPS xuống HTTP trong quá trình chuyển hướng (HTTPS downgrade)."
    host = (parsed.hostname or "").strip().lower()
    if not host:
        return "URL sản phẩm không có tên miền hợp lệ."
    if host in {"localhost", "127.0.0.1", "::1"} or host.endswith(".local"):
        return "Từ chối truy xuất địa chỉ nội bộ/localhost vì lý do bảo mật."
    if parsed.port not in _ALLOWED_PORTS:
        return f"Từ chối cổng mạng không tiêu chuẩn ({parsed.port}) vì lý do bảo mật."
    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if scheme == "https" else 80))
    except socket.gaierror as exc:
        return f"Không phân giải được tên miền '{host}': {exc}"
    except OSError as exc:
        return f"Lỗi mạng khi kiểm tra tên miền '{host}': {exc}"

    for info in infos:
        ip_str = str(info[4][0])
        if _is_blocked_ip(ip_str):
            return f"Từ chối truy xuất địa chỉ IP nội bộ ({host}) vì lý do bảo mật."
    return None


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Validates every redirect hop against SSRF, private IPs, unsafe ports, and HTTPS downgrade."""

    def __init__(self, initial_scheme: str) -> None:
        super().__init__()
        self._initial_https = initial_scheme.lower() == "https"
        self._hops = 0

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        self._hops += 1
        if self._hops > _MAX_REDIRECTS:
            raise urllib.error.URLError(f"Vượt quá giới hạn chuyển hướng ({_MAX_REDIRECTS}).")
        err = _validate_public_url(newurl, require_https=self._initial_https)
        if err is not None:
            raise urllib.error.URLError(err)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _default_page_fetcher(url: str, timeout_seconds: float) -> FetchedPage:
    initial_scheme = urllib.parse.urlparse(url).scheme
    opener = urllib.request.build_opener(_SafeRedirectHandler(initial_scheme))
    req = urllib.request.Request(  # noqa: S310
        url,
        headers={
            "User-Agent": _DEFAULT_USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "vi-VN,vi;q=0.9,en-US;q=0.8,en;q=0.7",
        },
        method="GET",
    )
    try:
        with opener.open(req, timeout=timeout_seconds) as resp:
            raw = resp.read(_MAX_RESPONSE_BYTES + 1)
            if len(raw) > _MAX_RESPONSE_BYTES:
                raw = raw[:_MAX_RESPONSE_BYTES]
            content_type = str(resp.headers.get("Content-Type", ""))
            charset = resp.headers.get_content_charset() or "utf-8"
            try:
                body = raw.decode(charset, errors="replace")
            except LookupError:
                body = raw.decode("utf-8", errors="replace")
            return FetchedPage(
                status_code=int(resp.status),
                final_url=str(resp.geturl() or url),
                content_type=content_type,
                body=body,
            )
    except urllib.error.HTTPError as exc:
        return FetchedPage(
            status_code=int(exc.code),
            final_url=str(exc.geturl() or url),
            content_type=str(exc.headers.get("Content-Type", "")) if exc.headers else "",
            body="",
        )


class _ProductHTMLParser(HTMLParser):
    """Lightweight stdlib HTML parser collecting title, meta tags, JSON-LD, and visible text."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title_parts: list[str] = []
        self.meta: dict[str, str] = {}
        self.canonical_url: str | None = None
        self.json_ld_blocks: list[str] = []
        self.text_parts: list[str] = []
        self._in_title = False
        self._in_json_ld = False
        self._json_ld_buf: list[str] = []
        self._ignored_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        attr_map = {k.lower(): (v or "").strip() for k, v in attrs}
        if t == "title":
            self._in_title = True
        elif t == "link":
            rel = attr_map.get("rel", "").lower()
            href = attr_map.get("href", "")
            if "canonical" in rel and href and not self.canonical_url:
                self.canonical_url = href
        elif t == "meta":
            key = (attr_map.get("property") or attr_map.get("name") or "").lower()
            content = attr_map.get("content", "")
            if key and content and key not in self.meta:
                self.meta[key] = content
        elif t == "script":
            script_type = attr_map.get("type", "").lower()
            if "ld+json" in script_type:
                self._in_json_ld = True
                self._json_ld_buf = []
            self._ignored_depth += 1
        elif t in _IGNORED_TAGS:
            self._ignored_depth += 1

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t == "title":
            self._in_title = False
        elif t == "script":
            if self._in_json_ld:
                block = "".join(self._json_ld_buf).strip()
                if block:
                    self.json_ld_blocks.append(block)
                self._in_json_ld = False
                self._json_ld_buf = []
            if self._ignored_depth > 0:
                self._ignored_depth -= 1
        elif t in _IGNORED_TAGS and self._ignored_depth > 0:
            self._ignored_depth -= 1

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title_parts.append(data)
        elif self._in_json_ld:
            self._json_ld_buf.append(data)
        elif self._ignored_depth == 0:
            cleaned = _WHITESPACE_RE.sub(" ", data).strip()
            if cleaned:
                self.text_parts.append(cleaned)


def _clean_text(value: Any, limit: int = 800) -> str:
    text = _WHITESPACE_RE.sub(" ", str(value or "")).strip()
    return text[:limit]


def _find_json_ld_products(node: Any) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    if isinstance(node, list):
        for item in node:
            found.extend(_find_json_ld_products(item))
    elif isinstance(node, dict):
        raw_type = node.get("@type")
        types = [raw_type] if isinstance(raw_type, str) else list(raw_type or [])
        lower_types = {str(t).lower() for t in types}
        if "product" in lower_types or "productgroup" in lower_types:
            found.append(node)
        if "@graph" in node:
            found.extend(_find_json_ld_products(node["@graph"]))
    return found


def _extract_facts_from_json_ld(blocks: list[str], source_url: HttpUrl) -> dict[str, ProductFact]:
    facts: dict[str, ProductFact] = {}
    products: list[dict[str, Any]] = []
    for raw_block in blocks:
        try:
            parsed = json.loads(raw_block)
        except json.JSONDecodeError:
            continue
        products.extend(_find_json_ld_products(parsed))

    for product in products:
        # Brand
        brand_raw = product.get("brand")
        brand_name = (
            brand_raw.get("name")
            if isinstance(brand_raw, dict)
            else brand_raw
            if isinstance(brand_raw, str)
            else None
        )
        if brand_name and "brand" not in facts:
            val = _clean_text(brand_name, 200)
            if val:
                facts["brand"] = ProductFact(
                    field="brand",
                    value=val,
                    status=InformationStatus.VERIFIED,
                    source_url=source_url,
                    evidence=f"JSON-LD Product.brand: {val}",
                )

        # Price & availability from offers
        offers_raw = product.get("offers")
        offer_list = (
            offers_raw
            if isinstance(offers_raw, list)
            else [offers_raw]
            if isinstance(offers_raw, dict)
            else []
        )
        for offer in offer_list:
            if not isinstance(offer, dict):
                continue
            price = offer.get("price") or offer.get("lowPrice")
            currency = _clean_text(offer.get("priceCurrency", ""), 20)
            if price is not None and str(price).strip() and "price" not in facts:
                high_price = offer.get("highPrice")
                if (
                    high_price is not None
                    and str(high_price).strip()
                    and str(high_price) != str(price)
                ):
                    price_str = f"{price} - {high_price} {currency}".strip()
                else:
                    price_str = f"{price} {currency}".strip()
                facts["price"] = ProductFact(
                    field="price",
                    value=_clean_text(price_str, 200),
                    status=InformationStatus.VERIFIED,
                    source_url=source_url,
                    evidence=f"JSON-LD Product.offers: price={price_str}",
                )
            availability = offer.get("availability")
            if (
                isinstance(availability, str)
                and availability.strip()
                and "availability" not in facts
            ):
                avail_clean = availability.rsplit("/", 1)[-1]
                facts["availability"] = ProductFact(
                    field="availability",
                    value=_clean_text(avail_clean, 100),
                    status=InformationStatus.VERIFIED,
                    source_url=source_url,
                    evidence=f"JSON-LD Product.offers.availability: {availability}",
                )

        # Aggregate rating / reviews
        rating = product.get("aggregateRating")
        if isinstance(rating, dict) and "customer_reviews" not in facts:
            rating_val = rating.get("ratingValue")
            best = rating.get("bestRating", 5)
            count = rating.get("reviewCount") or rating.get("ratingCount")
            if rating_val is not None:
                parts = [f"{rating_val}/{best}"]
                if count is not None:
                    parts.append(f"({count} reviews/ratings)")
                val = " ".join(parts)
                facts["customer_reviews"] = ProductFact(
                    field="customer_reviews",
                    value=_clean_text(val, 200),
                    status=InformationStatus.VERIFIED,
                    source_url=source_url,
                    evidence=f"JSON-LD Product.aggregateRating: {val}",
                )

        # Specifications from additionalProperty / sku / material / color / weight
        spec_parts: list[str] = []
        for attr_key in ("sku", "mpn", "model", "color", "material", "weight"):
            attr_val = product.get(attr_key)
            if isinstance(attr_val, dict):
                attr_val = attr_val.get("value") or attr_val.get("name")
            if attr_val is not None and str(attr_val).strip():
                spec_parts.append(f"{attr_key}: {_clean_text(attr_val, 120)}")
        add_props = product.get("additionalProperty")
        if isinstance(add_props, list):
            for prop in add_props[:12]:
                if isinstance(prop, dict) and prop.get("name") and prop.get("value") is not None:
                    spec_parts.append(
                        f"{_clean_text(prop['name'], 80)}: {_clean_text(prop['value'], 120)}"
                    )
        if spec_parts and "specifications" not in facts:
            joined = "; ".join(spec_parts)
            facts["specifications"] = ProductFact(
                field="specifications",
                value=_clean_text(joined, 1500),
                status=InformationStatus.VERIFIED,
                source_url=source_url,
                evidence=f"JSON-LD Product specs: {_clean_text(joined, 400)}",
            )

        # Warranty
        warranty = product.get("warranty")
        if warranty and "warranty" not in facts:
            w_val = (
                warranty.get("description") or warranty.get("durationOfWarranty")
                if isinstance(warranty, dict)
                else warranty
            )
            if w_val:
                cleaned_w = _clean_text(w_val, 300)
                facts["warranty"] = ProductFact(
                    field="warranty",
                    value=cleaned_w,
                    status=InformationStatus.VERIFIED,
                    source_url=source_url,
                    evidence=f"JSON-LD Product.warranty: {cleaned_w}",
                )

        # Description
        desc = product.get("description")
        if isinstance(desc, str) and desc.strip() and "product_description" not in facts:
            cleaned_desc = _clean_text(desc, 800)
            facts["product_description"] = ProductFact(
                field="product_description",
                value=cleaned_desc,
                status=InformationStatus.VERIFIED,
                source_url=source_url,
                evidence=f"JSON-LD Product.description: {_clean_text(cleaned_desc, 300)}",
            )

    return facts


def _extract_facts_from_meta(
    meta: dict[str, str], source_url: HttpUrl, existing: dict[str, ProductFact]
) -> dict[str, ProductFact]:
    facts = dict(existing)
    if "price" not in facts:
        amount = meta.get("product:price:amount") or meta.get("og:price:amount")
        currency = meta.get("product:price:currency") or meta.get("og:price:currency") or ""
        if amount:
            price_str = _clean_text(f"{amount} {currency}", 200)
            facts["price"] = ProductFact(
                field="price",
                value=price_str,
                status=InformationStatus.VERIFIED,
                source_url=source_url,
                evidence=f"Meta tag product:price:amount={amount} {currency}".strip(),
            )
    if "brand" not in facts:
        brand = meta.get("product:brand") or meta.get("og:brand")
        if brand:
            cleaned_brand = _clean_text(brand, 200)
            facts["brand"] = ProductFact(
                field="brand",
                value=cleaned_brand,
                status=InformationStatus.VERIFIED,
                source_url=source_url,
                evidence=f"Meta tag product:brand: {cleaned_brand}",
            )
    if "product_description" not in facts:
        desc = meta.get("og:description") or meta.get("description")
        if desc and len(desc.strip()) >= 20:
            cleaned_desc = _clean_text(desc, 800)
            facts["product_description"] = ProductFact(
                field="product_description",
                value=cleaned_desc,
                status=InformationStatus.VERIFIED,
                source_url=source_url,
                evidence=f"Meta description: {_clean_text(cleaned_desc, 300)}",
            )
    return facts


def extract_product_page(
    product_url: HttpUrl | str | None,
    *,
    timeout_seconds: float = 12.0,
    fetcher: PageFetcher | None = None,
) -> ProductSourceExtraction:
    """Fetch `product_url` and extract verifiable product facts + bounded text excerpt.

    Never raises for network, HTTP, DNS, or parsing failures; instead returns a structured
    `ProductSourceExtraction` with `status="failed"` and an explicit `error_reason`.
    """
    if product_url is None or not str(product_url).strip():
        return ProductSourceExtraction(status="not_provided")

    url_str = str(product_url).strip()
    now = datetime.now(UTC)

    # Validate public URL only when using the real network fetcher (tests may inject mock fetcher).
    if fetcher is None:
        url_error = _validate_public_url(url_str)
        if url_error is not None:
            log.info("product_url extraction blocked", extra={"reason": url_error})
            return ProductSourceExtraction(
                url=url_str,
                status="failed",
                fetched_at=now,
                error_reason=url_error,
            )

    active_fetcher = fetcher or _default_page_fetcher
    try:
        page = active_fetcher(url_str, timeout_seconds)
    except TimeoutError:
        return ProductSourceExtraction(
            url=url_str,
            status="failed",
            fetched_at=now,
            error_reason=(
                f"Không truy xuất được trang sản phẩm do quá thời gian chờ ({timeout_seconds:g}s)."
            ),
        )
    except (urllib.error.URLError, OSError) as exc:
        return ProductSourceExtraction(
            url=url_str,
            status="failed",
            fetched_at=now,
            error_reason=f"Không truy xuất được trang sản phẩm (lỗi kết nối): {exc}",
        )

    if page.status_code in (401, 403, 429):
        return ProductSourceExtraction(
            url=url_str,
            status="failed",
            fetched_at=now,
            http_status=page.status_code,
            final_url=page.final_url,
            error_reason=(
                f"Không truy xuất được trang sản phẩm (HTTP {page.status_code} — "
                "trang chặn truy cập tự động hoặc yêu cầu xác thực/anti-bot)."
            ),
        )
    if page.status_code < 200 or page.status_code >= 300:
        return ProductSourceExtraction(
            url=url_str,
            status="failed",
            fetched_at=now,
            http_status=page.status_code,
            final_url=page.final_url,
            error_reason=f"Không truy xuất được trang sản phẩm (HTTP {page.status_code}).",
        )

    ct_lower = page.content_type.lower()
    if ct_lower and not any(tok in ct_lower for tok in ("html", "xml", "text/plain")):
        return ProductSourceExtraction(
            url=url_str,
            status="failed",
            fetched_at=now,
            http_status=page.status_code,
            final_url=page.final_url,
            error_reason=f"Trang trả về định dạng không phải HTML ({page.content_type[:80]}).",
        )

    try:
        validated_final_url = _HTTP_URL_ADAPTER.validate_python(page.final_url or url_str)
    except ValidationError:
        validated_final_url = _HTTP_URL_ADAPTER.validate_python(url_str)

    parser = _ProductHTMLParser()
    parser.feed(page.body)
    parser.close()

    page_title = _clean_text(" ".join(parser.title_parts) or parser.meta.get("og:title", ""), 300)
    visible_text = _clean_text(" ".join(parser.text_parts), _MAX_EXCERPT_CHARS)

    facts_map = _extract_facts_from_json_ld(parser.json_ld_blocks, validated_final_url)
    meta_facts_only = _extract_facts_from_meta(parser.meta, validated_final_url, {})
    conflicts: list[dict[str, str]] = []
    for k, m_fact in meta_facts_only.items():
        if (
            k in facts_map
            and facts_map[k].value
            and m_fact.value
            and facts_map[k].value.strip().lower() != m_fact.value.strip().lower()
        ):
            conflicts.append(
                {
                    "field": k,
                    "json_ld_value": facts_map[k].value or "",
                    "meta_value": m_fact.value or "",
                }
            )
    facts_map = _extract_facts_from_meta(parser.meta, validated_final_url, facts_map)

    # Collect validated image URLs from OG / Twitter / JSON-LD
    images: list[str] = []
    for key in ("og:image", "twitter:image", "twitter:image:src"):
        img_url = parser.meta.get(key)
        if img_url and img_url.startswith(("https://", "http://")) and img_url not in images:
            images.append(img_url)
    for raw_block in parser.json_ld_blocks:
        try:
            parsed_ld = json.loads(raw_block)
        except json.JSONDecodeError:
            continue
        for prod in _find_json_ld_products(parsed_ld):
            raw_img = prod.get("image")
            candidates = (
                [raw_img]
                if isinstance(raw_img, str)
                else list(raw_img or [])
                if isinstance(raw_img, list)
                else []
            )
            for cand in candidates:
                c_url = (
                    cand.get("url")
                    if isinstance(cand, dict)
                    else cand
                    if isinstance(cand, str)
                    else None
                )
                if c_url and c_url.startswith(("https://", "http://")) and c_url not in images:
                    images.append(c_url)
                    if len(images) >= 8:
                        break

    merchant = (
        parser.meta.get("og:site_name") or urllib.parse.urlparse(str(validated_final_url)).hostname
    )
    canonical = (
        parser.canonical_url
        if (parser.canonical_url and parser.canonical_url.startswith(("https://", "http://")))
        else None
    )
    extracted_facts = list(facts_map.values())

    if not extracted_facts and len(visible_text) < _MIN_USEFUL_TEXT_CHARS:
        return ProductSourceExtraction(
            url=url_str,
            status="failed",
            fetched_at=now,
            http_status=page.status_code,
            final_url=str(validated_final_url),
            page_title=page_title or None,
            extracted_facts=[],
            raw_excerpt=visible_text or None,
            error_reason=(
                "Trang sản phẩm không trả về dữ liệu HTML tĩnh đủ để trích xuất "
                "(có thể trang render hoàn toàn bằng JavaScript hoặc có lớp chặn bot)."
            ),
        )

    status = "extracted" if extracted_facts else "partial"
    error_reason = (
        None
        if extracted_facts
        else "Đã tải được trang nhưng không thấy metadata sản phẩm có cấu trúc (JSON-LD/meta); "
        "chỉ có đoạn văn bản tham khảo cần người duyệt kiểm chứng."
    )
    log.info(
        "product_url extraction complete",
        extra={
            "status": status,
            "http_status": page.status_code,
            "extracted_facts": len(extracted_facts),
        },
    )
    return ProductSourceExtraction(
        url=url_str,
        status=status,
        fetched_at=now,
        http_status=page.status_code,
        final_url=str(validated_final_url),
        canonical_url=canonical,
        page_title=page_title or None,
        merchant=merchant,
        images=images[:8],
        conflicts=conflicts,
        extracted_facts=extracted_facts,
        raw_excerpt=visible_text or None,
        error_reason=error_reason,
    )
