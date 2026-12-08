@echo off
rem SingMotion AI - start the local testing interface (http://127.0.0.1:7860, this PC only)
rem - sets up the environment on first use (install.ps1)
rem - stops an older copy of this app still running on port 7860, so code, .env and default changes load
rem - shows the default generator, cost per 10 s video and the budget left
rem - opens the browser once the app answers; keeps this window open if the app stops with an error
setlocal
cd /d "%~dp0"
title SingMotion AI
set "PYTHONIOENCODING=utf-8"

if not exist ".venv\Scripts\python.exe" (
  echo The environment is not set up yet. Running install.ps1 first...
  powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1" || goto :fail
)

rem Stop an older copy of THIS app (our .venv python running app.py) that still holds port 7860.
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$c = Get-NetTCPConnection -LocalPort 7860 -State Listen -ErrorAction SilentlyContinue;" ^
  "foreach ($x in $c) { $p = Get-CimInstance Win32_Process -Filter ('ProcessId=' + $x.OwningProcess);" ^
  "  if ($p.CommandLine -like '*SingMotion AI*python.exe*app.py*') { Write-Host ('Stopping the older SingMotion AI app (started ' + $p.CreationDate + ')...'); Stop-Process -Id $p.ProcessId -Force }" ^
  "  else { Write-Host ('Port 7860 is used by another program: ' + $p.Name + '. Close it and start again.'); exit 1 } }" ^
  "exit 0" ^
  || goto :fail
rem ("exit 0": when the port is free, Get-NetTCPConnection finds nothing and PowerShell would exit 1 without it)

echo.
echo SingMotion AI
".venv\Scripts\python.exe" scripts\startup_status.py
echo.

rem Open the browser as soon as the app answers (up to 2 minutes).
start "" /b powershell -NoProfile -WindowStyle Hidden -Command ^
  "for ($i = 0; $i -lt 120; $i++) { try { Invoke-WebRequest http://127.0.0.1:7860 -UseBasicParsing -TimeoutSec 2 | Out-Null; Start-Process 'http://127.0.0.1:7860'; break } catch { Start-Sleep 1 } }"

".venv\Scripts\python.exe" app.py
if errorlevel 1 goto :fail
goto :eof

:fail
echo.
echo SingMotion AI stopped with an error - see the messages above.
pause
