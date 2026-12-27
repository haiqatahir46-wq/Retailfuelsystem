@echo off
rem Starts the PARCO AI sales agent, which turns finished pump fills into sales.
rem Double-click this file after start_server.bat. It needs ANTHROPIC_API_KEY in .env.
rem Stop it with Ctrl+C, or close the window; fills not decided yet stay queued.
cd /d "%~dp0"
title PARCO AI sales agent

if not exist ".venv\Scripts\python.exe" (
  echo The backend isn't set up yet. Run start_server.bat once first.
  goto :end
)
if not exist ".env" (
  echo .env is missing. Copy .env.example to .env and fill it in, then run this again.
  goto :end
)

rem The agent needs the anthropic package (added after the first setup).
".venv\Scripts\python.exe" -c "import anthropic" 2>nul
if errorlevel 1 (
  echo Installing the packages the agent needs...
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt
  if errorlevel 1 goto :end
)

".venv\Scripts\python.exe" -m agent

:end
echo.
pause
