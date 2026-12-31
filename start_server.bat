@echo off
cd /d "C:\Users\haris\skyway\venv\Scripts"
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --log-level warning