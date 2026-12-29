@echo off
cd /d "%~dp0"
set "PYTHONPATH=src"
if "%~1"=="" (
    python -m skyblitz.gui
) else (
    python -m skyblitz %*
)
if errorlevel 1 pause
