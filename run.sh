#!/bin/bash
# Starts Skyway. The first start installs everything it needs.
set -e
cd "$(dirname "$0")"

if [ ! -x venv/bin/python ]; then
    echo "Preparing Skyway. This happens only once and takes a few minutes..."
    python3 -m venv venv
fi
if ! cmp -s requirements.txt venv/installed.txt; then
    echo "Installing packages..."
    venv/bin/python -m pip install -q -r requirements.txt
    venv/bin/python -m playwright install chromium || echo "No own browser was installed. Skyway uses Chrome instead."
    cp requirements.txt venv/installed.txt
fi

echo "Skyway runs at http://127.0.0.1:8000 (press Ctrl+C to stop)"
exec venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --log-level warning
