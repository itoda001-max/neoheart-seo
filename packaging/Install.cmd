@echo off
if not exist "%~dp0Install.ps1" (
  echo Extract all files from the ZIP first, then run Install.cmd again.
  pause
  exit /b 1
)
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Install.ps1"
set RESULT=%ERRORLEVEL%
pause
exit /b %RESULT%
