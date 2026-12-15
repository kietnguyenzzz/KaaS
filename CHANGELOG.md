# Changelog

All notable changes to Kaytiee AI Affiliate Studio are documented in this file.

## [Unreleased]

### KaaS Productization — BYOK, Durable SQLite Queue & Light SaaS Studio UI
- Added secure BYOK credential storage abstraction (`app/kaytiee/core/credentials.py`) using native
  Windows Credential Manager (`advapi32.dll` DPAPI) with environment-variable fallback and zero
  plaintext storage in SQLite/JSON/frontend.
- Added honest BYOK Provider Registry (`app/kaytiee/providers/registry.py`) and API routes
  (`/api/providers`, `/api/providers/{id}/credential`, `/api/providers/{id}/config`,
  `/api/providers/{id}/test`, `/api/usage`, `/api/reviews`).
- Upgraded `LocalStore` SQLite schema with safe migrations for durable render jobs, usage ledger,
  non-secret provider preferences, and human review audit records.
- Replaced ephemeral FastAPI `BackgroundTasks` with a durable single-concurrency SQLite worker
  (`app/kaytiee/services/job_worker.py` + `python -m kaytiee worker`) supporting crash recovery,
  stage/progress tracking, cancellation, retry, and safe MP4/thumbnail streaming (`/api/renders/{id}/download`).
- Redesigned the web application (`app/kaytiee/api/static/`) into **KaaS — AI Creative Studio**:
  light-first SaaS UI (optional dark theme), Vietnamese default, simplified 6-destination navigation
  (Trang chủ, Tạo video, Dự án, Tài nguyên, Duyệt & Xuất bản, Cài đặt), guided Storytelling &
  Affiliate creation wizards with progressive disclosure, real audio/video previews, and zero fake metrics.
- Added comprehensive acceptance tests (`tests/test_kaas_productization.py`) and GitHub Actions CI
  workflow (`.github/workflows/ci.yml`).

### Phase 3 — AI Content Engine (Local-first, Cloud-ready)
- Added provider-agnostic `AIProvider` interface (`app/kaytiee/providers/ai/`), offline
  `MockAIProvider`, `GeminiAIProvider` (Interactions REST API via stdlib `urllib`, `SecretStr` key
  handling, `x-goog-api-key` header, timeout, bounded retries, and per-run request budget), and
  provider factory.
- Added AI error hierarchy (`AIError`, `AIAuthError`, `AIRateLimitError`, `AINetworkError`,
  `AIResponseError`) and minimal cloud-ready protocols (`BlobStore`, `JobRunner`).
- Added versioned Vietnamese (`vi`) and English (`en`) prompt templates
  (`app/kaytiee/modules/content/prompts.py`) with anti-hallucination constraints.
- Added CLI/Web-independent content generation use cases (`app/kaytiee/modules/content/service.py`)
  covering research, fact provenance enforcement (blocking AI self-verification), hooks, scripts,
  CTA, affiliate disclosures, and platform-specific captions (TikTok, Facebook, YouTube Shorts,
  Threads).
- Added `ContentPackage` -> `RenderJob` bridge (`app/kaytiee/modules/content/bridge.py`) enforcing
  human approval before production rendering, plus CLI `generate`, `review`, and `render --package`.
- Added unit and end-to-end integration tests for AI providers, prompts, provenance guards, secret
  redaction, and `generate -> review -> render` flow.
- Updated `README.md`, `docs/ARCHITECTURE.md`, `docs/DEVELOPMENT_PLAN.md`, and added
  `docs/API_INTEGRATION.md`.

### Phase 2 — First Working Video Pipeline
- Added video exception classes (`VideoError`, `VideoInputError`, `EncoderError`,
  `FFmpegRenderError`, `VideoValidationError`).
- Added `app/kaytiee/modules/video/` (`schemas.py`, `paths.py`, `command.py`, `validator.py`,
  `pipeline.py`) for local `1080x1920`, `30 FPS`, H.264/AAC MP4 rendering with `h264_nvenc`,
  conditional CPU `libx264` fallback, UTF-8 Vietnamese SRT burning, `ffprobe` validation, and
  atomic temp-to-final output.
- Added CLI `python -m kaytiee render` command and unit + real FFmpeg integration tests.

## [0.1.0] - 2026-12-13

### Phase 0 — Environment Audit
- Audited Windows 11 26H2, Python 3.14.5, Git 2.54.0, FFmpeg 8.1.2, RTX 2050 (driver 616.92),
  NVENC vs CPU `libx264` encode performance, Smart App Control constraints, and disk space.
- Recorded verified findings in `docs/ENVIRONMENT_AUDIT.md`.

### Phase 1 — Project Foundation
- Initialized Git repository (`main`) and Python virtual environment (`.venv`) with `pyproject.toml`.
- Added centralized `pydantic-settings` configuration (`kaytiee.config.settings`) and `.env.example`.
- Added structured JSON logging with secret redaction and Windows-safe handler shutdown
  (`kaytiee.core.logging`).
- Added filesystem path safety validation (`kaytiee.core.paths`).
- Added core domain models (`Product`, `ProductFact`, `ContentProject`) with data provenance checks
  and an 8-state content review workflow enforcing human-only approval/publishing
  (`kaytiee.models.*`).
- Added environment validation service (`kaytiee.services.environment`) and CLI entry point
  `python -m kaytiee healthcheck` (`kaytiee.cli.main`).
- Added automated test suite (`tests/`, 91 test cases) and Ruff lint/format configuration.
- Added documentation: `README.md`, `docs/ENVIRONMENT_AUDIT.md`, `docs/ARCHITECTURE.md`,
  `docs/DEVELOPMENT_PLAN.md`, `docs/WORKFLOW_DESIGN.md`, `docs/TROUBLESHOOTING.md`.
