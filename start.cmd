@echo off
setlocal
cd /d "%~dp0"
if not exist "backend\.venv\Scripts\python.exe" (
  echo Python environment missing. Run setup.cmd first.
  pause
  exit /b 1
)
if not exist "frontend\dist\index.html" (
  echo Frontend build missing. Run setup.cmd first.
  pause
  exit /b 1
)
set PYTHONIOENCODING=utf-8
"backend\.venv\Scripts\python.exe" -B "backend\run.py" --port 8768
if errorlevel 1 pause
