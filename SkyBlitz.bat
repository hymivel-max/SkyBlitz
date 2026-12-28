@echo off
cd /d "%~dp0"
set "PYTHONPATH=src"
python -m freefall.gui
if errorlevel 1 pause
