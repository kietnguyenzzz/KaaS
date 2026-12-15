from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import SecretStr

fastapi = pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from kaytiee.api.app import create_app  # noqa: E402
from kaytiee.config.settings import AIProviderName, Settings  # noqa: E402
from kaytiee.providers.ai.gemini import HttpResult  # noqa: E402


def make_client(tmp_path: Path, **setting_overrides):
    get_transport = setting_overrides.pop("gemini_get_transport", None)
    post_transport = setting_overrides.pop("gemini_transport", None)
    url_extractor = setting_overrides.pop("url_extractor", None)
    settings = Settings(
        home=tmp_path,
        storage_dir=tmp_path / "storage",
        log_to_file=False,
        **setting_overrides,
    )
    kwargs = {}
    if get_transport is not None:
        kwargs["gemini_get_transport"] = get_transport
    if post_transport is not None:
        kwargs["gemini_transport"] = post_transport
    if url_extractor is not None:
        kwargs["url_extractor"] = url_extractor
    return TestClient(create_app(settings, **kwargs))


def test_local_dashboard_favicon_and_health(tmp_path):
    with make_client(tmp_path) as client:
        html_resp = client.get("/")
        assert html_resp.status_code == 200
        assert "/static/favicon.svg" in html_resp.text

        assert client.get("/static/favicon.svg").status_code == 200
        assert client.get("/favicon.ico").status_code == 200

        js_resp = client.get("/static/app.js")
        assert js_resp.status_code == 200
        assert "alert(" not in js_resp.text
        assert "prompt(" not in js_resp.text
        assert "unregisterStaleServiceWorkers" in js_resp.text

        response = client.get("/api/health")
        assert response.status_code == 200
        assert response.headers.get("cache-control") == "no-store"
        assert response.json()["mode"] == "local"


def test_ai_status_is_secret_free_and_does_not_call_gemini(tmp_path):
    called = False

    def fail_if_called(url, headers, timeout):
        nonlocal called
        called = True
        return HttpResult(200, "{}")

    fake_key = "AIzaSyTopSecretNeverReturnToClient12345"
    with make_client(
        tmp_path,
        ai_provider=AIProviderName.GEMINI,
        gemini_api_key=SecretStr(fake_key),
        gemini_get_transport=fail_if_called,
    ) as client:
        resp = client.get("/api/ai/status")
        assert resp.status_code == 200
        assert called is False
        assert fake_key not in resp.text
        body = resp.json()
        assert body["configured_provider"] == "gemini"
        assert body["gemini"]["api_key_configured"] is True
        assert body["gemini"]["model"] == "gemini-4-hydrogen"
        assert body["research_capabilities"]["product_page_extraction"] is True
        assert body["research_capabilities"]["external_web_research"] is False
        assert body["test_method"]["consumes_generation_quota"] is False


def test_ai_test_connection_endpoint(tmp_path):
    # Without API key -> clean missing_key result (never crashes)
    with make_client(tmp_path) as client:
        res = client.post("/api/ai/test-connection")
        assert res.status_code == 200
        data = res.json()
        assert data["ok"] is False
        assert data["status"] == "missing_key"

    # With API key -> lightweight GET /models/{model}, secret never leaked
    fake_key = "AIzaSyDashboardTestConnSecret12345678"

    def ok_get(url, headers, timeout):
        return HttpResult(
            200,
            json.dumps(
                {
                    "name": "models/gemini-4-hydrogen",
                    "displayName": "Gemini 4 Hydrogen",
                    "inputTokenLimit": 1048576,
                    "outputTokenLimit": 65536,
                }
            ),
        )

    with make_client(
        tmp_path,
        gemini_api_key=SecretStr(fake_key),
        gemini_get_transport=ok_get,
    ) as client:
        res = client.post("/api/ai/test-connection")
        assert res.status_code == 200
        assert fake_key not in res.text
        data = res.json()
        assert data["ok"] is True
        assert data["status"] == "ok"
        assert data["consumes_generation_quota"] is False
        assert data["model_display_name"] == "Gemini 4 Hydrogen"
        # Must not create fake ContentPackages
        assert client.get("/api/projects").json()["count"] == 0


def test_gemini_failure_does_not_fallback_to_mock(tmp_path):
    with make_client(tmp_path) as client:
        resp = client.post(
            "/api/projects",
            json={"product_name": "Laptop Stand", "provider": "gemini", "platforms": ["tiktok"]},
        )
        assert resp.status_code == 401
        assert "KAYTIEE_GEMINI_API_KEY" in resp.json()["detail"]
        assert client.get("/api/projects").json()["count"] == 0


def test_generate_and_human_review_project(tmp_path):
    with make_client(tmp_path) as client:
        response = client.post(
            "/api/projects",
            json={
                "product_name": "Test laptop stand",
                "provider": "mock",
                "platforms": ["tiktok"],
                "provided_facts": [
                    {
                        "field": "brand",
                        "value": "KaytieeLab",
                        "status": "verified",
                        "source_url": "https://example.com/stand",
                    }
                ],
            },
        )
        assert response.status_code == 201, response.text
        payload = response.json()
        package_id = payload["id"]
        assert payload["status"] == "ready_for_review"
        assert payload["provider"] == "mock"
        assert payload["model"] == "mock-affiliate-v1"
        assert payload["is_mock"] is True

        listing = client.get("/api/projects").json()
        assert listing["count"] == 1
        assert listing["items"][0]["model"] == "mock-affiliate-v1"
        assert listing["items"][0]["verified_facts"] == 1
        assert listing["items"][0]["is_mock"] is True

        review = client.post(
            f"/api/projects/{package_id}/review",
            json={"action": "approve", "reviewer": "QA", "note": "Local workflow test"},
        )
        assert review.status_code == 200, review.text
        assert review.json()["status"] == "approved"

        loaded = client.get(f"/api/projects/{package_id}")
        assert loaded.status_code == 200
        assert loaded.json()["project"]["status"] == "approved"


