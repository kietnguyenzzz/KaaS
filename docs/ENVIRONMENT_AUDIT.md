# Environment Audit — Phase 0

Audit date: 2026-12-13  
Authorized workspace: `C:\Users\AsusVivobook\Projects\kaytiee-ai-affiliate-studio`

This document separates **verified measurements** collected on this machine from
**preliminary observations** recorded before Phase 0.

---

## 1. Verified Hardware & OS

| Item | Verified Value |
|---|---|
| OS | Windows 11 26H2 (`Build 26300.10251`, `CoreSingleLanguage`; registry `ProductName` reports `Windows 10 Home Single Language`, standard for Windows 11) |
| CPU | 12th Gen Intel(R) Core(TM) i5-12500H (16 logical processors) |
| RAM | 23.68 GB total (~24 GB) |
| GPU | NVIDIA GeForce RTX 2050, 4096 MiB VRAM |
| NVIDIA Driver | `616.92` (CUDA UMD `13.4`) |
| Disk (`C:\`, NTFS) | 475.8 GB total, ~226.6–231.0 GB free at audit time |

---

## 2. Verified Toolchain

| Tool | Status | Exact Version / Path |
|---|---|---|
| Python (system) | Installed | `CPython 3.14.5` (64-bit, standard GIL build) — `C:\Users\AsusVivobook\AppData\Local\Programs\Python\Python314\python.exe` |
| Python (`.venv`) | Created | `3.14.5` — `.venv\Scripts\python.exe` (`pip 26.1.1`) |
| `py` launcher | Present | `C:\WINDOWS\py.exe` (reported `No installed Pythons found!` — do not rely on `py`, invoke `python` or `.venv\Scripts\python.exe`) |
| Git | Installed | `git version 2.54.0.windows.1` |
| Node.js / npm | Installed | Node `v24.16.0`, npm `12.0.1` |
| FFmpeg / ffprobe | Installed | `ffmpeg 8.1.2-full_build-www.gyan.dev` (WinGet Gyan.FFmpeg) |
| Docker CLI | Installed (daemon stopped) | `Docker version 29.10.1`; daemon not running (`//./pipe/docker_engine` unavailable) |
| `uv` | Not installed | Not required for MVP |
| `n8n` | Not installed | Planned for Phase 5 |

---

## 3. FFmpeg Capabilities & Encode Benchmarks

Verified encoders in `ffmpeg 8.1.2`:
- Video: `h264_nvenc`, `hevc_nvenc`, `av1_nvenc`, `libx264`, `libx265`, `h264_qsv`, `h264_amf`
- Audio: `aac`, `aac_mf`
- Subtitle & text filters: `subtitles` (`libass`), `ass`, `drawtext` (`libfreetype`), `zoompan`, `scale_cuda`
- Built-in audio transcription filter: `whisper` (`whisper.cpp`, GPU-capable)

### Measured 1080x1920 Encode Benchmark (2026-12-13)

Input: synthetic `testsrc2` (`1080x1920`, 30 fps, 20s) + `sine` 440 Hz audio (`aac 128k`), output `yuv420p` MP4.

| Encoder | Options | Speed | Wall Time | Output Size |
|---|---|---|---|---|
| `h264_nvenc` | `-preset p5 -cq 23` | **6.17x** (~186 fps) | `3.55s` (`rtime=3.225s`) | `28.4 MB` |
| `libx264` (CPU fallback) | `-preset medium -crf 23` | **2.54x** (~76 fps) | `8.17s` (`rtime=7.864s`) | `17.1 MB` |

> Note: An earlier preliminary observation mentioned `2.66x` for `h264_nvenc`, whose original
> command parameters were not preserved. Treat the measured table above as a synthetic baseline
> only — real-world speed with subtitles, scaling, and real footage will vary.

---

## 4. Constraints & Security Policies

### Smart App Control (Windows Application Control)
- Registry `HKLM:\SYSTEM\CurrentControlSet\Control\CI\Policy\VerifiedAndReputablePolicyState = 1` (enforcing).
- **Verified behavior:** Executing `pip.exe` directly fails with:
  `An Application Control policy has blocked this file`.
- **Verified workaround (without disabling security):**
  - `.venv\Scripts\python.exe` runs normally.
  - `python -m pip`, `python -m pytest`, `python -m ruff`, and `python -m kaytiee` all run cleanly.
  - `pyproject.toml` intentionally omits `[project.scripts]` so unsigned `.exe` shims are not relied upon.

### Windows Symlink Permissions
- `os.symlink` is not permitted for non-admin accounts when Developer Mode is off.
- `tests/test_paths.py::test_symlink_escape_rejected` skips cleanly under this condition.

### Python 3.14 Wheel Compatibility
- Core Phase 1 dependencies (`pydantic 2.14.4`, `pydantic-core 2.50.5`, `pydantic-settings 2.16.4`, `pytest 9.2.0`, `ruff 0.17.7`) all provide `cp314` / `py3-none-any` wheels and install cleanly with `--only-binary :all:`.
- Before adding any new dependency in Phases 2–6, verify Python 3.14 wheel availability first.
