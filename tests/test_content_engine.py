import json
import shutil
import subprocess
from pathlib import Path

import pytest
from pydantic import ValidationError

from kaytiee.cli import main as cli
from kaytiee.core.errors import AIResponseError, InvalidTransitionError, VideoInputError
from kaytiee.models.common import Market, Platform
from kaytiee.models.product import InformationStatus, ProductFact
from kaytiee.models.review import ReviewStatus
from kaytiee.modules.content.bridge import (
    build_render_job_from_package,
    load_content_package,
    review_content_package,
    save_content_package,
)
from kaytiee.modules.content.schemas import (
    ContentLanguage,
    ProductInput,
    ProductResearchResult,
)
from kaytiee.modules.content.service import generate_content_package, run_product_research
from kaytiee.modules.video.schemas import MediaAsset
from kaytiee.providers.ai.base import AIProvider, AIRequest, AIResponse
from kaytiee.providers.ai.mock import MockAIProvider


class HallucinatingAIProvider(AIProvider):
    """Test double that attempts to fabricate a 'verified' price not in user input."""

    @property
    def provider_name(self) -> str:
        return "hallucinating-mock"

    @property
    def model_name(self) -> str:
        return "bad-model"

    def generate_structured(self, request: AIRequest) -> AIResponse:
        payload = {
            "product_name": "Chuột Gaming Z",
            "summary": "Tóm tắt",
            "verified_facts": [
                {
                    "field": "price",
                    "value": "199000 VND",
                    "status": "verified",
                    "source_url": "https://hallucinated.example/price",
                }
            ],
            "unverified_claims": [],
            "target_audience": ["Gamers"],
            "benefits": ["Nhẹ"],
            "limitations": ["Cần kiểm chứng"],
        }
        return AIResponse(
            raw_text=json.dumps(payload),
            parsed_json=payload,
            provider=self.provider_name,
            model=self.model_name,
            attempts=1,
            latency_ms=1,
        )


class BrokenSchemaAIProvider(AIProvider):
    @property
    def provider_name(self) -> str:
        return "broken"

    @property
    def model_name(self) -> str:
        return "broken-1"

    def generate_structured(self, request: AIRequest) -> AIResponse:
        return AIResponse(
            raw_text="{}",
            parsed_json={"unexpected": True},
            provider="broken",
            model="broken-1",
            attempts=1,
            latency_ms=1,
        )


def test_research_schema_rejects_mismatched_fact_buckets():
    with pytest.raises(ValidationError):
        ProductResearchResult(
            product_name="X",
            summary="Y",
            verified_facts=[ProductFact(field="price", status=InformationStatus.UNAVAILABLE)],
            target_audience=["Everyone"],
        )
    with pytest.raises(ValidationError):
        ProductResearchResult(
            product_name="X",
            summary="Y",
            unverified_claims=[
                ProductFact(
                    field="price",
                    value="100",
                    status=InformationStatus.VERIFIED,
                    source_url="https://example.com/p",
                )
            ],
            target_audience=["Everyone"],
        )


def test_generate_content_package_vietnamese_full_flow():
    verified_fact = ProductFact(
        field="brand",
        value="Keychron",
        status=InformationStatus.VERIFIED,
        source_url="https://example.com/keychron",
    )
    inp = ProductInput(
        product_name="Bàn phím cơ Keychron K2",
        product_url="https://example.com/keychron",
        niche="technology",
        market=Market.VN,
        language=ContentLanguage.VI,
        provided_facts=[verified_fact],
        notes="Gọn nhẹ cho bàn làm việc nhỏ",
    )
    pkg = generate_content_package(inp, MockAIProvider())

    assert pkg.language is ContentLanguage.VI
    assert pkg.project.status is ReviewStatus.READY_FOR_REVIEW
    assert pkg.project.is_approved_for_publishing is False

    # Verified input preserved; missing commercial facts marked unavailable (not fabricated)
    assert [f.field for f in pkg.research.verified_facts] == ["brand"]
    unavailable_fields = {
        f.field for f in pkg.research.unverified_claims if f.status is InformationStatus.UNAVAILABLE
    }
    assert {"price", "specifications", "warranty", "customer_reviews"}.issubset(unavailable_fields)

    # Hooks, script, CTA, disclosure, and distinct captions for all 4 platforms
    assert len(pkg.hooks) >= 3
    assert pkg.cta == pkg.script.cta
    assert pkg.affiliate_disclosure == pkg.script.affiliate_disclosure
    assert len(pkg.captions) == 4
    caption_texts = {c.caption for c in pkg.captions}
    assert len(caption_texts) == 4  # platform-specific, not copy-pasted
    for platform in (
        Platform.TIKTOK,
        Platform.FACEBOOK,
        Platform.YOUTUBE_SHORTS,
        Platform.THREADS,
    ):
        assert pkg.caption_for(platform) is not None

    # Usage & prompt versions recorded
    assert len(pkg.usage) == 4
    assert set(pkg.prompt_versions) == {
        "product_research",
        "hook_generation",
        "script_generation",
        "caption_generation",
    }


