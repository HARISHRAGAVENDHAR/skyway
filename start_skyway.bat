@echo off
title Skyway - B2B Sales Autopilot
echo.
echo ==========================================
echo Skyway - B2B Sales Autopilot
echo ==========================================
echo.
echo Checking dependencies...
echo.
:: Install required dependencies if needed
python -m pip install tldextract aiohttp --quiet 2>nul
echo.
:: Change to project directory
cd "C:\Users\haris\.gemini\antigravity-cli\brain\e5562a47-41f1-4460-8ebf-56ae2684ede5\project"
echo.
echo [OK] Project directory set
echo.
:: Start the application
echo Starting server...
python -m uvicorn app.main:app --port 8000 --reload --app-dir "%CD%"
echo.
echo.
echo Server starting...
echo.
echo Open your web browser and go to:
echo http://127.0.0.1:8000
echo.
echo Press Ctrl+C to stop the server
timeout /t 15 /nobreak >nul