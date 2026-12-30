@echo off
title Skyway - B2B Sales Autopilot
cd /d "%~dp0"

set "PY=python"
where py >nul 2>&1 && set "PY=py -3"
%PY% -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python 3.10 or newer was not found. Install it from https://www.python.org/downloads/
    echo         and tick "Add python.exe to PATH".
    pause
    exit /b 1
)

if not exist "venv\Scripts\python.exe" (
    echo Preparing Skyway. This happens only once and takes a few minutes...
    %PY% -m venv venv
    if errorlevel 1 goto failed
)
fc /b requirements.txt venv\installed.txt >nul 2>&1
if errorlevel 1 (
    echo Installing packages...
    venv\Scripts\python.exe -m pip install -q -r requirements.txt
    if errorlevel 1 goto failed
    venv\Scripts\python.exe -m playwright install chromium
    if errorlevel 1 echo [NOTE] No own browser was installed. Skyway uses Chrome or Edge instead.
    copy /y requirements.txt venv\installed.txt >nul
)

echo.
echo Skyway runs at http://127.0.0.1:8000
echo Keep this window open. Press Ctrl+C to stop.
echo.
start "" /b cmd /c "timeout /t 3 /nobreak >nul & start http://127.0.0.1:8000"
venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --log-level warning
pause
exit /b

:failed
echo [ERROR] The installation did not work. Check the internet connection and start again.
pause
exit /b 1
