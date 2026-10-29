@echo off
setlocal
cd /d "%~dp0"
if exist "%~dp0dist\RithmPulse.exe" (
  start "" "%~dp0dist\RithmPulse.exe"
  exit /b 0
)
where pythonw >nul 2>&1
if not errorlevel 1 (
  start "" pythonw "%~dp0src\watch.py" 2>nul
  exit /b 0
)
where python >nul 2>&1
if errorlevel 1 (
  echo python not in PATH and dist\RithmPulse.exe missing
  pause
  exit /b 1
)
python "%~dp0src\watch.py"
