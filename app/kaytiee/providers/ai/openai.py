"""OpenAI (ChatGPT) REST adapter implementing `AIProvider`, model discovery, and connection test.

Uses Python standard library `urllib.request` (zero external SDK dependency) and never logs
or exposes plaintext API keys.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from typing import Any

from pydantic import SecretStr

from kaytiee.core.errors import (
    AIAuthError,
    AINetworkError,
    AIRateLimitError,
    AIResponseError,
    AITimeoutError,
)
from kaytiee.providers.ai.base import AIProvider, AIRequest, AIResponse
from kaytiee.providers.ai.gemini import (
    HttpGetTransport,
    HttpTransport,
    _default_urllib_get_transport,
    _default_urllib_transport,
)

DEFAULT_OPENAI_BASE_URL = "https://api.openai.com/v1"


def _require_openai_key(api_key: SecretStr | None) -> str:
    if api_key is None or not api_key.get_secret_value().strip():
        raise AIAuthError(
            "Chưa cấu hình OpenAI API key. Hãy nhập API key (dạng sk-...) trong Cài đặt BYOK."
        )
    return api_key.get_secret_value().strip()


def _parse_openai_error(raw: str, status: int) -> str:
    try:
        data = json.loads(raw)
        err = data.get("error")
        if isinstance(err, dict) and err.get("message"):
            return str(err["message"])
    except (json.JSONDecodeError, TypeError, AttributeError):
        return f"OpenAI API HTTP {status}"
    return f"OpenAI API HTTP {status}"


def list_openai_models(
    *,
    api_key: SecretStr | None,
    base_url: str = DEFAULT_OPENAI_BASE_URL,
    timeout_seconds: float = 15.0,
    get_transport: HttpGetTransport = _default_urllib_get_transport,
) -> list[dict[str, str]]:
    """Query `GET /v1/models` and return discovered OpenAI text & TTS models."""
    key = _require_openai_key(api_key)
    url = f"{base_url.rstrip('/')}/models"
    headers = {"Authorization": f"Bearer {key}", "Accept": "application/json"}
    try:
        status, body = get_transport(url, headers, timeout_seconds)
    except TimeoutError as exc:
        raise AITimeoutError(f"OpenAI model discovery timed out: {exc}") from exc
    except urllib.error.URLError as exc:
        raise AINetworkError(f"OpenAI network error: {exc}") from exc
    except OSError as exc:
        raise AINetworkError(f"OpenAI connection error: {exc}") from exc

    if status in (401, 403):
        raise AIAuthError(_parse_openai_error(body, status))
    if status == 429:
        raise AIRateLimitError(_parse_openai_error(body, status))
    if status >= 400:
        raise AIResponseError(_parse_openai_error(body, status))

    try:
        payload = json.loads(body)
    except json.JSONDecodeError as exc:
        raise AIResponseError("OpenAI /models returned invalid JSON") from exc

    items = payload.get("data") or []
    discovered: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for entry in items:
        model_id = str(entry.get("id") or "").strip()
        if not model_id:
            continue
        low = model_id.lower()
        capability: str | None = None
        if "tts" in low:
            capability = "tts"
        elif low.startswith(("gpt-", "o1", "o3", "o4", "chatgpt-")) and not any(
            skip in low for skip in ("realtime", "audio", "transcribe", "embedding", "instruct")
        ):
            capability = "text"
        if capability is None:
            continue
        pair = (model_id, capability)
        if pair in seen:
            continue
        seen.add(pair)
        discovered.append(
            {
                "id": model_id,
                "label": f"{model_id} (Auto-discovered)",
                "capability": capability,
                "notes": "Tự động phát hiện từ tài khoản OpenAI của bạn.",
                "pricing_status": "unknown",
                "source": "discovered",
            }
        )
    discovered.sort(key=lambda m: (m["capability"], m["id"]))
    return discovered


def check_openai_connection(
    *,
    api_key: SecretStr | None,
    model: str,
    base_url: str = DEFAULT_OPENAI_BASE_URL,
    timeout_seconds: float = 15.0,
    get_transport: HttpGetTransport = _default_urllib_get_transport,
) -> dict[str, Any]:
    """Verify OpenAI API key via `GET /v1/models` (zero generation cost)."""
    t0 = time.monotonic()
    models = list_openai_models(
        api_key=api_key,
        base_url=base_url,
        timeout_seconds=timeout_seconds,
        get_transport=get_transport,
    )
    latency_ms = round((time.monotonic() - t0) * 1000)
    ids = {m["id"] for m in models}
    return {
        "ok": True,
        "provider": "openai",
        "model": model,
        "model_available": model in ids if ids else True,
        "discovered_count": len(models),
        "latency_ms": latency_ms,
        "message": (f"Kết nối OpenAI thành công ({len(models)} model khả dụng, {latency_ms}ms)."),
    }


class OpenAIProvider(AIProvider):
    """Structured JSON text provider backed by OpenAI `/v1/chat/completions`."""

    def __init__(
        self,
        *,
        api_key: SecretStr | None,
        model: str = "gpt-4o-mini",
        base_url: str = DEFAULT_OPENAI_BASE_URL,
        timeout_seconds: float = 45.0,
        max_retries: int = 2,
        retry_backoff_seconds: float = 1.0,
        transport: HttpTransport = _default_urllib_transport,
    ) -> None:
        self._api_key = api_key
        self._model = model
        self._base_url = base_url.rstrip("/")
        self._timeout_seconds = timeout_seconds
        self._max_retries = max_retries
        self._retry_backoff_seconds = retry_backoff_seconds
        self._transport = transport

    @property
    def provider_name(self) -> str:
        return "openai"

    @property
    def model_name(self) -> str:
        return self._model

    def generate_structured(self, request: AIRequest) -> AIResponse:
        key = _require_openai_key(self._api_key)
        url = f"{self._base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        schema_hint = json.dumps(request.response_schema, ensure_ascii=False)
        body_dict: dict[str, Any] = {
            "model": self._model,
            "temperature": request.temperature,
            "response_format": {"type": "json_object"},
            "messages": [
                {
                    "role": "system",
                    "content": (
                        f"{request.system_instruction}\n\n"
                        f"Return ONLY valid JSON matching this schema:\n{schema_hint}"
                    ),
                },
                {"role": "user", "content": request.user_prompt},
            ],
        }
        encoded = json.dumps(body_dict, ensure_ascii=False).encode("utf-8")

        last_err: Exception | None = None
        attempts = 0
        t0 = time.monotonic()
        for attempt in range(1, self._max_retries + 2):
            attempts = attempt
            try:
                status, raw_body = self._transport(url, encoded, headers, self._timeout_seconds)
            except TimeoutError as exc:
                last_err = AITimeoutError(f"OpenAI request timed out: {exc}")
                continue
            except (urllib.error.URLError, OSError) as exc:
                last_err = AINetworkError(f"OpenAI network error: {exc}")
                continue

            if status in (401, 403):
                raise AIAuthError(_parse_openai_error(raw_body, status))
            if status == 429:
                last_err = AIRateLimitError(_parse_openai_error(raw_body, status))
                if attempt <= self._max_retries:
                    time.sleep(self._retry_backoff_seconds * attempt)
                continue
            if status >= 500:
                last_err = AIResponseError(_parse_openai_error(raw_body, status))
                if attempt <= self._max_retries:
                    time.sleep(self._retry_backoff_seconds * attempt)
                continue
            if status >= 400:
                raise AIResponseError(_parse_openai_error(raw_body, status))

            try:
                payload = json.loads(raw_body)
                content = payload["choices"][0]["message"]["content"]
                parsed = json.loads(content)
                if not isinstance(parsed, dict):
                    raise AIResponseError("OpenAI response JSON must be an object")
            except (KeyError, IndexError, TypeError, json.JSONDecodeError) as exc:
                raise AIResponseError(f"Invalid OpenAI JSON response: {exc}") from exc

            usage = payload.get("usage") or {}
            latency_ms = round((time.monotonic() - t0) * 1000)
            return AIResponse(
                raw_text=content,
                parsed_json=parsed,
                provider="openai",
                model=self._model,
                attempts=attempts,
                latency_ms=latency_ms,
                input_tokens=usage.get("prompt_tokens"),
                output_tokens=usage.get("completion_tokens"),
                total_tokens=usage.get("total_tokens"),
            )

        assert last_err is not None  # noqa: S101
        raise last_err
