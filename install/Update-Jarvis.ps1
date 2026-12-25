<#
.SYNOPSIS
  Brings the Jarvis in your user folder up to date with the files next to this script, or installs it there.

.DESCRIPTION
  Settings, conversations and models (the "data" folder) are not touched. Every file that gets replaced is kept in a
  folder called Jarvis-before-update-<date> beside Jarvis. Asks before it downloads anything. No administrator rights.

.PARAMETER Go
  Started by Jarvis 1.8.0 or 1.8.1 after a click on "Update and restart": ask nothing, wait until Jarvis has quit, start it again.

.PARAMETER Quiet
  Started without a window by the setup file (setup.nsi), which has asked already: ask nothing, close Jarvis if it does
  not quit by itself, and leave the reason in problem.txt if something goes wrong. The setup starts Jarvis.
#>
param([string]$Target = (Join-Path $env:USERPROFILE 'Jarvis'), [switch]$Go, [switch]$Quiet)

$ErrorActionPreference = 'Stop'
$source = (Resolve-Path (Split-Path -Parent $PSScriptRoot)).Path

function Say($text) { Write-Host "  $text" }

trap {
    Write-Host "  $_" -ForegroundColor Red
    if ($Quiet) { Set-Content -LiteralPath (Join-Path (Split-Path -Parent $source) 'problem.txt') -Value "$_" -Encoding Unicode }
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
    & (Join-Path $Target 'install\Install-Jarvis.ps1') -Unattended:$Quiet -NoShortcuts:$Quiet
    return
}

$waited = 0
while ($running = Get-CimInstance Win32_Process | Where-Object { $_.ExecutablePath -and $_.ExecutablePath.StartsWith("$Target\.", 'OrdinalIgnoreCase') }) {
    if ($Quiet) {
        if ($waited -eq 25) { $running | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue } }
        if ($waited -eq 35) { throw 'Jarvis could not be closed. Quit it with a right-click on its icon near the clock and start the setup again. Nothing was changed.' }
        $waited++; Start-Sleep -Seconds 1; continue
    }
    if ($Go -and $waited -lt 60) { if (-not $waited) { Say 'Waiting until Jarvis has closed...' }; $waited++; Start-Sleep -Seconds 1; continue }
    Read-Host '  Jarvis is running. Right-click its icon near the clock and choose Quit (if a second icon appears, that one too), then press Enter'
}

Say 'New Python packages, if this version needs any, are downloaded from pypi.org.'
if (-not $Go -and -not $Quiet -and (Read-Host '  Go on? [Y/n]') -match '^[Nn]') { Say 'Nothing was changed.'; return }

Copy-New $backup
if (-not (Test-Path -LiteralPath $backup)) { $backup = "$Target-before-update-... (from an earlier run)" }
Say "New files are in place. The old ones are kept in $backup"

try { & (Join-Path $Target 'install\Install-Jarvis.ps1') -NoShortcuts -Unattended:$Quiet }
catch {  # the new files may need packages that are not here, so the version that worked comes back
    $why = "$_"
    Set-Location -LiteralPath $source
    if (Test-Path -LiteralPath $backup) { Copy-Item -Path (Join-Path $backup '*') -Destination $Target -Recurse -Force }
    throw "$why Jarvis is as it was before."
}
Set-Location -LiteralPath $Target

$python = Join-Path $Target '.venv\Scripts\python.exe'
& $python install\make-start.py
if ($LASTEXITCODE -ne 0) { throw "The start icon could not be made. The old files are in $backup" }
if ($Quiet) {
    # Updates come by themselves, so only the last backup stays. The older ones can be taken out of the Recycle Bin.
    try {
        Add-Type -AssemblyName Microsoft.VisualBasic
        Get-ChildItem -LiteralPath (Split-Path -Parent $Target) -Directory -Filter "$(Split-Path -Leaf $Target)-before-update-*" |
            Sort-Object Name -Descending | Select-Object -Skip 1 |
            ForEach-Object { [Microsoft.VisualBasic.FileIO.FileSystem]::DeleteDirectory($_.FullName, 'OnlyErrorDialogs', 'SendToRecycleBin') }
    } catch { Say "An older backup could not be moved to the Recycle Bin: $_" }
    return
}
Write-Host ''
Write-Host 'Jarvis is up to date.' -ForegroundColor Green
if ($Go -or (Read-Host '  Start it now? [Y/n]') -notmatch '^[Nn]') { Start-Process -FilePath (Join-Path $Target 'Jarvis.lnk') }