def test_review_rejects_unapproved_action_state(tmp_path):
    with make_client(tmp_path) as client:
        response = client.post(
            "/api/projects/missing/review",
            json={"action": "approve", "reviewer": "QA"},
        )
        assert response.status_code == 404


def test_gemini_api_generation_flow_and_error_status_mapping(tmp_path):
    from kaytiee.modules.content.schemas import ProductSourceExtraction

    step_payloads = [
        {
            "product_name": "Chuột MX Master 3S",
            "summary": "Chuột không dây cho dân văn phòng.",
            "verified_facts": [],
            "unverified_claims": [],
            "target_audience": ["Lập trình viên"],
            "benefits": ["Thiết kế công thái học"],
            "limitations": ["Chưa có trải nghiệm thực tế"],
        },
        {
            "hooks": [
                {"angle": "question", "text": "Chuột văn phòng nào đáng chú ý?"},
                {"angle": "fact", "text": "Tóm tắt minh bạch về MX Master 3S."},
                {"angle": "compare", "text": "3 điểm cần kiểm tra trước khi mua MX Master 3S."},
            ]
        },
        {
            "intro": "Chuột văn phòng nào đáng chú ý?",
            "body_points": ["Kiểm tra thông số và bảo hành trên trang chính hãng."],
            "limitations_note": "Tổng hợp thông tin, chưa trải nghiệm trực tiếp.",
            "cta": "Xem liên kết sản phẩm để tự đối chiếu.",
            "affiliate_disclosure": "Bài viết có thể chứa affiliate link.",
            "full_text": "Chuột văn phòng nào đáng chú ý?\nKiểm tra thông số chính hãng.",
            "estimated_duration_seconds": 30,
        },
        {
            "captions": [
                {
                    "platform": "tiktok",
                    "title": "MX Master 3S — Checklist 30s",
                    "hook": "Khoan mua chuột văn phòng trước khi xem clip này!",
                    "script": "TikTok script riêng cho MX Master 3S.",
                    "caption": "Tóm tắt nhanh MX Master 3S cho góc làm việc.",
                    "hashtags": ["#mxmaster3s", "#affiliate"],
                    "cta": "Xem link ở bio.",
                    "affiliate_disclosure": "Bài viết có thể chứa affiliate link.",
                }
            ]
        },
    ]
    idx = 0

    def fake_gemini_post(url, headers, body, timeout):
        nonlocal idx
        payload = step_payloads[idx]
        idx += 1
        return HttpResult(
            200,
            json.dumps(
                {
                    "id": f"api_int_{idx}",
                    "status": "completed",
                    "usage": {
                        "total_input_tokens": 80,
                        "total_output_tokens": 40,
                        "total_tokens": 120,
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

    def fake_extractor(url):
        return ProductSourceExtraction(
            url=str(url),
            status="failed",
            http_status=403,
            error_reason="Trang chặn bot (HTTP 403).",
        )

    with make_client(
        tmp_path,
        ai_provider=AIProviderName.GEMINI,
        gemini_api_key=SecretStr("AIzaSyApiE2EGeminiTestKey1234567890"),
        gemini_transport=fake_gemini_post,
        url_extractor=fake_extractor,
    ) as client:
        res = client.post(
            "/api/projects",
            json={
                "product_name": "Chuột MX Master 3S",
                "product_url": "https://blocked.example.com/mx3s",
                "provider": "gemini",
                "platforms": ["tiktok"],
            },
        )
        assert res.status_code == 201, res.text
        created = res.json()
        assert created["provider"] == "gemini"
        assert created["model"] == "gemini-4-hydrogen"
        assert created["is_mock"] is False
        assert created["total_tokens"] == 480
        assert created["source_extraction_status"] == "failed"

        listing = client.get("/api/projects").json()
        assert listing["count"] == 1
        assert listing["items"][0]["provider"] == "gemini"
        assert listing["items"][0]["total_tokens"] == 480
        assert listing["items"][0]["source_extraction_status"] == "failed"

        detail = client.get(f"/api/projects/{created['id']}").json()
        assert detail["provider"] == "gemini"
        assert detail["model"] == "gemini-4-hydrogen"
        assert len(detail["generation_history"]) == 5
        assert detail["captions"][0]["hook"] != ""
        assert detail["captions"][0]["script"] != ""

    # Timeout maps to 504 without falling back to mock
    def raise_timeout(url, headers, body, timeout):
        raise TimeoutError("timed out")

    with make_client(
        tmp_path,
        ai_provider=AIProviderName.GEMINI,
        gemini_api_key=SecretStr("AIzaSyApiTimeoutGeminiTest1234567890"),
        ai_max_retries=0,
        gemini_transport=raise_timeout,
    ) as client:
        res = client.post(
            "/api/projects",
            json={"product_name": "Timeout Test", "provider": "gemini", "platforms": ["tiktok"]},
        )
        assert res.status_code == 504
        assert "timed out" in res.json()["detail"].lower()
