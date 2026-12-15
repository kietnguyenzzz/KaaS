# Troubleshooting (Windows)

Known environment issues verified on this machine and their sanctioned fixes.

---

## 1. Smart App Control blocks `pip.exe` / `pytest.exe` / console scripts

**Symptom:**
```text
Program 'pip.exe' failed to run: An Application Control policy has blocked this file
```
(or `OSError: [WinError 4551]`).

**Cause:** Windows Smart App Control (`VerifiedAndReputablePolicyState = 1`) blocks unsigned
executable wrappers generated in `Scripts/`.

**Fix (do NOT disable Smart App Control):** Always invoke tools as Python modules through the
signed interpreter:
```powershell
.\.venv\Scripts\python.exe -m pip install ...
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m kaytiee healthcheck
```

---

## 2. `WinError 32` — log file locked after CLI execution

**Symptom:** Deleting or rotating `storage/logs/kaytiee.log` raises `PermissionError` (`WinError 32`)
on Windows because a `logging.FileHandler` is still open.

**Prevention:**
- `kaytiee.cli.main` always calls `shutdown_logging()` inside a `finally:` block.
- In custom scripts or tests that call `setup_logging()`, always call `shutdown_logging()` when
  done (covered by `tests/test_logging.py::test_shutdown_releases_file_lock`).

---

## 3. NVENC unavailable or fails in `healthcheck`

**Symptom:** `healthcheck` reports `[WARN] nvenc_test` and falls back to `libx264 (auto, CPU fallback)`.

**Checks:**
1. Run `nvidia-smi` to verify the GPU and driver are active.
2. Verify `ffmpeg -hide_banner -encoders` lists `h264_nvenc`.
3. To force CPU encoding explicitly, set `KAYTIEE_VIDEO_ENCODER=libx264` in `.env`.
4. To require GPU encoding (fail fast instead of fallback), set `KAYTIEE_VIDEO_ENCODER=h264_nvenc`.

---

## 4. `py` launcher reports `No installed Pythons found!`

**Cause:** Python 3.14 was installed without registering with `C:\WINDOWS\py.exe`.

**Fix:** Use `python` (on `PATH`) to create `.venv`, and `.\.venv\Scripts\python.exe` for all
project commands.

---

## 5. `test_symlink_escape_rejected` shows as `SKIPPED`

**Cause:** Windows restricts `os.symlink` for standard user accounts unless Developer Mode is
enabled or the shell is elevated.

**Impact:** Expected on standard Windows setups. All other path traversal checks (`..`, absolute
escape, UNC, drive-relative, NTFS ADS, reserved device names) run and are verified normally.
