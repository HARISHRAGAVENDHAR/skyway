#!/bin/bash
# run.sh - Start the B2B Sales Autopilot application

echo "Starting B2B Sales Autopilot..."
cd "$(dirname "$0")"

# Check if Python packages are installed
if [ ! -d "venv" ]; then
    echo "Creating virtual environment..."
    python -m venv venv
fi

# Activate virtual environment
source venv/bin/activate

# Install dependencies
echo "Installing dependencies..."
pip install -r requirements.txt

# Install Playwright browsers if needed
echo "Checking Playwright browsers..."
python -c "from playwright.async_api import async_playwright; print('Playwright available')" 2>/dev/null || python -m playwright install chromium

# Start the application
echo "Starting FastAPI server on http://127.0.0.1:8000"
uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload