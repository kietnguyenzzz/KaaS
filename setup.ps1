#Requires -Version 5.1
<#
.SYNOPSIS
    KaaS AI Creative Studio — Automated Windows 11 Setup Script.
.DESCRIPTION
    Checks Python 3.12+, FFmpeg, ffprobe, creates `.venv`, installs dependencies
    using `python -m pip` (Smart App Control safe), initializes `.env` from
    `.env.example` without overwriting existing secrets, and runs `healthcheck`.
#>
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

Write-Host "=== KaaS — AI Creative Studio Setup ===" -ForegroundColor Cyan

# 1. Detect Python 3.12+
$pyCmd = Get-Command python -ErrorAction SilentlyContinue
if (-not $pyCmd) {
    Write-Error "Python not found on PATH. Install Python 3.12+ from python.org and re-run setup.ps1."
    exit 1
}
$pyVer = & python -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}')"
$pyOk = & python -c "import sys; print('OK' if sys.version_info >= (3, 12) else 'OLD')"
if ($pyOk -ne "OK") {
    Write-Error "Python $pyVer detected, but Python 3.12+ is required."
    exit 1
}
Write-Host "[OK] Python $pyVer" -ForegroundColor Green

# 2. Detect FFmpeg & ffprobe
$ffmpegCmd = Get-Command ffmpeg -ErrorAction SilentlyContinue
$ffprobeCmd = Get-Command ffprobe -ErrorAction SilentlyContinue
if (-not $ffmpegCmd -or -not $ffprobeCmd) {
    Write-Error "FFmpeg and/or ffprobe not found on PATH. Install via: winget install Gyan.FFmpeg"
    exit 1
}
Write-Host "[OK] FFmpeg & ffprobe detected" -ForegroundColor Green

# 3. Create .venv if missing
$venvPy = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $venvPy)) {
    Write-Host "Creating virtual environment (.venv)..." -ForegroundColor Yellow
    & python -m venv .venv
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}
Write-Host "[OK] Virtual environment ready" -ForegroundColor Green

# 4. Install dependencies via `python -m pip` (avoids Smart App Control unsigned pip.exe issues)
Write-Host "Installing KaaS dependencies (editable + web + dev + mysql)..." -ForegroundColor Yellow
& $venvPy -m pip install --upgrade pip
& $venvPy -m pip install -e ".[dev,web,mysql]"
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

# 5. Prepare sanitized .env if missing (never overwrites existing .env)
if (-not (Test-Path ".env") -and (Test-Path ".env.example")) {
    Copy-Item ".env.example" ".env"
    Write-Host "[OK] Created .env from .env.example (placeholders only; configure BYOK key & Laragon MySQL in .env)" -ForegroundColor Green
} elseif (Test-Path ".env") {
    Write-Host "[OK] Existing .env preserved untouched" -ForegroundColor Green
}

# 6. Check database connectivity (SQLite or Laragon MySQL) & run versioned migrations
Write-Host "Checking database connection & running schema migrations..." -ForegroundColor Yellow
& $venvPy -m kaytiee db check
if ($LASTEXITCODE -eq 0) {
    & $venvPy -m kaytiee db migrate
} else {
    Write-Warning "Database check failed. If using Laragon MySQL, start MySQL in Laragon, verify port (e.g. 4406 or 3306) & create database 'kaas_db', then run: .\.venv\Scripts\python.exe -m kaytiee db migrate"
}

# 7. Run healthcheck (initializes storage directories & verifies FFmpeg/NVENC)
Write-Host "Running environment healthcheck..." -ForegroundColor Yellow
& $venvPy -m kaytiee healthcheck
if ($LASTEXITCODE -ne 0) {
    Write-Warning "Healthcheck reported issues above. Run .\diagnose.ps1 for details."
    exit $LASTEXITCODE
}

Write-Host ""
Write-Host "Setup complete! Launch KaaS with: .\start.ps1 (or double-click start.bat)" -ForegroundColor Green
