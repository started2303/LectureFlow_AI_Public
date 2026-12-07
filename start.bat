@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Python environment missing. See README.md for setup.
  pause
  exit /b 1
)
call .venv\Scripts\activate.bat
set SSLKEYLOGFILE=
python -c "import fastapi, uvicorn, faster_whisper, pptx, pydantic_settings, multipart" 2>nul
if errorlevel 1 (
  echo Dependencies missing. Run: uv pip install --python .venv\Scripts\python.exe -r requirements.lock.txt
  pause
  exit /b 1
)
python -c "from app.config import settings; import uvicorn; uvicorn.run('app.main:app', host='127.0.0.1', port=settings.port, workers=1)"
if errorlevel 1 pause
