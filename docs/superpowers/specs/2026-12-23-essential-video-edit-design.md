# Essential Video Edit (Rough-Cut) Module — Design Specification

## 1. Intent & Why
Add a lightweight, reliable **rough-cut video editing** module to KaaS so both human editors (via the Web UI **Edit** tab) and AI workflows (via REST API / Python helpers) can trim, split, reorder, soft-delete, caption, mix audio, reframe, and render videos without leaving the local-first KaaS workspace. All final outputs remain gated behind Human Review (`READY_FOR_REVIEW`, never auto-published).

## 2. Goals, Non-Goals & Anti-Goals
- **Goals:**
  - Non-destructive `EditProject` JSON model persisted in SQLite/MySQL (`edit_projects` table).
  - Fast 1-pass FFmpeg filtergraph rendering for both Draft Preview (`540x960` for `9:16`) and Final (`1080x1920` for `9:16`, scaled cleanly for `16:9` / `1:1`).
  - Full reuse of existing `kaytiee.modules.video` (`command.py`, `validator.py`, `paths.py`, `schemas.py`), `core/paths.py`, `db/migrations.py`, `api/store.py`, and `services/job_worker.py`.
  - Clean zero-framework **Edit** tab in `app/kaytiee/api/static/` with Undo/Redo (`Ctrl+Z` / `Ctrl+Y`).
  - Green unit tests, real FFmpeg integration test, Ruff lint/format, and fixed `ci.yml` baseline from commit `d608c76`.
- **Non-Goals:**
  - CapCut-style keyframes, transitions, effects, multi-track compositing, or auto-publishing.
- **Anti-Goals:**
  - Duplicating FFmpeg encoder fallback/validation logic or breaking any existing API endpoints, CLI commands, or Human Review gates.

## 3. Constraints
- Always invoke Python tools via `.\.venv\Scripts\python.exe -m <tool>` (Windows Smart App Control).
- Never use `shell=True` in subprocess calls.
- Validate all media paths inside workspace root via `kaytiee.core.paths` / `kaytiee.modules.video.paths`.
- Never auto-publish; final renders land in `READY_FOR_REVIEW`.

## 4. Approaches Considered

### Render Pipeline
- **Option A — 1-Pass FFmpeg Filtergraph in `editor.py` (Selected):**
  Read `EditProject` JSON and compile a single FFmpeg `filter_complex` (`trim`/`atrim`/`setpts`/`atempo` + `concat` + scale/pad or scale/crop + Vietnamese `drawtext` hook banner + UTF-8 SRT subtitles + audio `amix`), reusing `command.py` encoder args/error detection and `validator.py` (`ffprobe`) validation.
  *Tradeoff:* Fast, atomic, exact A/V sync across speed changes, zero intermediate clip files; slightly more care needed when mixing clips that have/lack audio streams (handled via `anullsrc` fallback).
- **Option B — Multi-Pass Clip Export into `assembler.py` (Rejected):**
  Export each trimmed segment to a temp MP4 then feed into `assembler.py`.
  *Tradeoff:* Slower, heavier disk I/O, harder to keep timeline-synced captions and speed changes exact.

### Persistence
- **Option 1 — Versioned Migration `003` adding `edit_projects` table (Selected):**
  Add `edit_projects` to both `_SQLITE_MIGRATIONS` and `_MYSQL_MIGRATIONS` in `db/migrations.py` (plus `migrate_sqlite_to_mysql`), with CRUD methods in `LocalStore` (`api/store.py`).
- **Option 2 — Flat JSON files on disk (Rejected):**
  Doesn't align with SQLite/MySQL migration strategy already in `db/migrations.py`.

## 5. Architecture & Component Design

### 5.1 Schemas (`app/kaytiee/modules/video/edit_schemas.py`)
- `EditAspectRatio(StrEnum)`: `"9:16"`, `"16:9"`, `"1:1"` with resolution helpers:
  - Final: `9:16 -> 1080x1920`, `16:9 -> 1920x1080`, `1:1 -> 1080x1080`
  - Preview: `9:16 -> 540x960`, `16:9 -> 960x540`, `1:1 -> 540x540`
