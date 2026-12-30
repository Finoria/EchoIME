@echo off
cd /d "%~dp0"
if not exist "work\echo11\standalone\base_dict\solo.db" (
  echo Run .venv\Scripts\python.exe -m lab.build_solo first.
  pause
  exit /b 1
)
start "" "%~dp0.venv\Scripts\pythonw.exe" -E -s -B -m lab.solo
