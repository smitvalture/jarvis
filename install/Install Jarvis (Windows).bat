@echo off
rem Double-click to install Jarvis for the current user. No administrator rights are needed.
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0Install-Jarvis.ps1"
echo.
pause
