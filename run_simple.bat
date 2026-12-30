@echo off
cd "C:\Users\haris\.gemini\antigravity-cli\brain\e5562a47-41f1-4460-8ebf-56ae2684ede5\project"
python -m pip install tldextract aiohttp --quiet 2>nul
echo Starting Skyway...
python -c "import uvicorn; uvicorn.run('app.main:app', host='127.0.0.1', port=8000, reload=False)"
echo.
echo Open browser to: http://127.0.0.1:8000
timeout /t 5 /nobreak >nul