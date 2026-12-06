@echo off
rem Double-click to start My AI. Runs start.ps1 with a process-only execution policy bypass.
setlocal
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0start.ps1" %*
set "EXITCODE=%ERRORLEVEL%"
if not "%EXITCODE%"=="0" (
  echo.
  echo My AI stopped with exit code %EXITCODE%. Read the messages above.
  pause
)
exit /b %EXITCODE%
