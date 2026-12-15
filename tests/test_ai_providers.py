import json
import os
import urllib.error
from pathlib import Path

import pytest
from pydantic import SecretStr

from kaytiee.config.settings import AIProviderName, load_settings
from kaytiee.core.errors import (
    AIAuthError,
    AINetworkError,
    AIRateLimitError,
    AIResponseError,
    ConfigurationError,
)
from kaytiee.core.logging import setup_logging, shutdown_logging
from kaytiee.providers.ai.base import AIProvider, AIRequest
from kaytiee.providers.ai.factory import create_ai_provider
from kaytiee.providers.ai.gemini import GeminiAIProvider, HttpResult, check_gemini_connection
from kaytiee.providers.ai.mock import MockAIProvider


def _sample_request(prompt_name: str = "hook_generation", language: str = "vi") -> AIRequest:
    return AIRequest(
        prompt_name=prompt_name,
        prompt_version="1.0.0",
        language=language,
        system_instruction="Return JSON only.",
        user_prompt="Generate hooks for sample product.",
        response_schema={"type": "object", "properties": {"hooks": {"type": "array"}}},
        context={"product_name": "Chuột không dây X"},
    )


def _gemini_ok_body(payload: dict) -> str:
    return json.dumps(
        {
            "id": "v1_test_123",
            "status": "completed",
            "model": "gemini-4-hydrogen",
            "usage": {"input_tokens": 120, "output_tokens": 85},
            "steps": [
                {
                    "type": "model_output",
                    "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
                }
            ],
        }
    )


def test_factory_defaults_to_mock_and_validates_gemini_key(tmp_path: Path):
    s = load_settings(home=tmp_path)
    provider = create_ai_provider(s)
    assert isinstance(provider, AIProvider)
    assert isinstance(provider, MockAIProvider)
    assert provider.provider_name == "mock"

    with pytest.raises(AIAuthError, match="KAYTIEE_GEMINI_API_KEY"):
        create_ai_provider(s, override_provider=AIProviderName.GEMINI)

    s_with_key = load_settings(
        home=tmp_path,
        ai_provider=AIProviderName.GEMINI,
        gemini_api_key=SecretStr("AIzaSyFakeKeyForUnitTesting1234567890"),
    )
    g = create_ai_provider(s_with_key)
    assert isinstance(g, GeminiAIProvider)
    assert g.provider_name == "gemini"
    assert "AIzaSyFakeKey" not in repr(s_with_key)


def test_mock_provider_supports_vi_and_en_and_rejects_unknown_prompt():
    mock = MockAIProvider()
    vi_res = mock.generate_structured(_sample_request("hook_generation", "vi"))
    en_res = mock.generate_structured(_sample_request("hook_generation", "en"))
    assert len(vi_res.parsed_json["hooks"]) >= 3
    assert len(en_res.parsed_json["hooks"]) >= 3
    assert vi_res.parsed_json["hooks"][0]["text"] != en_res.parsed_json["hooks"][0]["text"]

    with pytest.raises(AIResponseError, match="does not support"):
        mock.generate_structured(_sample_request("unknown_prompt"))


def test_gemini_success_sends_key_in_header_not_url():
    captured: dict = {}

    def transport(url: str, headers: dict[str, str], body: bytes, timeout: float) -> HttpResult:
        captured["url"] = url
        captured["headers"] = headers
        captured["body"] = json.loads(body.decode("utf-8"))
        captured["timeout"] = timeout
        return HttpResult(200, _gemini_ok_body({"hooks": [{"angle": "a", "text": "b"}]}))

    fake_key = "AIzaSySecretHeaderOnly1234567890abcdef"
    provider = GeminiAIProvider(
        api_key=SecretStr(fake_key), transport=transport, timeout_seconds=12
    )
    res = provider.generate_structured(_sample_request())

    assert fake_key not in captured["url"]
    assert captured["url"] == "https://generativelanguage.googleapis.com/v1/interactions"
    assert captured["headers"]["x-goog-api-key"] == fake_key
    assert "Api-Revision" not in captured["headers"]
    assert captured["timeout"] == 12
    assert captured["body"]["store"] is False
    assert captured["body"]["response_format"]["mime_type"] == "application/json"
    assert res.parsed_json == {"hooks": [{"angle": "a", "text": "b"}]}
    assert res.input_tokens == 120
    assert res.output_tokens == 85
    assert res.attempts == 1


