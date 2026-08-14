[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$ServerUrl,

    [Parameter(Mandatory = $true)]
    [string]$AgentKey,

    [string]$DeviceName = $env:COMPUTERNAME,

    [switch]$AllowScreenStream,
    [switch]$IUnderstandScreenIsShared,
    [switch]$AllowInsecureHttp,
    [string]$UpdateRepository = "Almond1114/pcscope"
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

if ($AllowScreenStream -and -not $IUnderstandScreenIsShared) {
    throw "To enable screen sharing, also pass -IUnderstandScreenIsShared after confirming that the screen will be viewable."
}
if ($AgentKey.Length -lt 24) {
    throw "AgentKey is too short. Use PCSCOPE_AGENT_KEY from the server .env file."
}
$ServerUri = [Uri]$ServerUrl
if ($ServerUri.Scheme -ne "https" -and -not $AllowInsecureHttp) {
    throw "Use an HTTPS URL. HTTP can be enabled only for a trusted private LAN with -AllowInsecureHttp."
}

$SourceDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$DataRoot = Join-Path $env:LOCALAPPDATA "PCScope"
$InstallRoot = Join-Path $DataRoot "agent"
$VenvRoot = Join-Path $InstallRoot ".venv"
$TaskName = "PCScope Agent"

New-Item -ItemType Directory -Path $InstallRoot -Force | Out-Null
Copy-Item (Join-Path $SourceDir "pcscope_agent.py") $InstallRoot -Force
Copy-Item (Join-Path $SourceDir "requirements.txt") $InstallRoot -Force
Copy-Item (Join-Path $SourceDir "update-agent.ps1") $InstallRoot -Force
Copy-Item (Join-Path $SourceDir "uninstall-agent.ps1") $InstallRoot -Force
$VersionSource = Join-Path $SourceDir "VERSION"
if (-not (Test-Path $VersionSource)) { $VersionSource = Join-Path (Split-Path -Parent $SourceDir) "VERSION" }
if (Test-Path $VersionSource) { Copy-Item $VersionSource $InstallRoot -Force }

$Config = [ordered]@{
    server_url = $ServerUrl.TrimEnd("/")
    agent_key = $AgentKey
    device_name = $DeviceName
    sample_interval = 2
    idle_threshold_seconds = 300
    allow_screen_stream = [bool]$AllowScreenStream
    allow_insecure_http = [bool]$AllowInsecureHttp
    screen_fps = 2
    screen_quality = 62
    max_screen_width = 1280
    update_repository = $UpdateRepository
}
$ConfigJson = $Config | ConvertTo-Json
$Utf8NoBom = New-Object Text.UTF8Encoding($false)
[IO.File]::WriteAllText((Join-Path $InstallRoot "config.json"), $ConfigJson, $Utf8NoBom)

if (-not (Test-Path (Join-Path $VenvRoot "Scripts\python.exe"))) {
    py -3 -m venv $VenvRoot
}
$Python = Join-Path $VenvRoot "Scripts\python.exe"
$Pythonw = Join-Path $VenvRoot "Scripts\pythonw.exe"
& $Python -m pip install --disable-pip-version-check --upgrade pip
& $Python -m pip install --disable-pip-version-check -r (Join-Path $InstallRoot "requirements.txt")

Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
$Action = New-ScheduledTaskAction `
    -Execute $Pythonw `
    -Argument ('"{0}"' -f (Join-Path $InstallRoot "pcscope_agent.py")) `
    -WorkingDirectory $InstallRoot
$Trigger = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
$Settings = New-ScheduledTaskSettingsSet `
    -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -RestartCount 20 `
    -RestartInterval (New-TimeSpan -Minutes 1) `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries
$Principal = New-ScheduledTaskPrincipal `
    -UserId "$env:USERDOMAIN\$env:USERNAME" `
    -LogonType Interactive `
    -RunLevel Limited
Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $Trigger -Settings $Settings -Principal $Principal -Force | Out-Null
Start-ScheduledTask -TaskName $TaskName

Write-Host "PCScope Agent was installed." -ForegroundColor Green
Write-Host "Use the PCScope tray icon to confirm that it is running."
if ($AllowScreenStream) {
    Write-Host "A red stop panel is always shown on the PC while screen sharing is active." -ForegroundColor Yellow
}
