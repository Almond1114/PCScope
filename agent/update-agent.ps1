[CmdletBinding()]
param(
    [string]$Repository,
    [switch]$Prerelease
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

$InstallRoot = Join-Path $env:LOCALAPPDATA "PCScope\agent"
$ConfigPath = Join-Path $InstallRoot "config.json"
$TaskName = "PCScope Agent"
if (-not (Test-Path $ConfigPath)) {
    throw "PCScope Agent configuration was not found. Run install-agent.ps1 first."
}
$Config = Get-Content $ConfigPath -Raw | ConvertFrom-Json
if (-not $Repository) {
    $Repository = [string]$Config.update_repository
}
if ($Repository -notmatch '^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$') {
    throw "Invalid update repository. Example: Almond1114/pcscope"
}

$Headers = @{ "User-Agent" = "PCScope-Updater"; "Accept" = "application/vnd.github+json" }
if ($Prerelease) {
    $Releases = Invoke-RestMethod -Headers $Headers -Uri "https://api.github.com/repos/$Repository/releases"
    $Release = $Releases | Select-Object -First 1
} else {
    $Release = Invoke-RestMethod -Headers $Headers -Uri "https://api.github.com/repos/$Repository/releases/latest"
}
$ZipAsset = $Release.assets | Where-Object { $_.name -eq "pcscope-agent-windows.zip" } | Select-Object -First 1
$HashAsset = $Release.assets | Where-Object { $_.name -eq "pcscope-agent-windows.zip.sha256" } | Select-Object -First 1
if (-not $ZipAsset -or -not $HashAsset) {
    throw "The release does not contain the required update package and SHA-256 file."
}

$TempRoot = Join-Path ([IO.Path]::GetTempPath()) ("pcscope-update-" + [Guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $TempRoot | Out-Null
try {
    $ZipPath = Join-Path $TempRoot "agent.zip"
    $HashPath = Join-Path $TempRoot "agent.sha256"
    Invoke-WebRequest -Headers $Headers -Uri $ZipAsset.browser_download_url -OutFile $ZipPath
    Invoke-WebRequest -Headers $Headers -Uri $HashAsset.browser_download_url -OutFile $HashPath
    $Expected = ((Get-Content $HashPath -Raw).Trim() -split '\s+')[0].ToLowerInvariant()
    $Actual = (Get-FileHash $ZipPath -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($Expected -ne $Actual) {
        throw "The update SHA-256 did not match. The update was stopped."
    }
    $ExtractRoot = Join-Path $TempRoot "new"
    Expand-Archive -Path $ZipPath -DestinationPath $ExtractRoot
    Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    Copy-Item (Join-Path $ExtractRoot "pcscope_agent.py") $InstallRoot -Force
    Copy-Item (Join-Path $ExtractRoot "requirements.txt") $InstallRoot -Force
    Copy-Item (Join-Path $ExtractRoot "update-agent.ps1") $InstallRoot -Force
    Copy-Item (Join-Path $ExtractRoot "uninstall-agent.ps1") $InstallRoot -Force
    Copy-Item (Join-Path $ExtractRoot "VERSION") $InstallRoot -Force
    $Python = Join-Path $InstallRoot ".venv\Scripts\python.exe"
    & $Python -m pip install --disable-pip-version-check -r (Join-Path $InstallRoot "requirements.txt")
    Start-ScheduledTask -TaskName $TaskName
    Write-Host "PCScope Agent was updated to $($Release.tag_name)." -ForegroundColor Green
} finally {
    Remove-Item $TempRoot -Recurse -Force -ErrorAction SilentlyContinue
}
