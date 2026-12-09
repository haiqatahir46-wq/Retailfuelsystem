@echo off
rem One double-click for the whole PARCO Fuel System on this PC:
rem   1. starts the Python server in its own window (keep that window open),
rem   2. waits until the server answers,
rem   3. runs the Flutter app.
rem The server folder must sit next to this one (C:\Flutter\parco_fuel_backend).
setlocal EnableDelayedExpansion
cd /d "%~dp0"
title PARCO Fuel System
set "BACKEND_DIR=%~dp0..\parco_fuel_backend"
set "HEALTH=http://127.0.0.1:8080/health"

if not exist "%BACKEND_DIR%\start_server.bat" (
  echo Can't find the server folder: %BACKEND_DIR%
  echo It should sit next to this app's folder, in C:\Flutter.
  goto :end
)

call :check
if "!UP!"=="1" (
  echo The server is already running.
  goto :app
)

echo Starting the server in its own window. Leave that window open.
start "PARCO server" /D "%BACKEND_DIR%" cmd /c start_server.bat
echo Waiting for the server to be ready (the very first time it installs its packages, so it can take a few minutes)...
for /l %%i in (1,1,240) do (
  call :check
  if "!UP!"=="1" goto :app
  timeout /t 1 /nobreak >nul
)
echo The server didn't answer. Look at the "PARCO server" window for the reason.
goto :end

:app
echo Server ready. Starting the app (pick a device if Flutter asks)...
call flutter run
goto :end

rem Sets UP=1 when the server answers /health with both databases ok.
:check
set "UP=0"
powershell -NoProfile -Command "try { if ((Invoke-WebRequest -UseBasicParsing -TimeoutSec 2 '%HEALTH%').StatusCode -eq 200) { exit 0 } } catch {}; exit 1" >nul 2>&1
if !errorlevel! equ 0 set "UP=1"
exit /b 0

:end
echo.
pause
