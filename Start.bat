@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
  echo First install: run Setup.bat
  pause
  exit /b 1
)
start "Zapret Desk" ".venv\Scripts\pythonw.exe" "%~dp0main.py"
