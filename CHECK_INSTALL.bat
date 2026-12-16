@echo off
cd /d "%~dp0"
if not exist .venv-standard\Scripts\python.exe (
  echo Virtual environment not found. Run run_windows.bat first.
  exit /b 1
)
.venv-standard\Scripts\python.exe -m pip install -r requirements-dev.txt
.venv-standard\Scripts\python.exe -m compileall -q backend
.venv-standard\Scripts\python.exe -m pytest -q tests
