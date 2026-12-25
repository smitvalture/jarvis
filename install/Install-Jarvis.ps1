<#
.SYNOPSIS
  Installs Jarvis from this folder for the current Windows user. No administrator rights are needed.

.DESCRIPTION
  1. Installs "uv" (the Python manager from astral.sh) if it is missing. This downloads and runs Astral's
     official installer, after asking.
  2. Creates a private Python environment in this folder and installs Jarvis's dependencies into it.
  3. Adds "Jarvis" shortcuts to the Start Menu and the Desktop.

  Nothing is written outside this folder except uv itself (in your user profile) and the two shortcuts.
  To remove Jarvis, run Uninstall-Jarvis.ps1 and delete this folder.

.PARAMETER Unattended
  Do not ask questions (used by the setup file, which has asked already). uv then goes into this folder.

.PARAMETER NoShortcuts
  Skip the Start Menu and Desktop shortcuts.
#>
param([switch]$Unattended, [switch]$NoShortcuts)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

function Say($text) { Write-Host "  $text" }

Write-Host ''
Write-Host 'Jarvis installer' -ForegroundColor Cyan
Say "Folder: $root"

if (-not (Test-Path (Join-Path $root 'pyproject.toml'))) {
    throw "This does not look like a Jarvis folder (pyproject.toml is missing). Run the installer from the unzipped bundle."
}
if (-not (Test-Path (Join-Path $root 'ui\dist\index.html'))) {
    throw "The display files (ui\dist) are missing. Download the release bundle rather than the bare source code, or build them with: npm --prefix ui install; npm --prefix ui run build"
}

$tools = Join-Path $root '.tools'
foreach ($place in (Join-Path $env:USERPROFILE '.local\bin'), $tools) {
    if (Test-Path (Join-Path $place 'uv.exe')) { $env:Path = "$place;$env:Path" }
}
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Say 'Jarvis needs "uv" (a small tool from astral.sh that manages Python). It is not installed yet.'
    if (-not $Unattended) {
        $answer = Read-Host '  Download and install uv now from https://astral.sh/uv ? [Y/n]'
        if ($answer -and $answer -notmatch '^[Yy]') { throw 'uv is required. Install it from https://docs.astral.sh/uv/ and run this installer again.' }
    }
    if ($Unattended) { $env:UV_UNMANAGED_INSTALL = $tools }  # nothing outside this folder
    Invoke-RestMethod https://astral.sh/uv/install.ps1 | Invoke-Expression
    $env:Path = "$tools;$(Join-Path $env:USERPROFILE '.local\bin');$env:Path"
    if (-not (Get-Command uv -ErrorAction SilentlyContinue)) { throw 'uv was installed but is not on PATH yet. Open a new PowerShell window and run this installer again.' }
}
if (Test-Path (Join-Path $tools 'uv.exe')) {  # a uv of our own keeps everything here too, so that removing Jarvis removes it
    if (-not $env:UV_PYTHON_INSTALL_DIR) { $env:UV_PYTHON_INSTALL_DIR = Join-Path $tools 'python' }
    if (-not $env:UV_CACHE_DIR) { $env:UV_CACHE_DIR = Join-Path $root '.cache\uv' }
}
Say "uv: $((uv --version) 2>$null)"

Say 'Installing Python and dependencies (the first time that is about 3 GB of downloads and takes several minutes)...'
uv sync --locked --no-dev --inexact
if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed. Check your internet connection and free disk space, then run the installer again.' }

$python = Join-Path $root '.venv\Scripts\pythonw.exe'
if (-not (Test-Path $python)) { throw "The Python environment was not created ($python is missing)." }

if (-not $NoShortcuts) {
    $shell = New-Object -ComObject WScript.Shell
    $icon = Join-Path $root 'assets\logo.ico'
    $targets = @(
        (Join-Path ([Environment]::GetFolderPath('Programs')) 'Jarvis.lnk'),
        (Join-Path ([Environment]::GetFolderPath('Desktop')) 'Jarvis.lnk')
    )
    foreach ($path in $targets) {
        $link = $shell.CreateShortcut($path)
        $link.TargetPath = $python
        $link.Arguments = '-m jarvis'
        $link.WorkingDirectory = $root
        $link.Description = 'Jarvis desktop assistant'
        if (Test-Path $icon) { $link.IconLocation = $icon }
        $link.Save()
    }
    Say 'Shortcuts added to the Start Menu and the Desktop.'
}

if ($Unattended) { return }
Say 'Checking what works on this computer...'
& (Join-Path $root '.venv\Scripts\python.exe') -m jarvis --doctor
Write-Host ''
Write-Host 'Jarvis is installed.' -ForegroundColor Green
Say 'Start it from the Start Menu ("Jarvis"), or run:  uv run jarvis'
Say 'First run opens a short setup wizard. Keys are stored in Windows Credential Manager, never in files.'
