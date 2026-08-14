[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$Version
)

$ErrorActionPreference = "Stop"
if ($Version -notmatch '^\d+\.\d+\.\d+([+-][0-9A-Za-z.-]+)?$') {
    throw "Use a version such as 1.2.3 or 1.2.3-beta.1."
}
$Root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$Utf8NoBom = New-Object Text.UTF8Encoding($false)
[IO.File]::WriteAllText((Join-Path $Root "VERSION"), $Version, $Utf8NoBom)
Write-Host "VERSION was changed to $Version. After testing, create git tag v$Version to build a Release." -ForegroundColor Green
