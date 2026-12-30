@echo off
title B2B Sales Autopilot - Local Web App
color 0A
cls
echo.
echo ==========================================
echo B2B Sales Autopilot
echo ==========================================
echo.
echo Loading local B2B Sales Autopilot application...
echo.
echo.
echo ------------------------------------------
echo Prerequisites check
echo ------------------------------------------
echo.
REM Check Python
python --version >nul 2>&1
if %errorlevel% neq 0 (
    echo [ERROR] Python not found. Please install Python 3.10+.
    echo.
    pause
    exit /b 1
)
echo [OK] Python detected
echo.
REM Check if we're in the project directory
if not exist "app\main.py" (
    echo [ERROR] Project files not found.
    echo Please run this batch file from the B2B Sales Autopilot project directory.
    echo.
    pause
    exit /b 1
)
echo [OK] Project files found
echo.
REM Check Playwright browsers
echo Checking Playwright browsers...
python -c "from playwright.async_api import async_playwright; print('Playwright ready')" 2>&1 | find "ready" >nul
if %errorlevel% neq 0 (
    echo [WARNING] Installing Playwright browsers...
    python -m playwright install chromium 2>nul
)
echo [OK] Playwright ready
echo.
echo ------------------------------------------
echo Starting B2B Sales Autopilot...
echo ------------------------------------------
echo.
echo The web application will open at:
echo http://127.0.0.1:8000
echo.
echo Press Ctrl+C in this window to stop the server
echo.
echo.
REM Start the FastAPI application
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
echo.
echo.
echo B2B Sales Autopilot has stopped.
echo
pause