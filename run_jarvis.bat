@echo off
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" jarvis.py
) else (
    python jarvis.py
)
pause
