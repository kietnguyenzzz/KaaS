# Development Plan — KaaS AI Creative Studio

Phases are executed sequentially. No phase is marked complete until its deliverables are
implemented and verified with automated tests.

Strategic direction: **Local-first, Cloud-ready**.

---

## Phase 0 — Environment Audit (`Completed`)
- Verified authorized workspace, hardware (i5-12500H, 24 GB RAM, RTX 2050), Windows 11 26H2,
  Python 3.14.5, FFmpeg 8.1.2, NVENC vs `libx264` benchmark, and Smart App Control policy.
- Documented in [ENVIRONMENT_AUDIT.md](ENVIRONMENT_AUDIT.md).

## Phase 1 — Project Foundation (`Completed`)
- Git repo (`main`), `.venv`, `pyproject.toml`, `.env.example`, centralized `Settings`, JSON
  logging with secret redaction and `WinError 32` guard, path safety, domain models (`Product`,
  `ProductFact`, `ContentProject`), 8-state human-approval review workflow, and `healthcheck` CLI.

## Phase 2 — First Working Video Pipeline (`Completed`)
- Implemented `app/kaytiee/modules/video/` (`schemas.py`, `paths.py`, `command.py`, `validator.py`,
  `pipeline.py`) and `python -m kaytiee render`.
- Renders vertical `1080x1920`, `30 FPS`, H.264/AAC MP4 with `h264_nvenc` + conditional CPU
  `libx264` fallback, UTF-8 Vietnamese `.srt` burning, Unicode/space Windows path handling,
  independent `ffprobe` validation, and atomic temp-to-final publish.
- Verified with real rendered MP4 (`storage/exports/phase2_demo.mp4`).

## Phase 3 — AI Content Engine (`Completed`)
- Implemented provider-agnostic `AIProvider` interface (`MockAIProvider` offline +
  `GeminiAIProvider` over Interactions REST API with `SecretStr`, timeout, bounded retries, and
  per-run request budget — zero extra dependencies).
- Implemented versioned Vietnamese (`vi`) & English (`en`) prompt templates (`prompts.py`).
- Implemented CLI/Web-independent content use cases (`service.py`): research, verified vs
  unverified facts (blocking AI self-verification), hooks, script, CTA, affiliate disclosure, and
  platform-specific captions (TikTok, Facebook, YouTube Shorts, Threads).
- Implemented `ContentPackage` -> `RenderJob` bridge (`bridge.py`) enforcing human approval, plus
  CLI `generate` and `review` commands and `--package` integration on `render`.

## Phase 4 — Local Web Dashboard & Review UI (`Implemented — initial local MVP`)
**Goal:** Provide a local browser interface (`localhost`) backed by FastAPI REST API reusing Phase
1–3 use cases directly, without duplicating business logic.
- FastAPI REST API (`app/kaytiee/api/`) exposing endpoints for healthcheck, content generation,
  content package inspection/editing, human approval/rejection, and job-based video rendering.
- Local SQLite persistence for projects, content packages, and background render job status.
- Lightweight background render job manager (local worker implementing `JobRunner`, upgradeable
  to cloud queue).
- Responsive frontend (recommended: React + Vite + TypeScript communicating over REST JSON,
  decoupled from Python backend so it can deploy to static/cloud hosting later).

## Phase 5 — Creative Studio, Expressive Voice & Studio Media Pipeline (`Completed — Local MVP Verified`)
- Audited Local Skills Registry (`app/kaytiee/skills/`, 18 `SKILL.md` definitions + `SkillToGeminiCompiler`).
- Universal Character Studio (`character_library.py`, SVG sheets, FK skeleton, anti-aliased 2D rasterizer).
- Expressive Voice Engine (`GeminiTTSProvider` with `speech_metadata` + offline `WindowsSAPITTSProvider`).
- 5-stage Studio Media Pipeline (`providers/media/image.py`, `providers/media/video.py`, `modules/video/assembler.py`) supporting `vector`, `keyframe_motion`, and `omni_video` (`gemini-omni-1.2-flash`), Upper-Third Hook Banner, safe-zone Vietnamese subtitles, Local Background Cache (`storage/assets/backgrounds/`), and graceful 429 fallback for Gemini Free Tier.
- Automated Video QA (`ffprobe` + `blackdetect` + `volumedetect`).

## Phase 6 — Durable Queue, Series Continuity & Affiliate Analytics (`Planned`)
- SQLite-backed durable worker queue replacing `FastAPI BackgroundTasks`.
- Multi-episode Series Continuity & Long-form -> Shorts editorial adaptation.
- Affiliate link/UTM tracking, campaign mapping, order/commission CSV import, and factual reporting.

## Phase 7 — Cloud Deployment & Scaling (`Future`)
- Swap local adapters behind `BlobStore` / `JobRunner` / repository interfaces for cloud storage,
  PostgreSQL, and hosted workers once local MVP business workflows are proven.

## Phase 4 — Local Web Dashboard & API (`Implemented — initial local MVP`)
- FastAPI application reuses Phase 1–3 use cases for content generation, package inspection,
  human review, and approved-package rendering.
- Responsive local dashboard provides project overview, content generation, package review,
  and render job status.
- SQLite stores render-job lifecycle; ContentPackages remain validated JSON files for compatibility
  with the existing CLI workflow.
- Dashboard binds to `127.0.0.1` only and rejects non-local Host / cross-origin requests.
- Initial MVP uses FastAPI BackgroundTasks for single-machine rendering. It is not a multi-user
  or production deployment and does not yet include a durable worker process or user accounts.
