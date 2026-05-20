@echo off
title YT Pipeline
color 0A

echo.
echo  ======================================
echo   YT Pipeline - Starting server...
echo  ======================================
echo.

REM Check Python
python --version >nul 2>&1
if errorlevel 1 (
    echo  ERROR: Python not found. Install from python.org
    pause & exit /b 1
)

REM Create venv if missing
if not exist "venv\Scripts\activate.bat" (
    echo  Creating virtual environment...
    python -m venv venv
)

REM Activate and install deps
call venv\Scripts\activate.bat

echo  Installing / updating dependencies...
pip install -q -r requirements.txt

REM Create dirs
if not exist "auth"      mkdir auth
if not exist "downloads" mkdir downloads
if not exist "logs"      mkdir logs

REM Warn about secrets
if not exist "auth\client_secrets.json" (
    echo.
    echo  WARNING: auth\client_secrets.json not found!
    echo  See SETUP.md for instructions on getting your OAuth credentials.
    echo.
)

echo.
echo  Open http://localhost:5000 in your browser
echo  Press Ctrl+C to stop the server
echo.

python server.py
pause