def test_generate_content_package_english():
    inp = ProductInput(
        product_name="USB-C Docking Station",
        niche="tech accessories",
        market=Market.INTERNATIONAL,
        language=ContentLanguage.EN,
    )
    pkg = generate_content_package(inp, MockAIProvider())
    assert pkg.language is ContentLanguage.EN
    assert "Affiliate disclosure" in pkg.affiliate_disclosure
    assert pkg.project.status is ReviewStatus.READY_FOR_REVIEW


def test_ai_cannot_self_verify_fabricated_facts():
    inp = ProductInput(product_name="Chuột Gaming Z", language=ContentLanguage.VI)
    research, _ = run_product_research(inp, HallucinatingAIProvider())

    assert research.verified_facts == []
    downgraded = [f for f in research.unverified_claims if f.field == "price"]
    assert len(downgraded) == 1
    assert downgraded[0].status is InformationStatus.UNVERIFIED
    assert "Downgraded" in (downgraded[0].note or "")


def test_broken_schema_output_marks_project_failed_and_raises():
    inp = ProductInput(product_name="Test Product")
    with pytest.raises(AIResponseError, match="failed ProductResearchResult validation"):
        generate_content_package(inp, BrokenSchemaAIProvider())


def test_bridge_requires_human_approval_before_render_job(tmp_path: Path):
    pkg = generate_content_package(ProductInput(product_name="Đèn bàn LED"), MockAIProvider())
    assets = [MediaAsset(path=Path("assets/img.png"), duration=3.0)]
    out = Path("storage/exports/out.mp4")

    with pytest.raises(InvalidTransitionError, match="Human approval is required"):
        build_render_job_from_package(pkg, assets=assets, output_path=out, require_approved=True)

    # Human approves -> RenderJob created cleanly
    approved = review_content_package(
        pkg, target_status=ReviewStatus.APPROVED, reviewer_name="kaytiee", note="Đã kiểm tra nguồn"
    )
    job = build_render_job_from_package(
        approved, assets=assets, output_path=out, require_approved=True
    )
    assert job.product_name == "Đèn bàn LED"
    assert job.script_text == approved.script.full_text
    assert job.output.width == 1080 and job.output.height == 1920


def test_save_and_load_content_package_blocks_traversal(tmp_path: Path):
    pkg = generate_content_package(ProductInput(product_name="Hub USB-C"), MockAIProvider())
    saved = save_content_package(pkg, "storage/projects/hub.json", tmp_path)
    assert saved.is_file()
    loaded = load_content_package("storage/projects/hub.json", tmp_path)
    assert loaded.id == pkg.id

    with pytest.raises(VideoInputError):
        save_content_package(pkg, "../escape.json", tmp_path)
    with pytest.raises(VideoInputError):
        save_content_package(pkg, "storage/projects/hub.txt", tmp_path)


def test_cli_generate_review_flow(tmp_path: Path, capsys):
    pkg_rel = "storage/projects/demo_pkg.json"
    code = cli.main(
        [
            "generate",
            "--product-name",
            "Tai nghe Bluetooth ABC",
            "--niche",
            "technology",
            "--language",
            "vi",
            "--save",
            pkg_rel,
        ]
    )
    assert code == 0
    out = capsys.readouterr().out
    assert "ready_for_review" in out
    assert (tmp_path / pkg_rel).is_file()

    # Human approval via CLI
    code = cli.main(
        [
            "review",
            "--package",
            pkg_rel,
            "--action",
            "approve",
            "--reviewer",
            "owner",
            "--note",
            "OK",
            "--json",
        ]
    )
    assert code == 0
    reviewed = json.loads(capsys.readouterr().out)
    assert reviewed["project"]["status"] == "approved"


