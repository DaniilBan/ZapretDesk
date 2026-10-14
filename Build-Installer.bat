@echo off
setlocal
cd /d "%~dp0"
set "ZAPRET_BUILD_PY=%~dp0.venv\Scripts\python.exe"
if defined VIRTUAL_ENV if exist "%VIRTUAL_ENV%\Scripts\python.exe" set "ZAPRET_BUILD_PY=%VIRTUAL_ENV%\Scripts\python.exe"
rem Optionally set ZAPRET_ISCC to the full path of your Inno Setup compiler.
if defined ZAPRET_ISCC if not exist "%ZAPRET_ISCC%" set "ZAPRET_ISCC="
if not defined ZAPRET_ISCC if exist "%ProgramFiles%\Inno Setup 7\ISCC.exe" set "ZAPRET_ISCC=%ProgramFiles%\Inno Setup 7\ISCC.exe"
if not defined ZAPRET_ISCC if exist "%ProgramFiles(x86)%\Inno Setup 7\ISCC.exe" set "ZAPRET_ISCC=%ProgramFiles(x86)%\Inno Setup 7\ISCC.exe"
if not defined ZAPRET_ISCC if exist "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" set "ZAPRET_ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if not defined ZAPRET_ISCC if exist "%ProgramFiles%\Inno Setup 6\ISCC.exe" set "ZAPRET_ISCC=%ProgramFiles%\Inno Setup 6\ISCC.exe"
if not defined ZAPRET_ISCC for /f "delims=" %%I in ('where ISCC.exe 2^>nul') do set "ZAPRET_ISCC=%%I"
if not defined ZAPRET_ISCC (
  echo Install Inno Setup 6 or 7 from https://jrsoftware.org/isdl.php
  echo Or set ZAPRET_ISCC to the full path of ISCC.exe.
  if /I not "%~1"=="--no-pause" pause
  exit /b 1
)
echo Step 1 of 2: building the application...
call Build-EXE.bat --no-pause
if errorlevel 1 goto failed
echo Step 2 of 2: building the installer...
"%ZAPRET_ISCC%" "installer.iss"
if errorlevel 1 goto failed
"%ZAPRET_BUILD_PY%" scripts\release_checks.py --checksums
if errorlevel 1 goto failed
echo.
echo Ready! Share the EXE from the installer-output folder.
echo The recipient does not need Python, PyCharm or Inno Setup.
if /I not "%~1"=="--no-pause" pause
exit /b 0
:failed
echo Installer build failed. Read the error above.
if /I not "%~1"=="--no-pause" pause
exit /b 1
