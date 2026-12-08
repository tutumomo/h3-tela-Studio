@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
  where py >nul 2>nul
  if %errorlevel%==0 (
    py -3 -m venv .venv
  ) else (
    python -m venv .venv
  )
  if errorlevel 1 (
    echo Failed to create .venv. Please install Python 3.10+.
    pause
    exit /b 1
  )
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt
  if errorlevel 1 (
    echo Failed to install dependencies.
    pause
    exit /b 1
  )
)

if "%HOST%"=="" set HOST=127.0.0.1
if "%PORT%"=="" set PORT=7870
if "%NO_PROXY%"=="" set NO_PROXY=127.0.0.1,localhost
if "%no_proxy%"=="" set no_proxy=127.0.0.1,localhost

echo tela-Studio starting on http://%HOST%:%PORT%
".venv\Scripts\python.exe" app.py --host "%HOST%" --port "%PORT%"