@pytest.mark.integration
@pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="FFmpeg/ffprobe not installed",
)
def test_end_to_end_generate_review_render_cli(tmp_path: Path, capsys):
    ffmpeg = shutil.which("ffmpeg")
    assert ffmpeg is not None
    img = tmp_path / "assets" / "product.png"
    img.parent.mkdir(parents=True)
    subprocess.run(
        [
            ffmpeg,
            "-hide_banner",
            "-y",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=#1e293b:s=1280x720:d=1",
            "-frames:v",
            "1",
            str(img),
        ],
        check=True,
    )

    pkg_rel = "storage/projects/e2e_pkg.json"
    assert cli.main(["generate", "--product-name", "Giá đỡ laptop nhôm", "--save", pkg_rel]) == 0
    capsys.readouterr()

    # Rendering unapproved package must be rejected
    assert (
        cli.main(
            [
                "render",
                "--package",
                pkg_rel,
                "--asset",
                str(img),
                "--asset-duration",
                "2",
                "--output",
                "storage/exports/e2e.mp4",
            ]
        )
        == 1
    )
    assert "Human approval is required" in capsys.readouterr().err

    # Approve -> render succeeds and produces valid 1080x1920 MP4
    assert (
        cli.main(
            [
                "review",
                "--package",
                pkg_rel,
                "--action",
                "approve",
                "--reviewer",
                "owner",
            ]
        )
        == 0
    )
    capsys.readouterr()

    assert (
        cli.main(
            [
                "render",
                "--package",
                pkg_rel,
                "--asset",
                str(img),
                "--asset-duration",
                "2",
                "--output",
                "storage/exports/e2e.mp4",
                "--json",
            ]
        )
        == 0
    )
    render_json = json.loads(capsys.readouterr().out)
    assert render_json["probe"]["width"] == 1080
    assert render_json["probe"]["height"] == 1920
    assert render_json["probe"]["video_codec"] == "h264"
    assert (tmp_path / "storage/exports/e2e.mp4").is_file()