def test_gemini_optional_api_revision_header_and_https_enforcement():
    captured_headers: dict[str, str] = {}

    def transport(url: str, headers: dict[str, str], body: bytes, timeout: float) -> HttpResult:
        captured_headers.update(headers)
        return HttpResult(200, _gemini_ok_body({"ok": True}))

    provider = GeminiAIProvider(
        api_key=SecretStr("AIzaSyRevisionHeaderTest1234567890123"),
        api_revision="2026-05-20",
        transport=transport,
    )
    provider.generate_structured(_sample_request())
    assert captured_headers["Api-Revision"] == "2026-05-20"

    with pytest.raises(ConfigurationError, match="https://"):
        GeminiAIProvider(
            api_key=SecretStr("AIzaSyPlainHttpRejected1234567890123"),
            base_url="http://generativelanguage.googleapis.com/v1",
        )


def test_gemini_failed_interaction_status_raises_response_error():
    def transport(url, headers, body, timeout):
        return HttpResult(
            200,
            json.dumps(
                {"id": "int_1", "status": "failed", "errors": [{"message": "Safety block"}]}
            ),
        )

    provider = GeminiAIProvider(
        api_key=SecretStr("AIzaSyFailedStatusTest12345678901234"),
        transport=transport,
    )
    with pytest.raises(AIResponseError, match="failed"):
        provider.generate_structured(_sample_request())


def test_gemini_connection_check_scenarios():
    # Missing key
    missing = check_gemini_connection(api_key=None, model="gemini-4-hydrogen")
    assert missing.ok is False
    assert missing.status == "missing_key"
    assert missing.consumes_generation_quota is False

    # Valid key + model metadata response
    captured: dict = {}
    fake_key = "AIzaSyConnectionCheckSecretKey1234567"

    def ok_get(url: str, headers: dict[str, str], timeout: float) -> HttpResult:
        captured["url"] = url
        captured["headers"] = headers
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

    ok_res = check_gemini_connection(
        api_key=SecretStr(fake_key),
        model="gemini-4-hydrogen",
        get_transport=ok_get,
    )
    assert ok_res.ok is True
    assert ok_res.status == "ok"
    assert ok_res.consumes_generation_quota is False
    assert ok_res.model_display_name == "Gemini 4 Hydrogen"
    assert ok_res.input_token_limit == 1048576
    assert (
        captured["url"] == "https://generativelanguage.googleapis.com/v1/models/gemini-4-hydrogen"
    )
    assert captured["headers"]["x-goog-api-key"] == fake_key
    assert fake_key not in captured["url"]

    # Auth error never leaks secret
    auth_res = check_gemini_connection(
        api_key=SecretStr(fake_key),
        model="gemini-4-hydrogen",
        get_transport=lambda u, h, t: HttpResult(
            401, json.dumps({"error": {"message": f"Invalid key {fake_key}"}})
        ),
    )
    assert auth_res.ok is False
    assert auth_res.status == "auth_error"
    assert fake_key not in auth_res.message

    # Model not found
    not_found = check_gemini_connection(
        api_key=SecretStr(fake_key),
        model="nonexistent-model",
        get_transport=lambda u, h, t: HttpResult(404, '{"error":{"message":"Model not found"}}'),
    )
    assert not_found.ok is False
    assert not_found.status == "model_not_found"

    # Rate limited & network error
    rate_res = check_gemini_connection(
        api_key=SecretStr(fake_key),
        model="gemini-4-hydrogen",
        get_transport=lambda u, h, t: HttpResult(429, '{"error":{"message":"Quota exceeded"}}'),
    )
    assert rate_res.status == "rate_limited"

    def raise_timeout(u, h, t):
        raise TimeoutError("timed out")

    net_res = check_gemini_connection(
        api_key=SecretStr(fake_key),
        model="gemini-4-hydrogen",
        get_transport=raise_timeout,
    )
    assert net_res.ok is False
    assert net_res.status == "network_error"


@pytest.mark.parametrize("status_code", [401, 403])
def test_gemini_auth_error_does_not_retry(status_code: int):
    calls = 0

    def transport(url, headers, body, timeout):
        nonlocal calls
        calls += 1
        return HttpResult(status_code, "API key not valid")

    provider = GeminiAIProvider(
        api_key=SecretStr("AIzaSyInvalidKey12345678901234567890"),
        max_retries=3,
        transport=transport,
        sleep_fn=lambda _: None,
    )
    with pytest.raises(AIAuthError, match=f"HTTP {status_code}"):
        provider.generate_structured(_sample_request())
    assert calls == 1


