@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" call setup.cmd
".venv\Scripts\python.exe" -B -c "import cryptg, telethon, pydantic" 2>nul
if errorlevel 1 (
  echo Run setup.cmd to install the new dependencies first.
  pause
  exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" -X utf8 -B gui.py

