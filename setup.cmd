@echo off
setlocal
cd /d "%~dp0"
if not exist "backend\.venv\Scripts\python.exe" (
  py -3 -m venv backend\.venv
  if errorlevel 1 goto failed
)
"backend\.venv\Scripts\python.exe" -m pip install -r backend\requirements.lock.txt
if errorlevel 1 goto failed
pushd frontend
call npm.cmd ci --no-audit --no-fund
if errorlevel 1 (
  popd
  goto failed
)
call npm.cmd run build
if errorlevel 1 (
  popd
  goto failed
)
popd
echo Setup completed. Run start.cmd.
pause
exit /b 0
:failed
echo Setup failed. Review the message above.
pause
exit /b 1