- `EditFitMode(StrEnum)`: `"fit"` (scale decrease + black pad) | `"fill"` (scale increase + center crop)
- `EditRenderMode(StrEnum)`: `"preview"` | `"final"`
- `EditSegment(BaseModel)`:
  - `id: str`, `source_path: str`, `start_ms: int >= 0`, `end_ms: int > start_ms`, `order: int >= 0`, `keep: bool = True`, `volume: float` (`0.0–2.0`, default `1.0`), `speed: float` (`0.5–2.0`, default `1.0`), `label: str | None = None`, `transcript_text: str | None = None`.
  - Validates allowed video/image extensions (`VIDEO_SUFFIXES`) and finite positive duration.
- `EditCaption(BaseModel)`: `id: str`, `start_ms: int >= 0`, `end_ms: int > start_ms`, `text: str` (UTF-8 Vietnamese).
- `EditAudioMix(BaseModel)`: `clip_volume: float = 1.0` (`0.0–2.0`), `bgm_path: str | None = None`, `bgm_volume: float = 0.15` (`0.0–2.0`), `voice_path: str | None = None`, `voice_volume: float = 1.0` (`0.0–2.0`).
- `EditFraming(BaseModel)`: `aspect_ratio: EditAspectRatio = "9:16"`, `fit_mode: EditFitMode = "fit"`.
- `EditProject(BaseModel)`: `id`, `title`, `status` (`"draft"` | `"READY_FOR_REVIEW"`), `segments: list[EditSegment]`, `hook_title: str = ""`, `captions: list[EditCaption] = []`, `audio: EditAudioMix`, `framing: EditFraming`, `source_render_job_id: str | None = None`, `last_preview_job_id: str | None = None`, `last_final_job_id: str | None = None`, `created_at`, `updated_at`.
  - Model validator ensures at least 1 segment exists when rendering (`keep=True` check enforced before render).

### 5.2 Video Editor Engine (`app/kaytiee/modules/video/editor.py`)
- **Timeline Operations (pure functions returning updated segment lists):**
  - `split_segment_at(segments, segment_id, split_ms)` — validates `start_ms < split_ms < end_ms`, splits into 2 contiguous segments, re-indexes `order`.
  - `toggle_segment_keep(segments, segment_id, keep=None)` — soft delete/restore.
  - `reorder_segments(segments, ordered_ids)` or `move_segment(segments, segment_id, direction)` — validates exact ID set and re-indexes `order`.
- **FFmpeg Filtergraph & Command Builder:**
  - `escape_drawtext_text(text)` — escapes `\`, `:`, `'`, `%`, `,`, `;`, `[`, `]` for FFmpeg `drawtext` (supports UTF-8 Vietnamese), plus optional `textfile=` support matching `assembler.py`.
  - `build_framing_filter(output, fit_mode)` — reuses `build_scale_pad_filter` for `fit`, or `scale=w:h:force_original_aspect_ratio=increase,crop=w:h,setsar=1,fps=...,format=...` for `fill`.
  - `build_edit_srt(captions)` — renders timed UTF-8 SRT cues synced to edited timeline.
  - `build_edit_filter_complex(...)`:
    - Per active (`keep=True`) segment: `trim=start=...:end=...,setpts=(PTS-STARTPTS)/speed` + framing; audio `atrim=start=...:end=...,asetpts=PTS-STARTPTS,atempo=speed,volume=seg_vol*clip_vol` (or `anullsrc` trimmed to segment duration if source clip has no audio stream).
    - `concat=n=K:v=1:a=1[vcat][acat]` (or `a=0` if no audio anywhere).
    - Optional top safe-zone `hook_title` via `drawtext` (UTF-8 Vietnamese font resolution).
    - Optional burned-in SRT subtitles via `subtitles=filename=...:charenc=UTF-8:force_style=...` (reusing `_SUBTITLE_STYLE` from `command.py`).
    - Optional audio mixing (`amix`) with `bgm_path` (`bgm_volume`, looped/trimmed to timeline duration) and `voice_path` (`voice_volume`).
  - `render_edit_project(project, settings, mode, output_path, ...)`:
    - Validates all media paths inside workspace via `validate_media_asset_path` / `validate_audio_path` / `resolve_output_video_path`.
    - Selects encoder (`h264_nvenc` with safe `libx264` fallback via `is_encoder_error` from `command.py`).
    - Writes atomic temp output, validates with `validate_video_output` (`ffprobe`), moves to final path, returns `RenderResult`.

