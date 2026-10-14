@echo off
setlocal
cd /d "%~dp0"
echo Installing Zapret Desk. Python 3.12 x64 is required.
py -3.12 -c "import struct; assert struct.calcsize('P') == 8" >nul 2>&1
if errorlevel 1 (
  echo Install Python 3.12 x64 from https://www.python.org/downloads/windows/
  echo Enable the Python launcher during installation. Then run Setup.bat again.
  pause
  exit /b 1
)
if not exist ".venv\Scripts\python.exe" py -3.12 -m venv .venv
if errorlevel 1 goto failed
".venv\Scripts\python.exe" -m pip install -r requirements-lock.txt
if errorlevel 1 goto failed
echo Setup complete. Starting the app...
call Start.bat
exit /b 0
:failed
echo Installation failed. Check the error above and your Internet connection.
pause
exit /b 1
