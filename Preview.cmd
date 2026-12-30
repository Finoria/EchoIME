@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
    echo Please follow GETTING_STARTED.md to set up Python 3.12 first.
    pause
    exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" -E -s -B -X utf8 "%~dp0center.py" --dual
