@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
  echo Project Python is missing. Run the project setup first.
  pause
  exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" "scripts\desktop.py"
