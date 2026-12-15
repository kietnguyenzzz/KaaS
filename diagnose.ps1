#Requires -Version 5.1
<#
.SYNOPSIS
    Diagnose KaaS local environment, dependencies, storage, and healthcheck status.
    Never prints secrets or .env contents.
#>
Set-Location $PSScriptRoot
Write-Host "=== KaaS Environment Diagnostics ===" -ForegroundColor Cyan

$venvPy = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $venvPy)) {
    Write-Host "[FAIL] .venv missing — run .\setup.ps1" -ForegroundColor Red
    exit 1
}
Write-Host "[OK]   venv python: $venvPy" -ForegroundColor Green
& $venvPy --version
& $venvPy -m kaytiee healthcheck
Write-Host ""
Write-Host "Database diagnostics:" -ForegroundColor Cyan
& $venvPy -m kaytiee db check
Write-Host ""
Write-Host "Storage summary:" -ForegroundColor Cyan
foreach ($sub in @("projects", "storyboards", "references", "style_profiles", "exports")) {
    $p = Join-Path $PSScriptRoot "storage\$sub"
    $count = if (Test-Path $p) { (Get-ChildItem -Path $p -ErrorAction SilentlyContinue).Count } else { 0 }
    Write-Host ("  storage\{0,-16}: {1} item(s)" -f $sub, $count)
}
