[CmdletBinding()]
param([switch]$RemoveLocalSettings)

$ErrorActionPreference = "Stop"
$TaskName = "PCScope Agent"
$DataRoot = Join-Path $env:LOCALAPPDATA "PCScope"
$InstallRoot = Join-Path $DataRoot "agent"

Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
if (Test-Path $InstallRoot) {
    Remove-Item $InstallRoot -Recurse -Force
}
if ($RemoveLocalSettings -and (Test-Path $DataRoot)) {
    Remove-Item $DataRoot -Recurse -Force
    Write-Host "The agent and local settings were removed. Server-side history remains." -ForegroundColor Green
} else {
    Write-Host "The agent was removed. Device ID and logs remain in $DataRoot for reinstallation." -ForegroundColor Green
}
