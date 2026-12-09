@echo off
rem Starts the PARCO Fuel System backend (Python).
rem Double-click this file, or type start_server.bat in a terminal.
rem Stop the server with Ctrl+C, or close the window.
setlocal EnableDelayedExpansion
cd /d "%~dp0"
title PARCO Fuel System backend (Python)

rem First run on a new PC: make the .venv and install the packages.
if not exist ".venv\Scripts\python.exe" (
  echo First run: creating .venv and installing the packages, this takes a minute...
  python -m venv .venv
  if errorlevel 1 goto :nopython
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt
  if errorlevel 1 goto :failed
)
if not exist ".env" (
  echo .env is missing. Copy .env.example to .env, fill in your PostgreSQL password
  echo and Redis URL, then run this again.
  goto :end
)

rem The server's own secret keys (TWO_STEP_KEY), added to .env once if missing.
".venv\Scripts\python.exe" -m app.ensure_keys
if errorlevel 1 goto :end

rem The port from .env (SERVER_PORT), 8080 if it isn't set.
set PORT=8080
for /f "tokens=1,* delims==" %%a in ('findstr /b /c:"SERVER_PORT=" .env') do if not "%%b"=="" set PORT=%%b
if defined SERVER_PORT set PORT=%SERVER_PORT%

rem Something already on that port (usually the Dart backend): offer to stop it.
set BUSY=
for /f "tokens=5" %%p in ('netstat -ano ^| findstr /r /c:"TCP .*:%PORT% .*LISTENING"') do set BUSY=%%p
if defined BUSY (
  set BUSYNAME=a program
  for /f "tokens=1" %%n in ('tasklist /fi "PID eq !BUSY!" /nh') do set BUSYNAME=%%n
  echo.
  echo Port %PORT% is already in use by !BUSYNAME! ^(process !BUSY!^).
  if /i "!BUSYNAME!"=="dart.exe" echo That is the Dart backend. Only one backend can use the port at a time.
  if /i "!BUSYNAME!"=="python.exe" echo That is probably this backend, already running in another window.
  choice /c YN /m "Stop it and start the Python backend here"
  if errorlevel 2 goto :end
  taskkill /PID !BUSY! /T /F >nul
  timeout /t 2 /nobreak >nul
)

".venv\Scripts\python.exe" -m app
goto :end

:nopython
echo Python was not found. Install Python 3.11 or newer from https://www.python.org
echo (tick "Add python.exe to PATH" in the installer), then run this again.
goto :end

:failed
echo Installing the packages failed; see the messages above.

:end
echo.
pause
