@echo off
rem Starts the PARCO AI sales agent in n8n (http://localhost:5678).
rem Double-click this after start_server.bat. The first time it installs n8n
rem (a few minutes) and sets up the workflow and its keys from .env.
rem Stop n8n with Ctrl+C, or close the window; fills not decided yet stay queued.
setlocal
cd /d "%~dp0"
title PARCO AI sales agent (n8n)

where npx >nul 2>nul
if errorlevel 1 (
  echo Node.js isn't installed. Install Node.js 24 from https://nodejs.org, then run this again.
  goto :end
)
if not exist ".venv\Scripts\python.exe" (
  echo The backend isn't set up yet. Run start_server.bat once first.
  goto :end
)
if not exist ".env" (
  echo .env is missing. Copy .env.example to .env and fill it in, then run this again.
  goto :end
)

rem First run (or after deleting n8n\data\setup-done): import the workflow and keys.
if not exist "n8n\data\setup-done" (
  ".venv\Scripts\python.exe" n8n\setup.py
  if errorlevel 1 goto :end
)

set N8N_USER_FOLDER=%~dp0n8n\data
set N8N_DIAGNOSTICS_ENABLED=false
set N8N_VERSION_NOTIFICATIONS_ENABLED=false
set N8N_PERSONALIZATION_ENABLED=false
set GENERIC_TIMEZONE=Asia/Karachi
echo.
echo Starting n8n. When it says "Editor is now accessible", open http://localhost:5678 in your browser
echo (the first time, n8n asks you to create its owner account: any email and password).
npx --yes n8n@2.49.7 start

:end
echo.
pause
