#Requires -Version 5.1
<#
.SYNOPSIS
    Stop any locally running KaaS Web Server or Worker processes safely.
#>
$ErrorActionPreference = "SilentlyContinue"
$procs = Get-CimInstance Win32_Process | Where-Object {
    $_.CommandLine -and ($_.CommandLine -match "kaytiee\s+(web|worker)")
}
if (-not $procs) {
    Write-Host "No running KaaS processes found." -ForegroundColor Yellow
    exit 0
}
foreach ($p in $procs) {
    Write-Host "Stopping KaaS process PID $($p.ProcessId)..." -ForegroundColor Cyan
    Stop-Process -Id $p.ProcessId -Force
}
Write-Host "Done." -ForegroundColor Green
