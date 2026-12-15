# API Integration — AI Content Engine & Local Dashboard

This document covers the AI provider layer (`app/kaytiee/providers/ai/`) and the local FastAPI dashboard endpoints (`app/kaytiee/api/app.py`).

---

## 1. Provider Selection & Configuration

Configured via environment variables or `.env` in the project root (see `.env.example`):

| Variable | Default | Purpose |
|---|---|---|
| `KAYTIEE_AI_PROVIDER` | `mock` | Active default provider: `mock` (offline demo) or `gemini` |
| `KAYTIEE_GEMINI_API_KEY` | *(unset)* | Gemini Developer API key (`SecretStr`, backend-only, required for `gemini`) |
| `KAYTIEE_GEMINI_MODEL` | `gemini-4-hydrogen` | Official Gemini model ID (`gemini-4-hydrogen`, `gemini-4-neon`, `gemini-3.5-flash-lite`, etc.) |
| `KAYTIEE_GEMINI_API_BASE_URL` | `https://generativelanguage.googleapis.com/v1` | Official Gemini Developer API v1 base URL (HTTPS enforced in `production` and for all non-local hosts) |
| `KAYTIEE_GEMINI_API_REVISION` | *(unset)* | Optional `Api-Revision` header (not required on stable `v1` Interactions API after June 2026) |
| `KAYTIEE_AI_TIMEOUT_SECONDS` | `45` | HTTP request timeout in seconds |
| `KAYTIEE_AI_MAX_RETRIES` | `2` | Maximum retries on transient errors (`0..5`, never infinite) |
| `KAYTIEE_AI_RETRY_BACKOFF_SECONDS` | `1` | Initial exponential backoff delay |
| `KAYTIEE_AI_MAX_REQUESTS_PER_RUN` | `10` | Per-run request budget cap to prevent unexpected API cost |

> [!IMPORTANT]
> A consumer Gemini Pro web subscription does **not** automatically include Gemini Developer API
> quota. Obtain an API key from [Google AI Studio](https://aistudio.google.com/apikey) and place it
> in `.env` (which is git-ignored). Never commit `.env` or expose API keys to frontend code.

---

## 2. Offline Mode (`MockAIProvider`)

`MockAIProvider` is the default provider (`KAYTIEE_AI_PROVIDER=mock`). It is strictly for offline
demos and technical testing—never presented as live AI output. Every Mock package records
`provider="mock"` and `model="mock-affiliate-v1"`.

```powershell
python -m kaytiee generate --product-name "Hub USB-C 7-in-1" --provider mock
```

---

## 3. Gemini API Integration (`GeminiAIProvider`)

- **Transport:** Python stdlib `urllib.request` (zero extra runtime dependencies).
- **Generation Endpoint:** `POST {base_url}/interactions` (default `https://generativelanguage.googleapis.com/v1/interactions`)
  with `"store": false` and `response_format` (`type: "text"`, `mime_type: "application/json"`,
  and Pydantic-generated JSON Schema).
- **Lightweight Connection Check Endpoint:** `GET {base_url}/models/{model}` — verifies both API
  key authentication and model availability without sending a generation prompt or consuming
  generation token quota.
- **Authentication:** Sent strictly via the `x-goog-api-key` HTTP header — never in query strings.
- **No Silent Fallback:** When `gemini` is selected and fails, errors are preserved and returned
  explicitly; Kaytiee never silently falls back to `mock`.
- **Error Classification:**
  - HTTP `401` / `403` -> `AIAuthError` (no retry, HTTP `401` in dashboard API)
  - HTTP `429` or budget cap -> `AIRateLimitError` (bounded retry for 429, HTTP `429` in dashboard API)
  - HTTP `5xx`, timeout, network failure -> `AINetworkError` (bounded retry, HTTP `502` in dashboard API)
  - HTTP `4xx` or malformed/non-JSON/failed status -> `AIResponseError` (no retry, HTTP `422` in dashboard API)
- **Redaction:** API keys are stored in `SecretStr` and scrubbed from all error messages and JSON
  log entries.

---

## 4. Dashboard API Endpoints

All `/api/*` responses include `Cache-Control: no-store` and reject non-local `Host` / cross-origin requests.

| Method & Path | Purpose |
|---|---|
| `GET /api/health` | Local engine health, active default provider/model, storage root |
| `GET /api/ai/status` | Read-only AI config status, secret-free Gemini state, and explicit research capability boundaries (never calls Gemini) |
| `POST /api/ai/test-connection` | User-triggered lightweight `GET /models/{model}` verification (zero generation quota, never creates fake ContentPackages) |
| `GET /api/projects` | List saved ContentPackages with `provider`, `model`, `is_mock`, `verified_facts`, `unverified_claims` |
| `POST /api/projects` | Generate a new ContentPackage (`product_name`, optional `product_url`, `provided_facts`, `notes`, `provider`) |
| `GET /api/projects/{id}` | Fetch full ContentPackage details |
| `POST /api/projects/{id}/review` | Record human review decision (`approve` or `request-changes`) |
| `POST /api/projects/{id}/renders` | Queue an FFmpeg render job (requires `approved` status) |
| `GET /api/renders` | List render jobs |
| `GET /api/renders/{id}` | Get render job status, output probe metadata, or error details |

---

## 5. AI Research & Fact Provenance Boundaries

Kaytiee explicitly separates four distinct concepts:

1. **Gemini Generation:** Generates structured research summaries, hooks, scripts, and captions from supplied inputs.
2. **Product Page Extraction:** **Not implemented.** `product_url` is passed only as text context; the page is not fetched or scraped.
3. **External Web Research:** **Not implemented.** Gemini does not browse the web to verify pricing, specs, warranty, or reviews.
4. **Verified Product Facts:** Only facts explicitly provided by the operator with a valid `source_url` may remain `verified`. Any AI-claimed fact without operator provenance is automatically downgraded to `unverified`, and missing commercial fields remain `unavailable`.

---

## 6. Running the Optional Live Gemini Test

Unit tests never require a real API key. To run the optional live smoke test (`1` request cap):

```powershell
$env:KAYTIEE_LIVE_GEMINI_API_KEY="your-key-here"
python -m pytest tests\test_ai_providers.py -k test_optional_live_gemini_api -v
Remove-Item Env:KAYTIEE_LIVE_GEMINI_API_KEY
```
