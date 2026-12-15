"""Gemini Developer API provider (Interactions REST API, stdlib urllib, zero extra deps).

Security guarantees:
- API key is stored as `SecretStr` and sent ONLY via the `x-goog-api-key` HTTP header (never URL).
- Every log record and error message strips the API key value and passes through `redact_text`.
- HTTPS is enforced for all non-local endpoints.
- Bounded retries with backoff apply ONLY to transient errors (HTTP 429, 5xx, network/timeout).
- A per-instance request counter enforces `max_requests_per_run` to bound API cost.
"""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from pydantic import SecretStr

from kaytiee.core.errors import (
    AIAuthError,
    AINetworkError,
    AIRateLimitError,
    AIResponseError,
    AITimeoutError,
    AITokenLimitError,
    ConfigurationError,
)
from kaytiee.core.logging import REDACTED, get_logger, redact_text
from kaytiee.providers.ai.base import AIProvider, AIRequest, AIResponse

log = get_logger("ai.gemini")

_LOCAL_HTTP_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_SUPPORTED_STRING_FORMATS = frozenset({"date-time", "date", "time"})
_UNSUPPORTED_SCHEMA_KEYS = frozenset(
    {
        "$defs",
        "definitions",
        "default",
        "title",
        "description",
        "minLength",
        "maxLength",
        "minItems",
        "maxItems",
        "minimum",
        "maximum",
        "pattern",
        "minProperties",
        "maxProperties",
        "uniqueItems",
        "contains",
        "minContains",
        "maxContains",
        "examples",
    }
)
_JSON_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*\n?(.*?)\n?\s*```\s*$", re.DOTALL | re.IGNORECASE)
_TOKEN_LIMIT_HINTS = (
    "token limit",
    "too many tokens",
    "exceeds the maximum",
    "context length",
    "max_output_tokens",
    "max_tokens",
    "input token count",
    "token count exceeds",
)


@dataclass(frozen=True)
class HttpResult:
    """Minimal HTTP response returned by the injectable transport."""

    status_code: int
    body: str
    headers: dict[str, str] | None = None


@dataclass(frozen=True)
class GeminiConnectionCheckResult:
    """Result of an explicit, lightweight Gemini API connectivity & model check."""

    ok: bool
    status: str
    message: str
    provider: str
    model: str
    base_url: str
    method: str = "GET /models/{model}"
    consumes_generation_quota: bool = False
    http_status: int | None = None
    latency_ms: int | None = None
    model_display_name: str | None = None
    input_token_limit: int | None = None
    output_token_limit: int | None = None


HttpTransport = Callable[[str, dict[str, str], bytes, float], HttpResult]
HttpGetTransport = Callable[[str, dict[str, str], float], HttpResult]


def _validate_base_url(base_url: str) -> str:
    cleaned = base_url.strip().rstrip("/")
    parsed = urllib.parse.urlparse(cleaned)
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").lower()
    if scheme == "https" and host:
        return cleaned
    if scheme == "http" and host in _LOCAL_HTTP_HOSTS:
        return cleaned
    raise ConfigurationError(
        f"Gemini API base URL must use https:// (got {cleaned!r}); "
        "plain http:// is only allowed for localhost testing."
    )


def _sanitize_with_secret(text: str, secret: str) -> str:
    cleaned = text.replace(secret, REDACTED) if secret else text
    return redact_text(cleaned)


def _extract_google_error_message(body: str, secret: str) -> str:
    """Extract a concise, sanitized error detail from a Google REST JSON error body."""
    try:
        parsed = json.loads(body)
    except json.JSONDecodeError:
        return _sanitize_with_secret(body[:300].strip(), secret)
    if isinstance(parsed, dict):
        err = parsed.get("error")
        if isinstance(err, dict):
            msg = err.get("message") or err.get("status")
            if msg:
                return _sanitize_with_secret(str(msg)[:300], secret)
        if isinstance(err, str) and err:
            return _sanitize_with_secret(err[:300], secret)
    return _sanitize_with_secret(body[:300].strip(), secret)


def _default_urllib_transport(
    url: str, headers: dict[str, str], body: bytes, timeout: float
) -> HttpResult:
    if not url.startswith(("https://", "http://")):
        raise AINetworkError(f"Unsupported URL scheme for Gemini API: {url!r}")
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")  # noqa: S310
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
            resp_headers = {k.lower(): v for k, v in resp.headers.items()} if resp.headers else {}
            return HttpResult(
                status_code=int(resp.status),
                body=resp.read().decode("utf-8", errors="replace"),
                headers=resp_headers,
            )
    except urllib.error.HTTPError as exc:
        err_body = ""
        try:
            err_body = exc.read().decode("utf-8", errors="replace")
        except OSError:
            err_body = str(exc.reason)
        err_headers = {k.lower(): v for k, v in exc.headers.items()} if exc.headers else {}
        return HttpResult(status_code=int(exc.code), body=err_body, headers=err_headers)


def _default_urllib_get_transport(url: str, headers: dict[str, str], timeout: float) -> HttpResult:
    if not url.startswith(("https://", "http://")):
        raise AINetworkError(f"Unsupported URL scheme for Gemini API: {url!r}")
    req = urllib.request.Request(url, headers=headers, method="GET")  # noqa: S310
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
            return HttpResult(
                status_code=int(resp.status),
                body=resp.read().decode("utf-8", errors="replace"),
            )
    except urllib.error.HTTPError as exc:
        err_body = ""
        try:
            err_body = exc.read().decode("utf-8", errors="replace")
        except OSError:
            err_body = str(exc.reason)
        return HttpResult(status_code=int(exc.code), body=err_body)


def check_gemini_connection(
    *,
    api_key: SecretStr | None,
    model: str = "gemini-4-hydrogen",
    base_url: str = "https://generativelanguage.googleapis.com/v1",
    timeout_seconds: float = 15.0,
    get_transport: HttpGetTransport = _default_urllib_get_transport,
) -> GeminiConnectionCheckResult:
    """Verify API key and model availability via `GET /models/{model}` (zero generation quota).

    Never raises for network/auth/model errors and never exposes the API key.
    """
    raw_key = api_key.get_secret_value().strip() if api_key is not None else ""
    clean_model = model.strip()
    if not raw_key:
        return GeminiConnectionCheckResult(
            ok=False,
            status="missing_key",
            message=(
                "Chưa cấu hình KAYTIEE_GEMINI_API_KEY trong file .env hoặc biến môi trường. "
                "Hãy thêm API key từ Google AI Studio rồi khởi động lại Dashboard."
            ),
            provider="gemini",
            model=clean_model,
            base_url=base_url.strip().rstrip("/"),
        )

    try:
        safe_base_url = _validate_base_url(base_url)
    except ConfigurationError as exc:
        return GeminiConnectionCheckResult(
            ok=False,
            status="invalid_config",
            message=str(exc),
            provider="gemini",
            model=clean_model,
            base_url=base_url.strip().rstrip("/"),
        )

    model_id = clean_model.removeprefix("models/")
    encoded_model = urllib.parse.quote(model_id, safe="")
    url = f"{safe_base_url}/models/{encoded_model}"
    headers = {"x-goog-api-key": raw_key}
    check_timeout = min(max(timeout_seconds, 1.0), 20.0)

    started = time.perf_counter()
    try:
        http_res = get_transport(url, headers, check_timeout)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        latency_ms = max(1, int((time.perf_counter() - started) * 1000))
        detail = _sanitize_with_secret(str(exc), raw_key)
        log.warning(
            "gemini connection test failed",
            extra={
                "provider": "gemini",
                "model": clean_model,
                "status": "network_error",
                "latency_ms": latency_ms,
            },
        )
        return GeminiConnectionCheckResult(
            ok=False,
            status="network_error",
            message=f"Không thể kết nối tới Gemini API (lỗi mạng hoặc quá thời gian chờ): {detail}",
            provider="gemini",
            model=clean_model,
            base_url=safe_base_url,
            latency_ms=latency_ms,
        )

    latency_ms = max(1, int((time.perf_counter() - started) * 1000))
    code = http_res.status_code

    if code in (401, 403):
        detail = _extract_google_error_message(http_res.body, raw_key)
        hint = detail or "Kiểm tra lại KAYTIEE_GEMINI_API_KEY trong Google AI Studio."
        log.warning(
            "gemini connection test auth failed",
            extra={"provider": "gemini", "model": clean_model, "http_status": code},
        )
        return GeminiConnectionCheckResult(
            ok=False,
            status="auth_error",
            message=(
                f"API key không hợp lệ hoặc bị từ chối quyền truy cập (HTTP {code}). "
                f"Chi tiết: {hint}"
            ),
            provider="gemini",
            model=clean_model,
            base_url=safe_base_url,
            http_status=code,
            latency_ms=latency_ms,
        )

    if code == 404:
        detail = _extract_google_error_message(http_res.body, raw_key)
        detail_suffix = f" Chi tiết: {detail}" if detail else ""
        return GeminiConnectionCheckResult(
            ok=False,
            status="model_not_found",
            message=(
                f"API key hợp lệ nhưng model '{clean_model}' không tồn tại hoặc chưa mở cho key "
                f"này tại {safe_base_url} (HTTP 404). Kiểm tra lại KAYTIEE_GEMINI_MODEL."
                f"{detail_suffix}"
            ),
            provider="gemini",
            model=clean_model,
            base_url=safe_base_url,
            http_status=code,
            latency_ms=latency_ms,
        )

    if code == 429:
        detail = _extract_google_error_message(http_res.body, raw_key)
        return GeminiConnectionCheckResult(
            ok=False,
            status="rate_limited",
            message=f"Gemini API báo vượt hạn mức / rate limit (HTTP 429). {detail}".strip(),
            provider="gemini",
            model=clean_model,
            base_url=safe_base_url,
            http_status=code,
            latency_ms=latency_ms,
        )

    if code >= 500:
        detail = _extract_google_error_message(http_res.body, raw_key)
        msg = f"Máy chủ Google Gemini API đang gặp sự cố tạm thời (HTTP {code}). {detail}"
        return GeminiConnectionCheckResult(
            ok=False,
            status="upstream_error",
            message=msg.strip(),
            provider="gemini",
            model=clean_model,
            base_url=safe_base_url,
            http_status=code,
            latency_ms=latency_ms,
        )

    if code < 200 or code >= 300:
        detail = _extract_google_error_message(http_res.body, raw_key)
        return GeminiConnectionCheckResult(
            ok=False,
            status="unexpected_response",
            message=f"Gemini API từ chối yêu cầu kiểm tra (HTTP {code}). {detail}".strip(),
            provider="gemini",
            model=clean_model,
            base_url=safe_base_url,
            http_status=code,
            latency_ms=latency_ms,
        )

    try:
        meta = json.loads(http_res.body)
    except json.JSONDecodeError:
        return GeminiConnectionCheckResult(
            ok=False,
            status="unexpected_response",
            message="Gemini API trả về dữ liệu không phải JSON hợp lệ.",
            provider="gemini",
            model=clean_model,
            base_url=safe_base_url,
            http_status=code,
            latency_ms=latency_ms,
        )

    display_name = meta.get("displayName") if isinstance(meta, dict) else None
    input_limit = meta.get("inputTokenLimit") if isinstance(meta, dict) else None
    output_limit = meta.get("outputTokenLimit") if isinstance(meta, dict) else None
    log.info(
        "gemini connection test succeeded",
        extra={
            "provider": "gemini",
            "model": clean_model,
            "http_status": code,
            "latency_ms": latency_ms,
        },
    )
    return GeminiConnectionCheckResult(
        ok=True,
        status="ok",
        message=(
            f"Kết nối Gemini API thành công! Model '{display_name or clean_model}' sẵn sàng "
            f"(độ trễ {latency_ms} ms, không tiêu thụ quota sinh nội dung)."
        ),
        provider="gemini",
        model=clean_model,
        base_url=safe_base_url,
        http_status=code,
        latency_ms=latency_ms,
        model_display_name=str(display_name) if isinstance(display_name, str) else None,
        input_token_limit=(
            int(input_limit)
            if isinstance(input_limit, int) and not isinstance(input_limit, bool)
            else None
        ),
        output_token_limit=(
            int(output_limit)
            if isinstance(output_limit, int) and not isinstance(output_limit, bool)
            else None
        ),
    )


def _infer_gemini_capability(model_id: str) -> str:
    lower = model_id.lower()
    if "tts" in lower:
        return "tts"
    if any(tok in lower for tok in ("imagen", "image", "nano-banana")):
        return "image"
    if any(tok in lower for tok in ("veo", "omni", "video")):
        return "video"
    return "text"


def list_gemini_models(
    *,
    api_key: SecretStr | None,
    base_url: str = "https://generativelanguage.googleapis.com/v1",
    timeout_seconds: float = 15.0,
    get_transport: HttpGetTransport = _default_urllib_get_transport,
) -> list[dict[str, str]]:
    """Fetch available models from Gemini `GET /models` (free metadata call, zero quota)."""
    raw_key = api_key.get_secret_value().strip() if api_key is not None else ""
    if not raw_key:
        raise AIAuthError("Chưa cấu hình Gemini API key. Hãy lưu API Key trong Cài đặt BYOK.")
    safe_base = _validate_base_url(base_url)
    url = f"{safe_base}/models?pageSize=100"
    headers = {"Accept": "application/json", "x-goog-api-key": raw_key}
    try:
        res = get_transport(url, headers, timeout_seconds)
    except Exception as exc:
        raise AINetworkError(
            f"Không thể kết nối tới Gemini API: {_sanitize_with_secret(str(exc), raw_key)}"
        ) from exc

    if res.status_code in (401, 403):
        raise AIAuthError("Gemini API key không hợp lệ hoặc bị từ chối quyền truy cập.")
    if res.status_code >= 400:
        msg = _extract_google_error_message(res.body, raw_key)
        raise AINetworkError(f"Gemini trả về HTTP {res.status_code}: {msg}")

    try:
        payload = json.loads(res.body)
    except json.JSONDecodeError as exc:
        raise AIResponseError("Phản hồi danh sách model từ Gemini không phải JSON hợp lệ.") from exc

    raw_models = payload.get("models") if isinstance(payload, dict) else None
    if not isinstance(raw_models, list):
        return []

    discovered: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for item in raw_models:
        if not isinstance(item, dict):
            continue
        raw_name = str(item.get("name") or "").strip()
        if not raw_name:
            continue
        model_id = raw_name.removeprefix("models/").strip()
        if not model_id or "embedding" in model_id.lower() or "aqa" in model_id.lower():
            continue
        cap = _infer_gemini_capability(model_id)
        key = (model_id, cap)
        if key in seen:
            continue
        seen.add(key)
        display = str(item.get("displayName") or model_id).strip()
        discovered.append(
            {
                "id": model_id,
                "label": f"{display} ({model_id})" if display != model_id else model_id,
                "capability": cap,
                "notes": "Đồng bộ tự động từ Google Gemini API (GET /models).",
                "pricing_status": "unknown",
                "source": "discovered",
            }
        )
    return discovered


def normalize_gemini_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Convert a Pydantic JSON Schema into the subset supported by Gemini Structured Outputs.

    - Dereferences `$defs` / `$ref` inline.
    - Converts nullable `anyOf: [T, {"type": "null"}]` into `"type": [t, "null"]`.
    - Strips unsupported validation keywords (`default`, `minLength`, `maxLength`, `format: uri`).
    """
    defs: dict[str, Any] = {}
    if isinstance(schema.get("$defs"), dict):
        defs.update(schema["$defs"])
    if isinstance(schema.get("definitions"), dict):
        defs.update(schema["definitions"])

    def _resolve(node: Any, seen_refs: frozenset[str] = frozenset()) -> Any:
        if isinstance(node, list):
            return [_resolve(item, seen_refs) for item in node]
        if not isinstance(node, dict):
            return node

        if "$ref" in node and isinstance(node["$ref"], str):
            ref = node["$ref"]
            ref_name = ref.rsplit("/", 1)[-1]
            if ref_name in defs and ref_name not in seen_refs:
                merged = dict(defs[ref_name])
                for k, v in node.items():
                    if k != "$ref":
                        merged[k] = v
                return _resolve(merged, seen_refs | {ref_name})

        if "anyOf" in node and isinstance(node["anyOf"], list):
            branches = [_resolve(b, seen_refs) for b in node["anyOf"]]
            non_null = [
                b for b in branches if not (isinstance(b, dict) and b.get("type") == "null")
            ]
            has_null = len(non_null) < len(branches)
            if has_null and len(non_null) == 1 and isinstance(non_null[0], dict):
                collapsed = dict(non_null[0])
                for meta_key in ("title", "description"):
                    if meta_key in node and meta_key not in collapsed:
                        collapsed[meta_key] = node[meta_key]
                base_type = collapsed.get("type")
                if isinstance(base_type, str):
                    collapsed["type"] = [base_type, "null"]
                elif isinstance(base_type, list) and "null" not in base_type:
                    collapsed["type"] = [*base_type, "null"]
                return collapsed

        cleaned: dict[str, Any] = {}
        for key, value in node.items():
            if key in _UNSUPPORTED_SCHEMA_KEYS or key == "$ref":
                continue
            if key == "format" and value not in _SUPPORTED_STRING_FORMATS:
                continue
            if key == "properties" and isinstance(value, dict):
                cleaned[key] = {
                    prop_name: _resolve(prop_schema, seen_refs)
                    for prop_name, prop_schema in value.items()
                }
            elif key in ("items", "additionalProperties") and isinstance(value, dict):
                cleaned[key] = _resolve(value, seen_refs)
            elif key in ("prefixItems", "anyOf") and isinstance(value, list):
                cleaned[key] = [_resolve(item, seen_refs) for item in value]
            else:
                cleaned[key] = value
        return cleaned

    resolved = _resolve(schema)
    return resolved if isinstance(resolved, dict) else {"type": "object"}


def _strip_json_fences(raw_text: str) -> str:
    match = _JSON_FENCE_RE.match(raw_text)
    if match:
        return match.group(1).strip()
    return raw_text.strip()


def _is_token_limit_message(message: str) -> bool:
    lowered = message.lower()
    return any(hint in lowered for hint in _TOKEN_LIMIT_HINTS)


def _is_timeout_error(exc: Exception) -> bool:
    if isinstance(exc, TimeoutError):
        return True
    if isinstance(exc, urllib.error.URLError) and isinstance(exc.reason, TimeoutError):
        return True
    return "timed out" in str(exc).lower()


class GeminiAIProvider(AIProvider):
    """Calls Gemini Interactions REST API (`POST /v1/interactions`) with JSON Schema output."""

    def __init__(
        self,
        *,
        api_key: SecretStr | None,
        model: str = "gemini-4-hydrogen",
        base_url: str = "https://generativelanguage.googleapis.com/v1",
        api_revision: str | None = None,
        timeout_seconds: float = 45.0,
        max_retries: int = 2,
        retry_backoff_seconds: float = 1.0,
        max_requests_per_run: int = 10,
        max_output_tokens: int | None = None,
        transport: HttpTransport = _default_urllib_transport,
        get_transport: HttpGetTransport = _default_urllib_get_transport,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        raw_key = api_key.get_secret_value().strip() if api_key is not None else ""
        if not raw_key:
            raise AIAuthError(
                "Gemini API key is missing. Set KAYTIEE_GEMINI_API_KEY in .env or environment."
            )
        self._api_key = SecretStr(raw_key)
        self._model = model.strip()
        self._base_url = _validate_base_url(base_url)
        cleaned_rev = api_revision.strip() if isinstance(api_revision, str) else None
        self._api_revision = cleaned_rev or None
        self._timeout_seconds = timeout_seconds
        self._max_retries = max_retries
        self._retry_backoff_seconds = retry_backoff_seconds
        self._max_requests_per_run = max_requests_per_run
        self._max_output_tokens = max_output_tokens
        self._transport = transport
        self._get_transport = get_transport
        self._sleep = sleep_fn
        self._requests_used = 0

    @property
    def provider_name(self) -> str:
        return "gemini"

    @property
    def model_name(self) -> str:
        return self._model

    @property
    def requests_used(self) -> int:
        return self._requests_used

    def test_connection(self) -> GeminiConnectionCheckResult:
        """Run a lightweight, zero-generation-quota API key and model verification."""
        return check_gemini_connection(
            api_key=self._api_key,
            model=self._model,
            base_url=self._base_url,
            timeout_seconds=min(self._timeout_seconds, 15.0),
            get_transport=self._get_transport,
        )

    def _sanitize(self, text: str) -> str:
        return _sanitize_with_secret(text, self._api_key.get_secret_value())

    def _build_payload(self, request: AIRequest) -> dict[str, Any]:
        generation_config: dict[str, Any] = {"temperature": request.temperature}
        if self._max_output_tokens is not None:
            generation_config["max_output_tokens"] = self._max_output_tokens
        return {
            "model": self._model,
            "system_instruction": request.system_instruction,
            "input": request.user_prompt,
            "store": False,
            "generation_config": generation_config,
            "response_format": {
                "type": "text",
                "mime_type": "application/json",
                "schema": normalize_gemini_schema(request.response_schema),
            },
        }

    def _build_headers(self) -> dict[str, str]:
        headers = {
            "x-goog-api-key": self._api_key.get_secret_value(),
            "Content-Type": "application/json",
        }
        if self._api_revision:
            headers["Api-Revision"] = self._api_revision
        return headers

    def _retry_delay(self, attempt: int, http_res: HttpResult | None = None) -> float:
        if http_res is not None and http_res.headers:
            retry_after = http_res.headers.get("retry-after")
            if retry_after:
                try:
                    return max(0.0, min(float(retry_after.strip()), 30.0))
                except ValueError:
                    pass
        return self._retry_backoff_seconds * (2 ** (attempt - 1))

    def _extract_output_text(self, response_json: dict[str, Any]) -> str:
        status = response_json.get("status")
        if isinstance(status, str):
            lowered = status.lower()
            if lowered == "incomplete":
                err_detail = (
                    response_json.get("incomplete_details")
                    or response_json.get("errors")
                    or response_json.get("error")
                    or "output truncated (token limit reached)"
                )
                raise AITokenLimitError(
                    "Gemini interaction stopped with status 'incomplete' (token limit reached): "
                    f"{self._sanitize(str(err_detail)[:300])}"
                )
            if lowered in {"failed", "cancelled"}:
                err_detail = response_json.get("errors") or response_json.get("error") or status
                raise AIResponseError(
                    f"Gemini interaction ended with status '{status}': "
                    f"{self._sanitize(str(err_detail)[:300])}"
                )

        # Interactions API REST response places model text inside trailing `model_output` steps.
        steps = response_json.get("steps")
        if isinstance(steps, list):
            for step in reversed(steps):
                if isinstance(step, dict) and step.get("type") == "model_output":
                    content = step.get("content")
                    if isinstance(content, list):
                        texts = [
                            str(block["text"])
                            for block in content
                            if isinstance(block, dict)
                            and block.get("type") == "text"
                            and block.get("text")
                        ]
                        if texts:
                            return "\n".join(texts)

        # Fallback: direct output_text field if present.
        direct = response_json.get("output_text")
        if isinstance(direct, str) and direct.strip():
            return direct
        raise AIResponseError("Gemini response contained no model text output")

    @staticmethod
    def _opt_int(value: object) -> int | None:
        return int(value) if isinstance(value, int) and not isinstance(value, bool) else None

    def _extract_usage(
        self, response_json: dict[str, Any]
    ) -> tuple[int | None, int | None, int | None, int | None]:
        usage = response_json.get("usage")
        if not isinstance(usage, dict):
            return None, None, None, None
        in_tok = self._opt_int(
            usage.get("total_input_tokens")
            if usage.get("total_input_tokens") is not None
            else usage.get("input_tokens")
        )
        out_tok = self._opt_int(
            usage.get("total_output_tokens")
            if usage.get("total_output_tokens") is not None
            else usage.get("output_tokens")
        )
        thought_tok = self._opt_int(usage.get("total_thought_tokens"))
        total_tok = self._opt_int(usage.get("total_tokens"))
        if total_tok is None and in_tok is not None and out_tok is not None:
            total_tok = in_tok + out_tok + (thought_tok or 0)
        return in_tok, out_tok, thought_tok, total_tok

    def generate_structured(self, request: AIRequest) -> AIResponse:
        if self._requests_used >= self._max_requests_per_run:
            raise AIRateLimitError(
                f"Per-run AI request budget reached ({self._max_requests_per_run} requests). "
                "Increase KAYTIEE_AI_MAX_REQUESTS_PER_RUN only after reviewing expected cost."
            )

        url = f"{self._base_url}/interactions"
        headers = self._build_headers()
        body_bytes = json.dumps(self._build_payload(request), ensure_ascii=False).encode("utf-8")

        started = time.perf_counter()
        max_attempts = self._max_retries + 1
        last_error: Exception | None = None

        for attempt in range(1, max_attempts + 1):
            self._requests_used += 1
            try:
                http_res = self._transport(url, headers, body_bytes, self._timeout_seconds)
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                sanitized_exc = self._sanitize(str(exc))
                if _is_timeout_error(exc):
                    last_error = AITimeoutError(
                        f"Gemini request timed out after {self._timeout_seconds:g}s "
                        f"on attempt {attempt}/{max_attempts}: {sanitized_exc}"
                    )
                else:
                    last_error = AINetworkError(
                        f"Gemini network error on attempt {attempt}/{max_attempts}: {sanitized_exc}"
                    )
                if attempt < max_attempts and self._requests_used < self._max_requests_per_run:
                    self._sleep(self._retry_delay(attempt))
                    continue
                self._log_failure(request, attempt, started, last_error)
                raise last_error from exc

            code = http_res.status_code
            secret_val = self._api_key.get_secret_value()
            if code in (401, 403):
                detail = _extract_google_error_message(http_res.body, secret_val)
                err = AIAuthError(
                    f"Gemini authentication/authorization failed (HTTP {code}): {detail}"
                )
                self._log_failure(request, attempt, started, err)
                raise err

            if code == 404:
                detail = _extract_google_error_message(http_res.body, secret_val)
                err = AIResponseError(
                    f"Gemini model '{self._model}' not found or unavailable at {self._base_url} "
                    f"(HTTP 404). Check KAYTIEE_GEMINI_MODEL. Detail: {detail}"
                )
                self._log_failure(request, attempt, started, err)
                raise err

            if code == 429:
                detail = _extract_google_error_message(http_res.body, secret_val)
                last_error = AIRateLimitError(
                    f"Gemini rate limit exceeded (HTTP 429) on attempt "
                    f"{attempt}/{max_attempts}: {detail}"
                )
                if attempt < max_attempts and self._requests_used < self._max_requests_per_run:
                    self._sleep(self._retry_delay(attempt, http_res))
                    continue
                self._log_failure(request, attempt, started, last_error)
                raise last_error

            if code >= 500:
                detail = _extract_google_error_message(http_res.body, secret_val)
                last_error = AINetworkError(
                    f"Gemini upstream server error (HTTP {code}) on attempt "
                    f"{attempt}/{max_attempts}: {detail}"
                )
                if attempt < max_attempts and self._requests_used < self._max_requests_per_run:
                    self._sleep(self._retry_delay(attempt, http_res))
                    continue
                self._log_failure(request, attempt, started, last_error)
                raise last_error

            if code < 200 or code >= 300:
                detail = _extract_google_error_message(http_res.body, secret_val)
                if code == 400 and _is_token_limit_message(detail):
                    err = AITokenLimitError(f"Gemini token limit exceeded (HTTP 400): {detail}")
                else:
                    err = AIResponseError(f"Gemini rejected request (HTTP {code}): {detail}")
                self._log_failure(request, attempt, started, err)
                raise err

            try:
                outer = json.loads(http_res.body)
            except json.JSONDecodeError as exc:
                err = AIResponseError(f"Gemini HTTP body is not valid JSON: {exc}")
                self._log_failure(request, attempt, started, err)
                raise err from exc

            try:
                raw_text = self._extract_output_text(outer)
            except (AITokenLimitError, AIResponseError) as exc:
                self._log_failure(request, attempt, started, exc)
                raise

            cleaned_json_text = _strip_json_fences(raw_text)
            try:
                parsed = json.loads(cleaned_json_text)
            except json.JSONDecodeError as exc:
                preview = self._sanitize(cleaned_json_text[:180])
                err = AIResponseError(
                    f"Gemini model output is not valid JSON: {exc} (preview: {preview!r})"
                )
                self._log_failure(request, attempt, started, err)
                raise err from exc

            if not isinstance(parsed, dict):
                err = AIResponseError("Gemini structured output must be a JSON object")
                self._log_failure(request, attempt, started, err)
                raise err

            in_tok, out_tok, thought_tok, total_tok = self._extract_usage(outer)
            interaction_id = outer.get("id") if isinstance(outer.get("id"), str) else None
            latency_ms = max(1, int((time.perf_counter() - started) * 1000))
            log.info(
                "ai request complete",
                extra={
                    "provider": self.provider_name,
                    "model": self.model_name,
                    "prompt_name": request.prompt_name,
                    "prompt_version": request.prompt_version,
                    "status": "ok",
                    "attempts": attempt,
                    "input_tokens": in_tok,
                    "output_tokens": out_tok,
                    "thought_tokens": thought_tok,
                    "total_tokens": total_tok,
                    "interaction_id": interaction_id,
                    "latency_ms": latency_ms,
                },
            )
            return AIResponse(
                raw_text=cleaned_json_text,
                parsed_json=parsed,
                provider=self.provider_name,
                model=self.model_name,
                attempts=attempt,
                latency_ms=latency_ms,
                input_tokens=in_tok,
                output_tokens=out_tok,
                thought_tokens=thought_tok,
                total_tokens=total_tok,
                interaction_id=interaction_id,
            )

        if last_error is not None:
            raise last_error
        raise AINetworkError("Gemini request failed without producing a response")

    def _log_failure(
        self, request: AIRequest, attempts: int, started: float, error: Exception
    ) -> None:
        latency_ms = max(1, int((time.perf_counter() - started) * 1000))
        log.warning(
            "ai request failed",
            extra={
                "provider": self.provider_name,
                "model": self.model_name,
                "prompt_name": request.prompt_name,
                "prompt_version": request.prompt_version,
                "status": "failed",
                "attempts": attempts,
                "latency_ms": latency_ms,
                "error_type": type(error).__name__,
            },
        )
