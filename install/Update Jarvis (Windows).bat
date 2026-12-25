@echo off
rem Double-click it. The file Jarvis-update.zip has to be in the same folder.
setlocal
set "HERE=%~dp0"
set "WORK=%TEMP%\Jarvis-update-%RANDOM%%RANDOM%"
powershell -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference='Stop'; $zip = Get-ChildItem -LiteralPath $env:HERE -Filter 'Jarvis-update*.zip' | Sort-Object LastWriteTime | Select-Object -Last 1; if (-not $zip) { throw 'Jarvis-update.zip is not in this folder.' }; Expand-Archive -LiteralPath $zip.FullName -DestinationPath $env:WORK; & (Join-Path $env:WORK 'install\Update-Jarvis.ps1')"
echo.
pause