def test_gemini_rate_limit_retries_bounded_with_backoff():
    calls = 0
    sleeps: list[float] = []

    def transport(url, headers, body, timeout):
        nonlocal calls
        calls += 1
        return HttpResult(429, "Quota exceeded")

    provider = GeminiAIProvider(
        api_key=SecretStr("AIzaSyRateLimitKey123456789012345678"),
        max_retries=2,
        retry_backoff_seconds=0.5,
        transport=transport,
        sleep_fn=sleeps.append,
    )
    with pytest.raises(AIRateLimitError, match="HTTP 429"):
        provider.generate_structured(_sample_request())
    assert calls == 3  # 1 initial + 2 retries
    assert sleeps == [0.5, 1.0]


def test_gemini_network_timeout_retries_then_succeeds():
    calls = 0
    sleeps: list[float] = []

    def transport(url, headers, body, timeout):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise TimeoutError("timed out")
        if calls == 2:
            raise urllib.error.URLError("temporary DNS failure")
        return HttpResult(200, _gemini_ok_body({"ok": True}))

    provider = GeminiAIProvider(
        api_key=SecretStr("AIzaSyRetryRecoverKey123456789012345"),
        max_retries=2,
        retry_backoff_seconds=0.25,
        transport=transport,
        sleep_fn=sleeps.append,
    )
    res = provider.generate_structured(_sample_request())
    assert res.parsed_json == {"ok": True}
    assert res.attempts == 3
    assert sleeps == [0.25, 0.5]


def test_gemini_server_error_exhausts_retries():
    calls = 0

    def transport(url, headers, body, timeout):
        nonlocal calls
        calls += 1
        return HttpResult(503, "Service unavailable")

    provider = GeminiAIProvider(
        api_key=SecretStr("AIzaSyServerErrKey123456789012345678"),
        max_retries=1,
        transport=transport,
        sleep_fn=lambda _: None,
    )
    with pytest.raises(AINetworkError, match="HTTP 503"):
        provider.generate_structured(_sample_request())
    assert calls == 2


@pytest.mark.parametrize(
    "http_result",
    [
        HttpResult(400, "Bad request"),
        HttpResult(200, "{not json"),
        HttpResult(200, json.dumps({"steps": []})),
        HttpResult(
            200,
            json.dumps(
                {"steps": [{"type": "model_output", "content": [{"type": "text", "text": "oops"}]}]}
            ),
        ),
    ],
)
def test_gemini_invalid_responses_fail_without_retry(http_result: HttpResult):
    calls = 0

    def transport(url, headers, body, timeout):
        nonlocal calls
        calls += 1
        return http_result

    provider = GeminiAIProvider(
        api_key=SecretStr("AIzaSyInvalidRespKey1234567890123456"),
        max_retries=2,
        transport=transport,
        sleep_fn=lambda _: None,
    )
    with pytest.raises(AIResponseError):
        provider.generate_structured(_sample_request())
    assert calls == 1


def test_gemini_enforces_per_run_request_budget():
    calls = 0

    def transport(url, headers, body, timeout):
        nonlocal calls
        calls += 1
        return HttpResult(200, _gemini_ok_body({"ok": True}))

    provider = GeminiAIProvider(
        api_key=SecretStr("AIzaSyBudgetGuardKey1234567890123456"),
        max_requests_per_run=2,
        transport=transport,
    )
    provider.generate_structured(_sample_request())
    provider.generate_structured(_sample_request())
    with pytest.raises(AIRateLimitError, match="budget reached"):
        provider.generate_structured(_sample_request())
    assert calls == 2


def test_gemini_secret_never_leaks_in_errors_or_logs(tmp_path: Path):
    fake_key = "AIzaSySuperSecretKeyValueNeverLogThis1234"
    setup_logging("DEBUG", tmp_path)

    def leaky_transport(url, headers, body, timeout):
        return HttpResult(401, f"Rejected key={fake_key}")

    provider = GeminiAIProvider(api_key=SecretStr(fake_key), transport=leaky_transport)
    with pytest.raises(AIAuthError) as exc_info:
        provider.generate_structured(_sample_request())
    shutdown_logging()

    assert fake_key not in str(exc_info.value)
    log_text = (tmp_path / "kaytiee.log").read_text(encoding="utf-8")
    assert fake_key not in log_text
    assert "AIzaSy" not in log_text


def test_normalize_gemini_schema_dereferences_defs_and_nullable_anyof():
    from kaytiee.modules.content.schemas import ProductResearchResult
    from kaytiee.providers.ai.gemini import normalize_gemini_schema

    normalized = normalize_gemini_schema(ProductResearchResult.model_json_schema())
    serialized = json.dumps(normalized)
    assert "$defs" not in serialized
    assert "$ref" not in serialized
    assert '"format": "uri"' not in serialized
    fact_props = normalized["properties"]["verified_facts"]["items"]["properties"]
    assert fact_props["value"]["type"] == ["string", "null"]
    assert fact_props["source_url"]["type"] == ["string", "null"]


