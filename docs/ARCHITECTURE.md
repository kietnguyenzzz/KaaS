# Architecture — KaaS AI Creative Studio

Status: **Full Local Creative Studio MVP Implemented & Verified** (Foundation + Video Pipeline + AI Content Engine + Character & Animation Studio + Expressive Voice + Studio Media Pipeline + Local Web Dashboard).  
Strategic direction: **Local-first, Cloud-ready**.

---

## 1. Architectural Principles

- **Local-first execution:** Runs fully on a personal Windows 11 machine using Python, FFmpeg,
  and local storage. No Docker, cloud service, or paid API is required for local operation.
- **Cloud-ready boundaries:** Domain models and application use cases never depend on CLI,
  FastAPI, or a specific AI vendor, allowing future migration to Web API, object storage
  (S3/GCS), PostgreSQL, or cloud workers without rewriting business logic.
- **No fabricated product claims:** Every `ProductFact` carries explicit `InformationStatus`
  provenance. AI output is post-processed so AI can never self-verify facts lacking a
  user-supplied `source_url`.
- **Mandatory human approval:** The 8-state review workflow requires `ActorKind.HUMAN` to
  approve, request changes, or publish. Production render jobs generated from a `ContentPackage`
  require `ReviewStatus.APPROVED` by default.
- **Windows-safe by default:** `pathlib.Path`, explicit log handler shutdown (`WinError 32`),
  `python -m` invocation (Smart App Control safe), and fixed `list[str]` subprocess arguments.

---

## 2. Layered Separation of Concerns

| Layer | Implemented Packages | Responsibility |
|---|---|---|
| **Domain** | `app/kaytiee/models/`, `app/kaytiee/core/errors.py` | `Product`, `ProductFact` provenance, `ContentProject`, 8-state review state machine, domain exceptions. |
| **Application** | `app/kaytiee/modules/content/` (`schemas`, `prompts`, `service`, `bridge`), `app/kaytiee/modules/video/` (`schemas`, `pipeline`), `app/kaytiee/services/environment.py` | Framework-independent use cases: AI content generation, fact provenance enforcement, human review transitions, ContentPackage-to-RenderJob bridge, video render orchestration. |
| **Infrastructure** | `app/kaytiee/providers/ai/` (`base`, `mock`, `gemini`, `factory`), `app/kaytiee/providers/media/` (`image`, `video`), `app/kaytiee/modules/voice/` (`providers`), `app/kaytiee/modules/video/` (`command`, `validator`, `qa`, `assembler`, `paths`), `app/kaytiee/core/` (`paths`, `logging`, `permissions`, `boundaries`), `app/kaytiee/config/settings.py` | External integrations and I/O: Gemini text/image/video/TTS REST APIs, offline Mock/SAPI/FFmpeg-motion fallbacks, local background cache (`storage/assets/backgrounds/`), FFmpeg/ffprobe execution, filesystem safety, JSON logging, settings. |
| **Presentation** | `app/kaytiee/cli/main.py`, `app/kaytiee/api/` (FastAPI REST API + Local Web Studio Dashboard) | Thin adapters parsing CLI/HTTP inputs, invoking Application use cases, exposing render modes (`vector`, `keyframe_motion`, `omni_video`), and closing resources. |

---

## 3. Data Flow (End-to-End)

```text
ProductInput
  │
  ▼  Application: modules/content/service.py  (uses versioned prompts + AIProvider)
ProductResearchResult (AI self-verification blocked; missing facts -> UNAVAILABLE)
  │
  ▼
VideoHooks -> VideoScript (CTA + Affiliate Disclosure) -> PlatformCaptions (4 platforms)
  │
  ▼
ContentPackage  [ReviewStatus = READY_FOR_REVIEW]
  │
  ▼  Human Gate: review_content_package (ActorKind.HUMAN -> APPROVED)
  │
  ▼  Bridge: modules/content/bridge.py (build_render_job_from_package)
RenderJob
  │
  ▼  Video Pipeline: modules/video/pipeline.py (FFmpeg NVENC/libx264 -> ffprobe -> atomic replace)
Validated 1080x1920 30fps H.264/AAC MP4
```

Notice that `providers/ai/` has **zero imports** from `modules/video/` or FFmpeg, and
`modules/content/service.py` has **zero imports** from `cli/`.

---

## 4. Cloud-Ready Extension Points

- **AI Provider (`providers/ai/base.py::AIProvider`):** Swap `MockAIProvider`, `GeminiAIProvider`,
  or future OpenAI/Anthropic/local providers via `Settings.ai_provider`.
- **Storage (`core/boundaries.py::BlobStore`):** Local workspace paths today; future cloud object
  storage adapter (S3/GCS/R2) without changing content/video use cases.
- **Execution (`core/boundaries.py::JobRunner`):** Synchronous local calls today; future
  background job queue for Phase 4 Web Dashboard and cloud workers.
- **Persistence:** JSON project files in `storage/projects/` today; SQLite (local) / PostgreSQL
  (cloud) repository layer planned alongside Phase 4/6.

## 5. Phase 4 Local Web Adapter

`app/kaytiee/api/` is a presentation adapter only. It calls the same content-generation,
review, package-bridge, and render use cases as the CLI. It does not reimplement domain rules.
The dashboard is served from packaged static assets. ContentPackages remain JSON files to keep
CLI compatibility; render-job lifecycle metadata is stored in `storage/kaytiee.sqlite3`.
The initial local worker uses FastAPI BackgroundTasks, so a process restart can interrupt an
in-flight render. This is intentionally a local MVP boundary; Phase 5 should replace it with a
recoverable worker/job queue before any always-on or multi-user deployment.
