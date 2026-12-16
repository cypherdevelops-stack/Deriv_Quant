@echo off
setlocal
cd /d "%~dp0"
if not exist .venv-standard\Scripts\python.exe (
  echo Creating standard Python virtual environment...
  py -m venv .venv-standard
  if errorlevel 1 goto failed
)
call .venv-standard\Scripts\activate.bat
python -m scripts.windows_runner
if errorlevel 1 goto failed
goto done
:failed
echo Deriv Quant launcher stopped because setup or migration failed.
pause
:done
endlocal