def test_gemini_handles_timeout_token_limit_404_retry_after_and_fenced_json():
    from kaytiee.core.errors import AITimeoutError, AITokenLimitError

    # 1. Timeout -> AITimeoutError (subclass of AINetworkError)
    def raise_timeout(url, headers, body, timeout):
        raise TimeoutError("read timed out")

    p_timeout = GeminiAIProvider(
        api_key=SecretStr("AIzaSyTimeoutTest12345678901234567890"),
        max_retries=1,
        transport=raise_timeout,
        sleep_fn=lambda _: None,
    )
    with pytest.raises(AITimeoutError, match="timed out"):
        p_timeout.generate_structured(_sample_request())

    # 2. Incomplete status -> AITokenLimitError
    p_incomplete = GeminiAIProvider(
        api_key=SecretStr("AIzaSyIncompleteTest1234567890123456"),
        transport=lambda u, h, b, t: HttpResult(
            200,
            json.dumps(
                {"id": "int_inc", "status": "incomplete", "incomplete_details": "max_tokens"}
            ),
        ),
    )
    with pytest.raises(AITokenLimitError, match="incomplete"):
        p_incomplete.generate_structured(_sample_request())

    # 3. HTTP 400 token limit -> AITokenLimitError
    p_400_tok = GeminiAIProvider(
        api_key=SecretStr("AIzaSyTokenLimit400Test1234567890123"),
        transport=lambda u, h, b, t: HttpResult(
            400, json.dumps({"error": {"message": "Input token count exceeds the maximum allowed"}})
        ),
    )
    with pytest.raises(AITokenLimitError, match="token limit"):
        p_400_tok.generate_structured(_sample_request())

    # 4. HTTP 404 model not found
    p_404 = GeminiAIProvider(
        api_key=SecretStr("AIzaSyModel404Test123456789012345678"),
        model="missing-model",
        transport=lambda u, h, b, t: HttpResult(404, '{"error":{"message":"Not found"}}'),
    )
    with pytest.raises(AIResponseError, match="KAYTIEE_GEMINI_MODEL"):
        p_404.generate_structured(_sample_request())

    # 5. HTTP 429 Retry-After header + fenced JSON recovery + full usage metadata
    sleeps: list[float] = []
    calls = 0

    def flaky_transport(url, headers, body, timeout):
        nonlocal calls
        calls += 1
        if calls == 1:
            return HttpResult(
                429, '{"error":{"message":"Rate limit"}}', headers={"retry-after": "2"}
            )
        return HttpResult(
            200,
            json.dumps(
                {
                    "id": "int_ok_fenced",
                    "status": "completed",
                    "usage": {
                        "total_input_tokens": 110,
                        "total_output_tokens": 60,
                        "total_thought_tokens": 25,
                        "total_tokens": 195,
                    },
                    "steps": [
                        {
                            "type": "model_output",
                            "content": [
                                {
                                    "type": "text",
                                    "text": (
                                        '```json\n{"hooks": [{"angle": "a", "text": "b"}]}\n```'
                                    ),
                                }
                            ],
                        }
                    ],
                }
            ),
        )

    p_recover = GeminiAIProvider(
        api_key=SecretStr("AIzaSyRecoverTest1234567890123456789"),
        max_retries=2,
        transport=flaky_transport,
        sleep_fn=sleeps.append,
    )
    res = p_recover.generate_structured(_sample_request())
    assert sleeps[0] == 2.0
    assert res.parsed_json == {"hooks": [{"angle": "a", "text": "b"}]}
    assert res.input_tokens == 110
    assert res.output_tokens == 60
    assert res.thought_tokens == 25
    assert res.total_tokens == 195
    assert res.interaction_id == "int_ok_fenced"


@pytest.mark.integration
@pytest.mark.skipif(
    not os.environ.get("KAYTIEE_LIVE_GEMINI_API_KEY"),
    reason="Set KAYTIEE_LIVE_GEMINI_API_KEY to run optional live Gemini API integration test",
)
def test_optional_live_gemini_api():
    provider = GeminiAIProvider(
        api_key=SecretStr(os.environ["KAYTIEE_LIVE_GEMINI_API_KEY"]),
        max_requests_per_run=1,
    )
    req = AIRequest(
        prompt_name="live_smoke",
        prompt_version="1.0.0",
        language="en",
        system_instruction="Return JSON matching the schema.",
        user_prompt="Reply with status='ok'.",
        response_schema={
            "type": "object",
            "properties": {"status": {"type": "string"}},
            "required": ["status"],
        },
    )
    res = provider.generate_structured(req)
    assert isinstance(res.parsed_json.get("status"), str)
