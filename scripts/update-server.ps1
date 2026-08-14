[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Push-Location $Root
try {
    if (-not (Test-Path ".env")) { throw ".env is missing. Run setup-server.ps1 first." }
    git pull --ff-only
    docker compose up -d --build
    Write-Host "PCScope Server was updated. The .env file, database, and history were preserved." -ForegroundColor Green
} finally {
    Pop-Location
}
