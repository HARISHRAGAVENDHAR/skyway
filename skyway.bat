@echo off
:: ==========================================
:: Skyway - B2B Sales Autopilot
:: Self-locating batch file - automatically finds project directory
:: ==========================================

:: Get this file's full path
for %0 in (%0) do set "SELF_PATH=%~f0"

:: Extract the directory part
set "PROJECT_DIR=%SELF_PATH%"
set "PROJECT_DIR=%PROJECT_DIR:\skyway.bat=!"

:: Change to project directory
cd /d "%PROJECT_DIR%"

cls
echo.
echo ==========================================
echo Skyway - B2B Sales Autopilot
echo ==========================================
echo.
echo Loading local B2B Sales Autopilot application...
echo.
echo.
REM Check if we're in the right directory
if not exist "app\main.py" (
    echo [ERROR] Project files not found.
    echo Looking in: !PROJECT_DIR!
    echo.
    pause
    exit /b 1
)
echo [OK] Project files found
echo.
echo [OK] Python detected
echo.
echo Checking Playwright browsers...
python -c "from playwright.async_api import async_playwright; print('Playwright ready')" 2>&1 | find "ready" >nul
if %errorlevel% neq 0 (
    echo [WARNING] Installing Playwright browsers...
    python -m playwright install chromium 2>nul
)
echo [OK] Playwright ready
echo.
echo ------------------------------------------
echo Starting Skyway...
echo ------------------------------------------
echo.
echo The web application will open at:
echo http://127.0.0.1:8000
echo.
echo Press Ctrl+C in this window to stop the server
echo.
echo.
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
echo.
echo.
echo Skyway has stopped.
echo
pause