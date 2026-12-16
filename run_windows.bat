@echo off
cd /d "%~dp0"
if not exist .venv-standard (
  py -m venv .venv-standard
)
call .venv-standard\Scripts\activate.bat
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
if not exist .env copy .env.example .env
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
pause
