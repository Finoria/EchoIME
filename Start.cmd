@echo off
cd /d "%~dp0"
python echo.pyw
if errorlevel 1 pause