### 5.3 Persistence & Worker
- `db/migrations.py`: bump `CURRENT_SCHEMA_VERSION = "003"`, add `edit_projects` table (`id`, `title`, `status`, `project_json`, `created_at`, `updated_at`) for SQLite and MySQL, and include `edit_projects` in `migrate_sqlite_to_mysql`.
- `api/store.py`: add `create_edit_project`, `get_edit_project`, `list_edit_projects`, `update_edit_project`, `delete_edit_project`.
- `services/job_worker.py`: handle `job_type == "edit_render"`; on `mode == "final"` success, update `EditProject.status = "READY_FOR_REVIEW"` and `last_final_job_id = job_id` (on `preview`, update `last_preview_job_id = job_id`).

### 5.4 REST API (`app/kaytiee/api/app.py`)
- `GET /api/edits` — list saved edit projects.
- `POST /api/edits` — create from local video path(s), uploaded file, or existing render job output; probes duration via `ffprobe` when `end_ms` is omitted.
- `GET /api/edits/{edit_id}` — fetch full `EditProject`.
- `PUT /api/edits/{edit_id}` — validate & save updated `EditProject`.
- `POST /api/edits/{edit_id}/render` — enqueue `preview` or `final` render via `DurableJobWorker` (returns HTTP `202` with `job_id`, `status="queued"`, `poll_url="/api/renders/{job_id}"`).
- `GET /api/edits/{edit_id}/source` — safely serve a validated workspace video segment for HTML5 `<video>` playback in the Edit tab.
- Existing `GET /api/renders/{job_id}` and `/api/renders/{job_id}/download` remain 100% compatible.

### 5.5 Web UI — "Edit" Tab (`app/kaytiee/api/static/`)
- Add **Chỉnh sửa (Edit)** navigation item in sidebar (`data-nav="edit"`) and `#view-edit` section in `index.html`.
- Layout matching existing dark/light design tokens in `style.css`:
  - **Left/Top:** HTML5 `<video>` player (switches between active source clip and latest rendered preview) + current playhead readout (`mm:ss.mmm`).
  - **Timeline Strip:** Horizontal segment cards showing label/time range, trim `start_ms`/`end_ms` numeric inputs + range sliders, **Split at current time**, **Delete / Restore**, **Move Up / Down**, per-segment `speed` (`0.5–2.0`) and `volume` (`0.0–2.0`).
  - **Inspector Tabs:**
    - *Captions & Hook*: `hook_title` input + editable caption rows (`start_ms`, `end_ms`, `text`, add/remove).
    - *Audio & Frame*: clip/voice/BGM volume sliders + optional BGM/voice path selectors + `9:16 / 16:9 / 1:1` + `fit / fill`.
  - **Action Bar:** `Undo` / `Redo` (client-side JSON stack + `Ctrl+Z` / `Ctrl+Y`), `Save`, `Render Preview`, `Export Final (1080p)` + live render status polling bar.

## 6. Verification & CI Fix
- Fix root cause of `ci.yml` failure on commit `d608c76`.
- Add `tests/test_video_editor.py` covering unit tests + `@pytest.mark.integration` real 5s FFmpeg end-to-end render + `ffprobe` verification.
- Run:
  - `.\.venv\Scripts\python.exe -m ruff check .`
  - `.\.venv\Scripts\python.exe -m ruff format --check .`
  - `.\.venv\Scripts\python.exe -m pytest -m "not integration" -q`
  - `.\.venv\Scripts\python.exe -m pytest -m integration -k editor -q`
