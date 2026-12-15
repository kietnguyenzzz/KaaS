# KaaS — AI Creative Studio

*(Repository directory: `kaytiee-ai-affiliate-studio`, Python package: `kaytiee`)*

**Local-first, Cloud-ready** multi-style faceless video & affiliate production platform powered by **Gemini 4 Hydrogen**, **Gemini 3.8 Flash TTS**, **Nano Banana Image / Gemini Omni 1.2 Flash Video**, **Audited Local Skills**, **Universal Character Studio**, and **FFmpeg 8.1+**.

> **Implementation Status Matrix (Verified on Local Windows 11, Python 3.14.5, FFmpeg 8.1.2):**
> - **Dark-First Web Studio UI (`#090A0D` Graphite Default, 7 Destinations, Optional Light Theme):** `Implemented` & `Integration Tested` (Home, Create Studio, Projects, Reference Library, Assets, Review & Exports, BYOK Settings).
> - **Real Video Duration Control (15s–10m Presets + Custom + Drift-Free Allocation + QA Check):** `End-to-End Verified` offline (30s Storytelling render verified via `ffprobe` within `±2.0s` tolerance).
> - **Reference Video Studio & Persistent Style Profiles:** `End-to-End Verified` (`ffprobe` validation, 6-frame FFmpeg sampling, 3×2 contact sheet, color/lighting/pacing extraction, persistent CRUD & reuse in new Storyboards; technical analysis — not model training).
> - **BYOK Provider, Dynamic Model Discovery, Custom Models & Web Skills Manager:** `Implemented` & `Integration Tested` (`Windows Credential Manager` + Env fallback; zero plaintext secrets; non-billing `GET /models` discovery; live `SKILL.md` CRUD).
> - **Durable SQLite Render Queue & Worker (`kaytiee worker` + FastAPI lifespan worker):** `End-to-End Verified` (Crash recovery, stages, progress, cancel, retry, MP4 streaming & download).
> - **1-Click Windows 11 Ops Scripts (`setup.ps1`, `start.ps1`, `stop.ps1`, `diagnose.ps1`, `setup.bat`, `start.bat`):** `Implemented`.
> - **Pillar A (Storytelling & 2D Animation) & Pillar B (Affiliate):** Offline `vector` (`offline_preview`) `End-to-End Verified`; live `keyframe_motion` / `omni_video` / `Gemini TTS` (`ai_production`) `Unit Tested` (require customer BYOK Gemini quota).
> - **Commercial Distribution Note:** Source is self-hosted, single-owner BYOK; commercial licensing requires owner authorization before redistribution.

## Requirements (Windows)

- Python 3.12+ (developed on 3.14.5)
- FFmpeg + ffprobe on `PATH` (gyan.dev full build 8.1.2 verified)
- Optional: NVIDIA GPU with NVENC (CPU `libx264` fallback is automatic)
- Optional: Gemini API key (`KAYTIEE_GEMINI_API_KEY`) only when using `--provider gemini`

## Setup (PowerShell)

```powershell
cd C:\Users\AsusVivobook\Projects\kaytiee-ai-affiliate-studio
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
Copy-Item .env.example .env   # optional; defaults work offline with MockAIProvider
```

> [!IMPORTANT]
> On this machine Smart App Control blocks unsigned console-script launchers such as
> `pip.exe` and `pytest.exe`. Always invoke tools through the interpreter:
> `python -m pip`, `python -m pytest`, `python -m ruff`, `python -m kaytiee`.

## Usage

### 1. Environment Healthcheck

```powershell
.\.venv\Scripts\python.exe -m kaytiee healthcheck
.\.venv\Scripts\python.exe -m kaytiee healthcheck --json --no-gpu-test
```

### 2. Generate Structured Affiliate Content (Offline Mock or Gemini)

```powershell
# Offline with MockAIProvider (default — zero API cost)
.\.venv\Scripts\python.exe -m kaytiee generate `
  --product-name "Bàn phím cơ Keychron K2" `
  --niche "technology" `
  --language vi `
  --save "storage\projects\keychron_k2.json"

# With Gemini API (requires KAYTIEE_GEMINI_API_KEY in .env or environment)
.\.venv\Scripts\python.exe -m kaytiee generate `
  --product-name "Bàn phím cơ Keychron K2" `
  --provider gemini `
  --save "storage\projects\keychron_k2.json"
```

### 3. Human Review & Approval

```powershell
.\.venv\Scripts\python.exe -m kaytiee review `
  --package "storage\projects\keychron_k2.json" `
  --action approve `
  --reviewer "owner" `
  --note "Đã đối chiếu nguồn thông tin"
```

### 4. Render Vertical 1080x1920 MP4

```powershell
.\.venv\Scripts\python.exe -m kaytiee render `
  --package "storage\projects\keychron_k2.json" `
  --asset "storage\temporary\phase2_sample\ảnh sản phẩm.png" `
  --asset-duration 4 `
  --audio "storage\temporary\phase2_sample\giọng đọc.wav" `
  --subtitle "storage\temporary\phase2_sample\phụ đề tiếng việt.srt" `
  --output "storage\exports\keychron_k2.mp4" `
  --encoder auto
```

