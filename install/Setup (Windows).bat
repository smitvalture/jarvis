@echo off
rem In the download this file stands beside the folder "app". Double-click it to install Jarvis, or to update it.
setlocal
set "NoDefaultCurrentDirectoryInExePath=1"
if not exist "%~dp0app\install\Update-Jarvis.ps1" (
  echo.
  echo   Unpack the whole zip file first: right-click it, choose "Extract All", then open this file again.
  echo.
  pause
  exit /b 1
)
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0app\install\Update-Jarvis.ps1"
echo.
pause
