<div align="center">

# 🎬 KaaS — AI Creative Studio

**Self-Hosted, BYOK Multi-Style AI Video Production & Affiliate Content Studio**

[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-Web%20Studio-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![FFmpeg](https://img.shields.io/badge/FFmpeg-8.1%2B%20%7C%20NVENC%20%2F%20x264-007808?logo=ffmpeg&logoColor=white)](https://ffmpeg.org/)
[![BYOK](https://img.shields.io/badge/Model-BYOK%20(Bring%20Your%20Own%20Key)-6366F1)](#byok-model-routing)
[![Tests](https://img.shields.io/badge/Pytest-264%2B%20Passing-10B981)](#testing--verification)

*Turn an idea or a product URL into a complete, human-approved MP4 video with custom uploaded characters, manual environments, expressive AI voice-over, Vietnamese UTF-8 subtitles, and transparent per-step logs — using your own Google AI Studio API key.*

[Quick Start](#-quick-start-windows--powershell) · [Features](#-core-capabilities) · [Architecture](#-architecture--pipeline) · [BYOK Models](#-byok-model-routing) · [User Guide (PDF)](app/kaytiee/api/static/kaas-user-guide.pdf) · [Docs](docs/ARCHITECTURE.md)

</div>

---

## ✨ Why KaaS?

Most AI video tools lock you into opaque subscriptions, silently fall back to low-quality templates, or hallucinate product claims. **KaaS (Kaytiee AI Creative Studio)** is built around four strict principles:

1. **Bring Your Own Key (BYOK):** Connect your own Google AI Studio API key (stored in Windows Credential Manager or `.env`, never in plaintext DB/localStorage). Sync real model IDs directly from `GET /models` and test all 4 capabilities (`TEXT`, `IMAGE`, `VIDEO`, `TTS`) with zero generation quota.
2. **Upload-First Character & Environment Lock:** Upload **1–6 reference images** (PNG with transparency, JPG, WEBP) for your original characters and upload manual **environment/background** images so AI renders consistent scenes instead of generic stock templates.
3. **Truthful Execution & Zero Silent Fallbacks:** Clear separation between **A. Local Vector Animation (Offline SVG 24fps)**, **B1. AI Keyframe Motion (Image AI + FFmpeg Camera)**, and **B2. AI Video Generation (Veo / Gemini Omni)**. Every render job exposes its real model IDs and step-by-step `pipeline_log`.
4. **Anti-Hallucination Affiliate Engine + Commercial Credit Ledger:** Safe SSRF-protected product URL extraction with fact provenance (`Verified` vs `AI Inferred`), 1-click **Affiliate → Video**, bulk cleanup, and a built-in **Credit Wallet & Auto-Refund Ledger** ready for SaaS monetization.

---

## 🚀 Core Capabilities

| Pillar | What It Does |
| :--- | :--- |
| **Storytelling & 2D Animation** | Separate **Content Mode** (`Storytelling` vs `Explainer`) & **Visual Style** (`2D Cartoon`, `Anime-inspired`, `Storybook`, `Chibi`, `Stickman`, `Custom`), duration planner (`15s`–`10m`), inline scene editor (narration, duration, character action, environment), continuity validation. |
| **Upload-First Character Studio** | Drag & drop 1–6 validated PNG/JPG/WEBP images (`≤ 5 MB/file`), primary reference selection, per-character asset ownership, independent duplication, quick `+ Import Character` modal inside Create Studio. |
| **Environment Reference Lock** | Upload custom background/environment images (`Assets → Backgrounds`) and attach them alongside character references so AI matches lighting, perspective, and mood. |
| **Affiliate Video Production** | SSRF-hardened product URL extraction (JSON-LD, OpenGraph, meta), strict fact provenance, affiliate disclosure, multi-platform hooks/captions, and **1-click Affiliate → MP4 Video**. |
| **Reference Video Intelligence** | Upload MP4/MOV/WEBM or import direct URL / YouTube metadata → extract visual palette, pacing & lighting into reusable **Style Profiles** strictly isolated from source video topics. |
| **Expressive Voice & Subtitles** | Supports both **Gemini 2.5 TTS** (`generateContent` PCM→WAV) and **Gemini 3.8 TTS** (`/interactions`), offline Windows SAPI preview fallback, and UTF-8 Vietnamese subtitle burn-in. |
| **Durable Render Queue & QA** | SQLite/MySQL-backed background worker (`kaytiee worker` + FastAPI lifespan), NVENC → `libx264` auto-fallback, `ffprobe` QA validation, atomic MP4 replacement, bulk queue/project cleanup. |
| **Commercial Credit Readiness** | Toggle between `byok_free` (self-hosted) and `credit_enforced` (pre-render credit check `HTTP 402`, atomic deduction, **automatic idempotent 100% refund** on render failure or cancel). |

---

## 🧠 Architecture & Pipeline

```mermaid
flowchart LR
  A["Idea / Product URL\n+ Uploaded Character & BG"] --> B["BYOK Gemini TEXT\nStoryboard / Affiliate Pkg"]
  B --> C["Inline Scene Editor\n& Human Approval Gate"]
  C --> D{"Render Mode"}
  D -->|A. Offline| E["Local Vector FK\nSVG 24fps (0 quota)"]
  D -->|B1. Keyframe AI| F["Gemini Image AI\n+ FFmpeg Zoom/Pan"]
  D -->|B2. Video AI| G["Gemini Image AI\n+ Veo / Omni Video"]
  E --> H["Expressive TTS + SRT\n+ FFmpeg Master MP4"]
  F --> H
  G --> H
  H --> I["ffprobe QA + Pipeline Log\n+ Download / Review"]
```

---

## 🔑 BYOK Model Routing

KaaS routes each capability directly to the exact model ID selected in **Settings → BYOK** (persisted in SQLite/MySQL across restarts):

| Capability | Supported API Endpoints | Example Models |
| :--- | :--- | :--- |
| **TEXT** | `/v1/interactions` & `/v1beta/models/{id}:generateContent` | `gemini-4-hydrogen`, `gemini-2.5-flash`, `gemini-2.5-pro` |
| **IMAGE** | `/v1beta/interactions` & `/v1beta/models/{id}:generateContent` | `gemini-2.5-flash-image`, `gemini-nano-banana-2.1` |
| **VIDEO** | `/v1/interactions` & `/v1beta/models/{id}:predictLongRunning` (LRO polling) | `veo-2.0-generate-001`, `gemini-omni-1.2-flash` |
| **TTS** | `/v1beta/interactions` & `/v1beta/models/{id}:generateContent` (PCM→WAV) | `gemini-2.5-flash-preview-tts`, `gemini-3.8-flash-tts` |

> **Tip:** Click **"Đồng bộ từ API"** in **Settings → BYOK** to fetch the live model list available on your Google AI Studio key, then click **"Kiểm tra kết nối (Miễn phí)"** to verify each of the 4 capabilities individually (0 generation quota).

---

## 💻 Quick Start (Windows / PowerShell)

### Prerequisites
- **Python 3.12+** (verified on Python `3.14.5`)
- **FFmpeg & ffprobe** on `PATH` (verified on FFmpeg `8.1.2`; optional NVIDIA NVENC GPU with automatic CPU `libx264` fallback)
- **Optional:** Google AI Studio API Key (`KAYTIEE_GEMINI_API_KEY`) for real AI generation

### 1. Install & Configure

```powershell
git clone https://github.com/<your-username>/kaytiee-ai-affiliate-studio.git
cd kaytiee-ai-affiliate-studio

python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
Copy-Item .env.example .env
```

> **Windows Smart App Control note:** Always invoke Python tools via `.\.venv\Scripts\python.exe -m <module>` (`pip`, `pytest`, `ruff`, `kaytiee`).

### 2. Launch the Web Studio

```powershell
.\.venv\Scripts\python.exe -m kaytiee web --port 8000
```

Open **`http://127.0.0.1:8000`** in your browser. A built-in **Hướng dẫn (PDF)** button is pinned in the bottom-right corner of the web interface for end users.

### 3. Optional: Public Domain Hosting & Database
- **Public domain:** By default KaaS only accepts `127.0.0.1` / `localhost`. When deploying behind Nginx/Caddy/Cloudflare, set `KAYTIEE_ALLOWED_HOSTS=studio.yourdomain.com` in `.env`.
- **MySQL support:** Defaults to local SQLite (`storage/kaytiee.sqlite3`). To use MySQL (e.g. Laragon / managed MySQL), set `KAYTIEE_DATABASE_URL=mysql+pymysql://user:pass@127.0.0.1:3306/kaas_db`.

---

## 🖥️ CLI Usage

```powershell
# Environment diagnostics (Python, FFmpeg, ffprobe, NVENC, disk)
.\.venv\Scripts\python.exe -m kaytiee healthcheck --no-gpu-test

# Generate structured Affiliate content package
.\.venv\Scripts\python.exe -m kaytiee generate --product-name "Keychron K2" --niche technology --language vi --save storage\projects\k2.json

# Human approval gate
.\.venv\Scripts\python.exe -m kaytiee review --package storage\projects\k2.json --action approve --reviewer owner --note "Verified facts"

# Run standalone durable render worker
.\.venv\Scripts\python.exe -m kaytiee worker
```

---

## 🛡️ Security & Integrity Guarantees

- **Zero Plaintext Secret Storage:** API keys are stored in OS Credential Manager (`WindowsCredentialStore`) or environment variables — never written to SQLite/MySQL, JSON files, logs, or frontend `localStorage`.
- **Strict Binary Upload Validation:** Pure-Python magic-byte and structural validation for PNG (IHDR CRC + zlib scanline + alpha), JPEG (SOI/SOF/SOS/EOI), and WEBP (RIFF/VP8/VP8L/VP8X) — blocks SVG/HTML/EXE/corrupted payloads and enforces per-character ownership & path traversal protection.
- **SSRF Defense:** External product URLs and reference video URLs validate DNS resolution and every redirect hop against private/loopback/link-local IP ranges.
- **Human-in-the-Loop:** No auto-publishing; every production render requires explicit approval.

---

## 🧪 Testing & Verification

```powershell
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m ruff format --check .
.\.venv\Scripts\python.exe -m pytest -q
```

---

## 📂 Project Structure

```text
app/kaytiee/
├── api/            FastAPI routes, multipart streaming parser, SQLite/MySQL LocalStore, Vanilla ES6 SPA + PDF Guide
├── cli/            CLI entrypoints (`web`, `worker`, `healthcheck`, `generate`, `review`, `render`)
├── config/         Pydantic settings (`KAYTIEE_*` env vars, `SecretStr`, `allowed_hosts`)
├── core/           Errors, secret-redacting logger, OS credential store, path safety, permissions
├── db/             SQLite + MySQL connection & migration helpers
├── models/         Domain schemas (ProductFact provenance, 8-state Review workflow)
├── modules/
│   ├── animation/  Character Library, binary image validator, Storyboard engine, SVG skeleton renderer
│   ├── content/    Affiliate URL extractor, Product Library, ContentPackage service
│   ├── reference/  Reference video analyzer, URL importer, isolated Style Profiles
│   ├── video/      Studio timeline assembler, FFmpeg commands, subtitles, audio mastering, ffprobe QA
│   └── voice/      Gemini 2.5 / 3.8 TTS & Windows SAPI providers
├── providers/      AI (Gemini, Mock), Media (Gemini Image, Veo/Omni Video, FFmpeg Motion), BYOK Registry
├── services/       DurableJobWorker (with auto-refund), environment healthcheck
└── skills/         Audited local `SKILL.md` registry & Skill-to-Gemini compiler
docs/               Architecture, workflow, API docs, and HTML source of the PDF User Guide
tests/              264+ automated unit & integration tests
```

---

## 🗺️ SaaS Roadmap (Multi-Tenant Public Hosting)

KaaS is ready out-of-the-box for **self-hosted personal/agency use** and includes the database & API foundation for **Credit-based monetization**. To launch a public multi-tenant SaaS:
- [ ] User authentication & per-user `account_id` / storage isolation (JWT / OAuth)
- [ ] Payment gateway webhooks (Stripe / SePay / VNPay) wired to `store.topup_credits()`
- [ ] Object storage (Cloudflare R2 / S3) for exported MP4s & distributed FFmpeg workers

---

## 📄 Documentation

- [User Guide (PDF)](app/kaytiee/api/static/kaas-user-guide.pdf) · [User Guide (HTML Source)](docs/kaas-user-guide.html)
- [Architecture Overview](docs/ARCHITECTURE.md)
- [Workflow Design](docs/WORKFLOW_DESIGN.md)
- [API Integration](docs/API_INTEGRATION.md)
