from __future__ import annotations

import json

from kaytiee.models.product import InformationStatus
from kaytiee.modules.content.extractor import FetchedPage, extract_product_page


def test_extract_not_provided_returns_clean_status():
    res = extract_product_page(None)
    assert res.status == "not_provided"
    assert res.extracted_facts == []
    assert res.error_reason is None


def test_extract_blocks_localhost_ssrf():
    res = extract_product_page("http://127.0.0.1:8000/secret")
    assert res.status == "failed"
    assert res.extracted_facts == []
    assert res.error_reason is not None
    assert "nội bộ" in res.error_reason.lower() or "localhost" in res.error_reason.lower()


def test_extract_json_ld_product_with_source_and_evidence():
    json_ld = {
        "@context": "https://schema.org",
        "@type": "Product",
        "name": "Keychron K2 Pro",
        "brand": {"@type": "Brand", "name": "Keychron"},
        "description": "Wireless mechanical keyboard with QMK/VIA support.",
        "sku": "K2P-H1",
        "offers": {
            "@type": "Offer",
            "price": "2490000",
            "priceCurrency": "VND",
            "availability": "https://schema.org/InStock",
        },
        "aggregateRating": {
            "@type": "AggregateRating",
            "ratingValue": "4.8",
            "reviewCount": "142",
        },
        "additionalProperty": [
            {"@type": "PropertyValue", "name": "Switch", "value": "Gateron G Pro Brown"},
        ],
    }
    html = f"""
    <html>
      <head>
        <title>Keychron K2 Pro Official Store</title>
        <script type="application/ld+json">{json.dumps(json_ld)}</script>
      </head>
      <body><main><h1>Keychron K2 Pro</h1><p>Hot-swappable mechanical keyboard.</p></main></body>
    </html>
    """

    def fake_fetcher(url: str, timeout: float) -> FetchedPage:
        return FetchedPage(200, url, "text/html; charset=utf-8", html)

    res = extract_product_page("https://store.example.com/k2-pro", fetcher=fake_fetcher)
    assert res.status == "extracted"
    assert res.http_status == 200
    assert res.page_title == "Keychron K2 Pro Official Store"
    by_field = {f.field: f for f in res.extracted_facts}
    assert set(by_field) >= {"brand", "price", "availability", "customer_reviews", "specifications"}
    assert by_field["brand"].value == "Keychron"
    assert by_field["price"].value == "2490000 VND"
    assert "4.8/5" in (by_field["customer_reviews"].value or "")
    for fact in res.extracted_facts:
        assert fact.status is InformationStatus.VERIFIED
        assert str(fact.source_url) == "https://store.example.com/k2-pro"
        assert fact.evidence and len(fact.evidence) > 5


def test_extract_meta_tags_fallback():
    html = """
    <html>
      <head>
        <title>Demo Lamp</title>
        <meta property="product:brand" content="LumiTech">
        <meta property="product:price:amount" content="399000">
        <meta property="product:price:currency" content="VND">
        <meta property="og:description"
              content="LED desk lamp with adjustable color temperature for study desks.">
      </head>
      <body><p>LED desk lamp for home office.</p></body>
    </html>
    """

    res = extract_product_page(
        "https://shop.example.com/lamp",
        fetcher=lambda u, t: FetchedPage(200, u, "text/html", html),
    )
    assert res.status == "extracted"
    by_field = {f.field: f for f in res.extracted_facts}
    assert by_field["brand"].value == "LumiTech"
    assert by_field["price"].value == "399000 VND"
    assert by_field["price"].evidence is not None


def test_extract_reports_http_403_and_js_only_and_timeout_failures():
    blocked = extract_product_page(
        "https://protected.example.com/item",
        fetcher=lambda u, t: FetchedPage(403, u, "text/html", ""),
    )
    assert blocked.status == "failed"
    assert blocked.http_status == 403
    assert "403" in (blocked.error_reason or "")

    js_shell = extract_product_page(
        "https://spa.example.com/item",
        fetcher=lambda u, t: FetchedPage(
            200,
            u,
            "text/html",
            "<html><head><title>App</title></head><body><div id='root'></div></body></html>",
        ),
    )
    assert js_shell.status == "failed"
    assert "JavaScript" in (js_shell.error_reason or "")

    def raise_timeout(u: str, t: float) -> FetchedPage:
        raise TimeoutError("timed out")

    timed_out = extract_product_page("https://slow.example.com/item", fetcher=raise_timeout)
    assert timed_out.status == "failed"
    assert "thời gian chờ" in (timed_out.error_reason or "")
