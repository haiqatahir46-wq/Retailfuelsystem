@echo off
rem Opens a secure https:// address for the PARCO server, so owners in another
rem country can sign in from the app. Start start_server.bat first.
rem It uses a free Cloudflare quick tunnel: no account, no router changes, and
rem nothing on this PC is opened to the internet except the PARCO server.
rem The address changes each time this starts. Keep this window open; closing
rem it closes the address.
setlocal
cd /d "%~dp0"
title PARCO secure address (Cloudflare tunnel)
set CF_VERSION=2026.11.0
set CF=tools\cloudflared-%CF_VERSION%.exe

if not exist "%CF%" (
  echo First run: downloading Cloudflare's tunnel program, cloudflared %CF_VERSION% ...
  if not exist tools mkdir tools
  powershell -NoProfile -Command "Invoke-WebRequest -UseBasicParsing -Uri 'https://github.com/cloudflare/cloudflared/releases/download/%CF_VERSION%/cloudflared-windows-amd64.exe' -OutFile '%CF%'"
  if errorlevel 1 goto :failed
)

powershell -NoProfile -Command "try { Invoke-RestMethod http://127.0.0.1:8080/health -TimeoutSec 5 | Out-Null } catch { exit 1 }"
if errorlevel 1 (
  echo The PARCO server isn't running. Double-click start_server.bat first, then this.
  goto :end
)

echo.
echo Opening the secure address. In the lines below, look for one like:
echo.
echo     https://some-random-words.trycloudflare.com
echo.
echo That is the address owners type into the app: on the login screen, tap "Server address".
echo It changes each time this window starts. Keep this window open while owners use the app.
echo.
rem Some networks silently drop the large "post-quantum" TLS greeting that
rem newer cloudflared sends, and the tunnel then never starts ("failed to
rem request quick Tunnel ... Client.Timeout"). This uses the standard TLS 1.3
rem key exchange instead (still fully encrypted), for this window only.
set GODEBUG=tlsmlkem=0
"%CF%" tunnel --no-autoupdate --url http://127.0.0.1:8080
goto :end

:failed
echo Downloading cloudflared failed. Check the internet connection and try again.

:end
echo.
pause
