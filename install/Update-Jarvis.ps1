<#
.SYNOPSIS
  Brings the Jarvis in your user folder up to date with the files next to this script, or installs it there.

.DESCRIPTION
  Settings, conversations and models (the "data" folder) are not touched. Every file that gets replaced is kept in a
  folder called Jarvis-before-update-<date> beside Jarvis. Asks before it downloads anything. No administrator rights.

.PARAMETER Go
  Started by Jarvis itself after a click on "Update and restart": ask nothing, wait until Jarvis has quit, start it again.
#>
param([string]$Target = (Join-Path $env:USERPROFILE 'Jarvis'), [switch]$Go)

$ErrorActionPreference = 'Stop'
$source = (Resolve-Path (Split-Path -Parent $PSScriptRoot)).Path

function Say($text) { Write-Host "  $text" }

trap {
    Write-Host "  $_" -ForegroundColor Red
    if ($Go) { Read-Host '  Press Enter to close this window' }
    exit 1
}

function Copy-New([string]$backup) {
    foreach ($file in Get-ChildItem -LiteralPath $source -Recurse -File -Force) {
        $name = $file.FullName.Substring($source.Length + 1)
        if ($name -match '^(data|\.venv|\.git|\.tools)\\') { continue }  # never the user's own things
        $new = Join-Path $Target $name
        if (Test-Path -LiteralPath $new) {
            if ((Get-FileHash -LiteralPath $new).Hash -eq (Get-FileHash -LiteralPath $file.FullName).Hash) { continue }
            $old = Join-Path $backup $name
            New-Item -ItemType Directory -Force -Path (Split-Path -Parent $old) | Out-Null
            Copy-Item -LiteralPath $new -Destination $old
        }
        New-Item -ItemType Directory -Force -Path (Split-Path -Parent $new) | Out-Null
        Copy-Item -LiteralPath $file.FullName -Destination $new -Force
    }
}

Write-Host ''
Write-Host 'Jarvis update' -ForegroundColor Cyan
Say "Folder: $Target"
$backup = "$Target-before-update-$(Get-Date -Format 'yyyyMMdd-HHmmss')"

if (-not (Test-Path -LiteralPath (Join-Path $Target 'pyproject.toml'))) {
    if ((Test-Path -LiteralPath $Target) -and (Get-ChildItem -LiteralPath $Target -Force | Select-Object -First 1)) {
        throw "$Target exists but is not Jarvis. Nothing was changed."
    }
    Copy-New $backup
    & (Join-Path $Target 'install\Install-Jarvis.ps1')
    return
}

$waited = 0
while (Get-CimInstance Win32_Process | Where-Object { $_.ExecutablePath -and $_.ExecutablePath.StartsWith("$Target\", 'OrdinalIgnoreCase') }) {
    if ($Go -and $waited -lt 60) { if (-not $waited) { Say 'Waiting until Jarvis has closed...' }; $waited++; Start-Sleep -Seconds 1; continue }
    Read-Host '  Jarvis is running. Right-click its icon near the clock and choose Quit (if a second icon appears, that one too), then press Enter'
}

Say 'New Python packages, if this version needs any, are downloaded from pypi.org.'
if (-not $Go -and (Read-Host '  Go on? [Y/n]') -match '^[Nn]') { Say 'Nothing was changed.'; return }

Copy-New $backup
if (-not (Test-Path -LiteralPath $backup)) { $backup = "$Target-before-update-... (from an earlier run)" }
Say "New files are in place. The old ones are kept in $backup"

$uv = Get-Command uv -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source -First 1
foreach ($place in (Join-Path $Target '.tools\uv.exe'), (Join-Path $env:USERPROFILE '.local\bin\uv.exe')) {
    if (-not $uv -and (Test-Path -LiteralPath $place)) { $uv = $place }
}
Set-Location -LiteralPath $Target
if ($uv) {
    & $uv sync --locked --no-dev --inexact
    if ($LASTEXITCODE -ne 0) { throw "The packages could not be installed. Check the internet connection and start this again. The old files are in $backup" }
} else {
    & (Join-Path $Target 'install\Install-Jarvis.ps1') -NoShortcuts  # it brings uv, after asking
}

$python = Join-Path $Target '.venv\Scripts\python.exe'
& $python install\make-start.py
if ($LASTEXITCODE -ne 0) { throw "The start icon could not be made. The old files are in $backup" }
& $python -m jarvis --doctor
Write-Host ''
Write-Host 'Jarvis is up to date.' -ForegroundColor Green
if ($Go -or (Read-Host '  Start it now? [Y/n]') -notmatch '^[Nn]') { Start-Process -FilePath (Join-Path $Target 'Jarvis.lnk') }
