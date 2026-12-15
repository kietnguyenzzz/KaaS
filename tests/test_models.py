import pytest
from pydantic import ValidationError

from kaytiee.models.common import Market, Platform
from kaytiee.models.content import ContentProject
from kaytiee.models.product import InformationStatus, Product, ProductFact

IS = InformationStatus


def test_verified_fact_requires_source():
    with pytest.raises(ValidationError):
        ProductFact(field="price", value="499000", status=IS.VERIFIED)
    fact = ProductFact(
        field="price", value="499000", status=IS.VERIFIED, source_url="https://example.com/p"
    )
    assert fact.status is IS.VERIFIED


def test_unavailable_fact_must_be_empty():
    with pytest.raises(ValidationError):
        ProductFact(field="rating", value="4.8", status=IS.UNAVAILABLE)
    assert ProductFact(field="rating", status=IS.UNAVAILABLE).value is None


@pytest.mark.parametrize("status", [IS.AI_ANALYSIS, IS.INFERENCE, IS.UNVERIFIED])
def test_non_unavailable_fact_requires_value(status):
    with pytest.raises(ValidationError):
        ProductFact(field="x", status=status)


@pytest.mark.parametrize(
    ("market", "currency"), [(Market.VN, "VND"), (Market.INTERNATIONAL, "USD")]
)
def test_product_default_currency(market, currency):
    assert Product(name="Mouse", niche="tech", market=market).currency == currency


def test_product_rejects_bad_input():
    with pytest.raises(ValidationError):
        Product(name="", niche="tech", market=Market.VN)
    with pytest.raises(ValidationError):
        Product(name="Mouse", niche="tech", market=Market.VN, currency="vnd")
    with pytest.raises(ValidationError):
        Product(name="Mouse", niche="tech", market=Market.VN, url="not-a-url")


def test_facts_with_status():
    p = Product(
        name="Mouse",
        niche="tech",
        market=Market.VN,
        facts=[
            ProductFact(field="price", status=IS.UNAVAILABLE),
            ProductFact(field="dpi", value="16000", status=IS.UNVERIFIED),
        ],
    )
    assert [f.field for f in p.facts_with_status(IS.UNAVAILABLE)] == ["price"]


def test_content_project_requires_platform():
    with pytest.raises(ValidationError):
        ContentProject(title="x", market=Market.VN, platforms=[])
    assert (
        ContentProject(title="x", market=Market.VN, platforms=[Platform.THREADS]).status == "draft"
    )
