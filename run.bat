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

if "%NO_PROXY%"=="" set NO_PROXY=127.0.0.1,localhost
if "%no_proxy%"=="" set no_proxy=127.0.0.1,localhost

set ARGS=
if not "%HOST%"=="" set ARGS=%ARGS% --host "%HOST%"
if not "%PORT%"=="" set ARGS=%ARGS% --port "%PORT%"
".venv\Scripts\python.exe" app.py %ARGS%