## Development

```powershell
.\.venv\Scripts\python.exe -m pytest -v
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m ruff format --check .
```

## Layout

```text
app/kaytiee/
  cli/        Presentation: argparse CLI (`healthcheck`, `generate`, `review`, `render`)
  config/     Settings (env vars KAYTIEE_*, SecretStr API keys, optional .env)
  core/       Errors, structured JSON logging, path safety, cloud-ready protocols
  models/     Domain: Product/ProductFact, ContentProject, 8-state review workflow
  modules/
    content/  Application: AI Content Engine schemas, prompts, use cases, video bridge
    video/    Application/Infra: FFmpeg command builder, ffprobe validator, render pipeline
  providers/
    ai/       Infrastructure: AIProvider interface, MockAIProvider, GeminiAIProvider, factory
  services/   Environment validation (Python, FFmpeg/ffprobe, NVENC, disk)
tests/        Pytest suite (unit + integration)
docs/         Audit, architecture, plan, workflow, API integration, troubleshooting
storage/      Runtime data (git-ignored, created on demand)
```

## Docs

- [Environment audit](docs/ENVIRONMENT_AUDIT.md)
- [Architecture](docs/ARCHITECTURE.md)
- [Development plan](docs/DEVELOPMENT_PLAN.md)
- [Workflow design](docs/WORKFLOW_DESIGN.md)
- [API integration](docs/API_INTEGRATION.md)
- [Troubleshooting](docs/TROUBLESHOOTING.md)

### 5. Local Web Dashboard (Phase 4 MVP)

Install the optional web dependencies once:

```powershell
python -m pip install -e ".[dev,web]"
```

Start the dashboard (it binds to loopback only):

```powershell
python -m kaytiee web
```

Open `http://127.0.0.1:8000`. The dashboard includes:
- **AI Studio & Product Library:** Product URL extraction (SSRF-protected redirect validation, JSON-LD/OpenGraph/Twitter/Canonical + conflict detection), Gemini content generation, evidence provenance.
- **Character & Animation Studio:** Universal Character Studio (Stickman, Human Cartoon, Chibi, Animal/Cat/Bear Mascot, Robot, Custom), 6-expression SVG Character Sheet, 15-pose FK skeleton animation across `9:16` / `16:9` / `1:1`, multi-character scenes, and all 6 video styles.
- **Voice Studio:** Expressive Voice Engine powered by **Gemini 3.8 Flash TTS** (`speech_metadata` emotion & delivery style) with real playable WAV preview and offline Windows SAPI fallback.
- **Review Center & Render Queue:** Mandatory Human Review before production rendering, FFmpeg audio mastering (`loudnorm` + `sidechaincompress`), auto-synced UTF-8 subtitles, thumbnails, and automated Video QA (`ffprobe` + `blackdetect` + `volumedetect`).

### 6. CLI — Audited Skills & Multi-Style Studio Rendering

```powershell
# List all registered local audited skills
.\.venv\Scripts\python.exe -m kaytiee skills

# Mode 1: Vector 2D Offline (zero API cost, anti-aliased)
.\.venv\Scripts\python.exe -m kaytiee animate `
  --topic "Quy tac 2 phut giup het tri hoan" `
  --style stickman_explainer `
  --character kay_explainer `
  --aspect-ratio 9:16 `
  --render-mode vector `
  --provider mock `
  --output "storage\exports\demo_vector.mp4" `
  --allow-draft

# Mode 2: Studio Keyframe + Motion + Upper-Third Hook Banner
# (Uses Gemini Image on Paid Tier, or falls back cleanly to storage\assets\backgrounds\ / rasterizer on Free Tier 429)
.\.venv\Scripts\python.exe -m kaytiee animate `
  --topic "Quy tac 2 phut giup het tri hoan" `
  --style stickman_storytelling `
  --character kay_explainer `
  --render-mode keyframe_motion `
  --hook-banner "QUY TAC 2 PHUT!" `
  --voice-profile vi_energetic_kore `
  --provider gemini `
  --output "storage\exports\demo_studio_motion.mp4" `
  --allow-draft

# Mode 3: Gemini Omni 1.2 Flash Real AI Animation (Paid Tier, auto-fallback to FFmpeg motion)
.\.venv\Scripts\python.exe -m kaytiee animate `
  --topic "Quy tac 2 phut giup het tri hoan" `
  --style stickman_storytelling `
  --character kay_explainer `
  --render-mode omni_video `
  --hook-banner "QUY TAC 2 PHUT!" `
  --voice-profile vi_energetic_kore `
  --provider gemini `
  --output "storage\exports\demo_studio_omni.mp4" `
  --allow-draft
```

> [!TIP]
> **Local Background Cache (Free Tier Workflow):** Drop any `.png`, `.jpg`, or `.webp` scenes into `storage\assets\backgrounds\` (e.g. `cozy_bedroom_night.jpg`, `modern_office_desk.png`). When Gemini Image hits Free Tier 429, KaaS automatically matches the best background by scene keywords or deterministic round-robin.

API documentation is available at `http://127.0.0.1:8000/api/docs`.
