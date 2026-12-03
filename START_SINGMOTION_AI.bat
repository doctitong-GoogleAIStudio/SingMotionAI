@echo off
rem SingMotion AI - start the local testing interface (http://127.0.0.1:7860, this PC only)
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo The environment is not set up yet. Running install.ps1 first...
  powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1" || goto :fail
)
start "" /b cmd /c "timeout /t 6 >nul & start http://127.0.0.1:7860"
".venv\Scripts\python.exe" app.py
goto :eof
:fail
echo Setup failed - see the messages above.
pause
