@echo off
setlocal
cd /d "%~dp0"
set SSLKEYLOGFILE=
".venv\Scripts\python.exe" -m ensurepip --upgrade
if errorlevel 1 exit /b 1
".venv\Scripts\python.exe" -m pip install -r requirements-desktop.txt
if errorlevel 1 exit /b 1
echo Desktop dependencies installed. Open Launch_LectureFlow.bat.
pause