def test_gemini_end_to_end_with_url_extraction_and_provenance():
    from pydantic import SecretStr

    from kaytiee.modules.content.schemas import ProductSourceExtraction
    from kaytiee.providers.ai.gemini import GeminiAIProvider, HttpResult

    extracted_fact = ProductFact(
        field="price",
        value="1890000 VND",
        status=InformationStatus.VERIFIED,
        source_url="https://store.example.com/k2",
        evidence="JSON-LD Product.offers: price=1890000 VND",
    )

    def fake_extractor(url):
        return ProductSourceExtraction(
            url=str(url),
            status="extracted",
            http_status=200,
            final_url=str(url),
            page_title="Keychron K2 Store",
            extracted_facts=[extracted_fact],
            raw_excerpt="Keychron K2 wireless mechanical keyboard.",
        )

    responses = [
        # 1. product_research (includes 1 valid extracted fact + 1 hallucinated verified fact)
        {
            "product_name": "Keychron K2",
            "summary": "Bàn phím cơ nhỏ gọn cho góc làm việc.",
            "verified_facts": [
                extracted_fact.model_dump(mode="json"),
                {
                    "field": "warranty",
                    "value": "24 tháng (AI tự suy luận)",
                    "status": "verified",
                    "source_url": "https://fake-ai.example/warranty",
                },
            ],
            "unverified_claims": [],
            "target_audience": ["Lập trình viên", "Nhân viên văn phòng"],
            "benefits": ["Gọn gàng cho bàn làm việc"],
            "limitations": [],
        },
        # 2. hook_generation
        {
            "hooks": [
                {"angle": "problem", "text": "Bàn làm việc nhỏ nên chọn bàn phím nào?"},
                {"angle": "fact", "text": "Xem nhanh thông tin có nguồn về Keychron K2."},
                {"angle": "checklist", "text": "3 điểm cần kiểm chứng trước khi mua Keychron K2."},
            ]
        },
        # 3. script_generation
        {
            "intro": "Bàn làm việc nhỏ nên chọn bàn phím nào?",
            "body_points": ["Giá tham khảo từ trang sản phẩm là 1890000 VND."],
            "limitations_note": (
                "Nội dung tổng hợp từ trang sản phẩm, không phải trải nghiệm trực tiếp."
            ),
            "cta": "Xem liên kết sản phẩm để tự kiểm tra thông số mới nhất.",
            "affiliate_disclosure": "Bài viết có chứa liên kết tiếp thị liên kết (affiliate link).",
            "full_text": "Bàn làm việc nhỏ nên chọn bàn phím nào?\nGiá tham khảo 1890000 VND.",
            "estimated_duration_seconds": 30,
        },
        # 4. caption_generation (platform-specific hook, script, cta, caption)
        {
            "captions": [
                {
                    "platform": "tiktok",
                    "title": "Keychron K2 — Gọn cho góc làm việc",
                    "hook": "Khoan mua bàn phím cơ trước khi xem 20 giây này!",
                    "script": "TikTok script ngắn gọn cho Keychron K2.",
                    "caption": "Tóm tắt nhanh Keychron K2 cho góc làm việc nhỏ.",
                    "hashtags": ["#keychron", "#tiktok"],
                    "cta": "Xem link ở bio để đối chiếu giá mới nhất.",
                    "affiliate_disclosure": "Có thể chứa affiliate link.",
                },
                {
                    "platform": "youtube_shorts",
                    "title": "Keychron K2 Checklist #Shorts",
                    "hook": "Keychron K2 có đáng để tìm hiểu? Xem nhanh 30 giây.",
                    "script": "YouTube Shorts script mạch lạc cho Keychron K2.",
                    "caption": "Phân tích ngắn gọn Keychron K2 kèm lưu ý kiểm chứng bảo hành.",
                    "hashtags": ["#Shorts", "#Keychron"],
                    "cta": "Xem link trong phần mô tả video.",
                    "affiliate_disclosure": "Có thể chứa affiliate link.",
                },
            ]
        },
    ]
    call_idx = 0

    def fake_gemini_transport(url, headers, body, timeout):
        nonlocal call_idx
        payload = responses[call_idx]
        call_idx += 1
        return HttpResult(
            200,
            json.dumps(
                {
                    "id": f"int_step_{call_idx}",
                    "status": "completed",
                    "usage": {
                        "total_input_tokens": 100,
                        "total_output_tokens": 50,
                        "total_tokens": 150,
                    },
                    "steps": [
                        {
                            "type": "model_output",
                            "content": [
                                {"type": "text", "text": json.dumps(payload, ensure_ascii=False)}
                            ],
                        }
                    ],
                }
            ),
        )

    provider = GeminiAIProvider(
        api_key=SecretStr("AIzaSyE2EGeminiUnitTestKey1234567890"),
        model="gemini-4-hydrogen",
        transport=fake_gemini_transport,
    )
    inp = ProductInput(
        product_name="Keychron K2",
        product_url="https://store.example.com/k2",
        platforms=[Platform.TIKTOK, Platform.YOUTUBE_SHORTS],
    )
    pkg = generate_content_package(inp, provider, url_extractor=fake_extractor)

    assert call_idx == 4
    assert pkg.provider == "gemini"
    assert pkg.model == "gemini-4-hydrogen"
    assert pkg.source_extraction is not None
    assert pkg.source_extraction.status == "extracted"
    assert len(pkg.generation_history) == 5  # 1 url extraction + 4 Gemini steps
    assert sum(u.total_tokens or 0 for u in pkg.usage) == 600

    # Only extracted price remains verified (source + evidence); AI warranty is downgraded
    assert [f.field for f in pkg.research.verified_facts] == ["price"]
    assert pkg.research.verified_facts[0].evidence == "JSON-LD Product.offers: price=1890000 VND"
    downgraded = [f for f in pkg.research.unverified_claims if f.field == "warranty"]
    assert len(downgraded) == 1
    assert downgraded[0].status is InformationStatus.UNVERIFIED
    assert len(pkg.research.limitations) >= 1

    # Platform-specific hook, script, CTA, caption
    tiktok = pkg.caption_for(Platform.TIKTOK)
    shorts = pkg.caption_for(Platform.YOUTUBE_SHORTS)
    assert tiktok is not None and shorts is not None
    assert tiktok.hook != shorts.hook
    assert tiktok.script != shorts.script
    assert tiktok.cta != shorts.cta
    assert tiktok.caption != shorts.caption


def test_failed_product_url_extraction_recorded_explicitly():
    from kaytiee.modules.content.schemas import ProductSourceExtraction

    def failing_extractor(url):
        return ProductSourceExtraction(
            url=str(url),
            status="failed",
            http_status=403,
            error_reason="Không truy xuất được trang sản phẩm (HTTP 403).",
        )

    inp = ProductInput(
        product_name="Demo Product",
        product_url="https://blocked.example.com/p",
        platforms=[Platform.TIKTOK],
    )
    pkg = generate_content_package(inp, MockAIProvider(), url_extractor=failing_extractor)
    assert pkg.source_extraction is not None
    assert pkg.source_extraction.status == "failed"
    assert any(f.field == "product_url_extraction" for f in pkg.research.unverified_claims)
    assert any("403" in lim for lim in pkg.research.limitations)
