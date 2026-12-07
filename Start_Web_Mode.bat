@echo off
setlocal
cd /d "%~dp0"
set SSLKEYLOGFILE=
if not exist ".venv\Scripts\python.exe" (
  echo Project Python environment is missing. See README.md.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" scripts\web.py
if errorlevel 1 pause
