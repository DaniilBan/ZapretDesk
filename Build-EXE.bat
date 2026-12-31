@echo off
setlocal
cd /d "%~dp0"
set "ZAPRET_BUILD_PY=%~dp0.venv\Scripts\python.exe"
if defined VIRTUAL_ENV if exist "%VIRTUAL_ENV%\Scripts\python.exe" set "ZAPRET_BUILD_PY=%VIRTUAL_ENV%\Scripts\python.exe"
if not exist "%ZAPRET_BUILD_PY%" (
  echo Run Setup.bat first.
  if /I not "%~1"=="--no-pause" pause
  exit /b 1
)
"%ZAPRET_BUILD_PY%" -c "import struct,sys; assert sys.platform == 'win32' and struct.calcsize('P') == 8, 'Windows x64 Python is required'"
if errorlevel 1 goto failed
"%ZAPRET_BUILD_PY%" -m pip install -r requirements-lock.txt
if errorlevel 1 goto failed
"%ZAPRET_BUILD_PY%" scripts\release_checks.py
if errorlevel 1 goto failed
"%ZAPRET_BUILD_PY%" scripts\collect_licenses.py
if errorlevel 1 goto failed
rem Use the same native fonts/platform as the Windows application.
set "QT_QPA_PLATFORM=windows"
set "PYTHONUTF8=1"
"%ZAPRET_BUILD_PY%" -m unittest discover -s tests
if errorlevel 1 goto failed
"%ZAPRET_BUILD_PY%" -m PyInstaller --noconfirm --clean --windowed --onedir --uac-admin --name ZapretDesk --hidden-import win32timezone --icon "assets\app.ico" --add-data "assets:assets" --add-data "release-channel.json:." --add-data "LICENSE:." --add-data "PRIVACY.md:." --add-data "THIRD-PARTY-NOTICES.md:." --add-data "TELEGRAM.md:." --add-data "licenses:licenses" main.py
if errorlevel 1 goto failed
set "ZAPRET_CSC=%SystemRoot%\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
if not exist "%ZAPRET_CSC%" goto failed
"%ZAPRET_CSC%" /nologo /target:winexe /platform:x64 /optimize+ /utf8output /codepage:65001 /reference:System.Windows.Forms.dll /out:dist\ZapretDesk\DeskUpdate.exe scripts\DeskUpdate.cs
if errorlevel 1 goto failed
echo Ready: dist\ZapretDesk\ZapretDesk.exe
echo Keep the whole dist\ZapretDesk folder together. It no longer needs Python.
if /I not "%~1"=="--no-pause" pause
exit /b 0
:failed
echo Build failed. Read the error above.
if /I not "%~1"=="--no-pause" pause
exit /b 1
