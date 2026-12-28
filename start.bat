@echo off
cd /d "%~dp0"
title Xianyu Hub

if not exist ".venv\Scripts\python.exe" (
  echo [First run] Creating venv and installing dependencies...
  python -m venv .venv
  .venv\Scripts\python.exe -m pip install -r requirements.txt
  .venv\Scripts\playwright.exe install chromium
)

echo Starting Xianyu Hub ... http://127.0.0.1:8765
.venv\Scripts\python.exe run.py
echo.
echo Server stopped. Press any key to close.
pause >nul
