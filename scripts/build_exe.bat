@echo off
setlocal EnableExtensions
cd /d "%~dp0.."
title Build CleanSweep
echo.
echo   Building CleanSweep
echo   -------------------
echo   This takes a few minutes the first time.
echo.

set "PY="
for %%V in (3.12 3.13 3.11 3.10) do (
  if not defined PY (
    py -%%V -c "import sys" >nul 2>&1 && set "PY=py -%%V"
  )
)
if not defined PY (
  python -c "import sys; sys.exit(0 if sys.version_info[:2]>=(3,10) else 1)" >nul 2>&1 && set "PY=python"
)
if not defined PY (
  echo   Python 3.10 or newer is needed. Get it from https://www.python.org/downloads/
  pause
  exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
  %PY% -m venv .venv
  if errorlevel 1 ( echo   Couldn't create the Python environment. & pause & exit /b 1 )
)
set "VPY=.venv\Scripts\python.exe"
echo   [1/2] Installing packages...
"%VPY%" -m pip install --upgrade pip --disable-pip-version-check -q
"%VPY%" -m pip install -U --disable-pip-version-check -q -r requirements.txt pyinstaller
if errorlevel 1 ( echo   Package install failed. Check your internet connection and try again. & pause & exit /b 1 )

echo   [2/2] Packaging...
"%VPY%" scripts\build.py
if errorlevel 1 ( echo. & echo   Build failed. Scroll up for the error. & pause & exit /b 1 )

echo.
echo   Done! Everything is in %CD%\dist
start "" explorer dist
pause
