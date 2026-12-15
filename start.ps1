#Requires -Version 5.1
<#
.SYNOPSIS
    Launch KaaS AI Creative Studio (Local Web Server + Embedded Durable SQLite Worker).
#>
param(
    [int]$Port = 8000,
    [switch]$OpenBrowser
)

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$venvPy = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $venvPy)) {
    Write-Error "Virtual environment not found. Run .\setup.ps1 first."
    exit 1
}

Write-Host "=== Starting KaaS — AI Creative Studio ===" -ForegroundColor Cyan
Write-Host "URL    : http://127.0.0.1:$Port" -ForegroundColor Green
Write-Host "Worker : Embedded Durable SQLite Render Worker (auto-starts with Web Server)" -ForegroundColor Gray
Write-Host "Note   : Press Ctrl+C to stop cleanly." -ForegroundColor Gray

if ($OpenBrowser) {
    Start-Process "http://127.0.0.1:$Port"
}

& $venvPy -m kaytiee web --port $Port
