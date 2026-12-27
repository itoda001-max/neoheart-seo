@echo off
if not exist "%~dp0Check-Update.ps1" (
  echo Extract all files from the ZIP first, then run Check-Update.cmd again.
  pause
  exit /b 1
)
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Check-Update.ps1"
set RESULT=%ERRORLEVEL%
pause
exit /b %RESULT%
