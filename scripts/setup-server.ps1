[CmdletBinding()]
param([switch]$SecureCookie)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest
$Root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$EnvPath = Join-Path $Root ".env"
if (Test-Path $EnvPath) {
    throw ".env already exists. It was not overwritten; back it up before changing it manually."
}

$SecurePassword = Read-Host "Viewer password for your phone (10+ characters)" -AsSecureString
$Pointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($SecurePassword)
try {
    $Password = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($Pointer)
} finally {
    [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($Pointer)
}
if ($Password.Length -lt 10) { throw "The viewer password must be at least 10 characters." }

function New-RandomUrlToken([int]$Length) {
    $Bytes = New-Object byte[] $Length
    $Generator = [Security.Cryptography.RandomNumberGenerator]::Create()
    try { $Generator.GetBytes($Bytes) } finally { $Generator.Dispose() }
    return [Convert]::ToBase64String($Bytes).TrimEnd('=').Replace('+','-').Replace('/','_')
}

$PasswordB64 = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($Password))
$AgentKey = New-RandomUrlToken 36
$SessionSecret = New-RandomUrlToken 48
$CookieValue = if ($SecureCookie) { "true" } else { "false" }
$EnvLines = @(
    "PCSCOPE_VIEWER_PASSWORD_B64=$PasswordB64"
    "PCSCOPE_AGENT_KEY=$AgentKey"
    "PCSCOPE_SESSION_SECRET=$SessionSecret"
    "PCSCOPE_COOKIE_SECURE=$CookieValue"
    "PCSCOPE_RETENTION_DAYS=14"
)
$Utf8NoBom = New-Object Text.UTF8Encoding($false)
[IO.File]::WriteAllLines($EnvPath, $EnvLines, $Utf8NoBom)

Write-Host "Server configuration was created." -ForegroundColor Green
Write-Host "AgentKey for the Windows agent:" -ForegroundColor Yellow
Write-Host $AgentKey
Write-Host "Keep this key private and use it only with install-agent.ps1 -AgentKey."
