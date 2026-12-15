@echo off
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" aurelius.py
) else (
    python aurelius.py
)
pause
