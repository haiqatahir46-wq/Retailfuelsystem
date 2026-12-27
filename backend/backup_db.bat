@echo off
rem Backs up the PostgreSQL database into the backups folder, and puts a
rem copy locked with your backup password in OneDrive\PARCO backups.
rem Double-click this file. The first time, it asks you to choose the
rem backup password: write it down somewhere other than this PC.
cd /d "%~dp0"
title PARCO Fuel System database backup
".venv\Scripts\python.exe" -m app.backup --ask
echo.
pause
