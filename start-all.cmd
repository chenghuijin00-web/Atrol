@echo off
setlocal
cd /d "%~dp0"
if not defined FFR_PORT set "FFR_PORT=18765"
if not defined FFR_ALLOW_REGISTER set "FFR_ALLOW_REGISTER=0"
if not defined FFR_AUTO_PUBLIC set "FFR_AUTO_PUBLIC=1"

set "NEED_SETUP=0"
if not exist "%~dp0web\dist\index.html" set "NEED_SETUP=1"
if not defined ATROL_PYTHON if not defined FFR_PYTHON if not exist "%~dp0.venv\Scripts\python.exe" if not exist "D:\Freefall\brain\python\python.exe" set "NEED_SETUP=1"

if "%NEED_SETUP%"=="1" (
  echo [Atrol] First launch detected, running setup.cmd ...
  call "%~dp0setup.cmd"
  if errorlevel 1 exit /b 1
)

echo [Atrol] Checking center server on port %FFR_PORT% ...
powershell -NoProfile -Command "if (Get-NetTCPConnection -LocalPort %FFR_PORT% -State Listen -ErrorAction SilentlyContinue) { exit 0 } else { exit 1 }"
if errorlevel 1 (
  echo [Atrol] Starting center server ...
  start "Atrol Server" /min "%~dp0start-server.cmd"
  powershell -NoProfile -Command "for ($i=0; $i -lt 25; $i++) { try { if ((Invoke-RestMethod 'http://127.0.0.1:%FFR_PORT%/api/health' -TimeoutSec 1).service -eq 'freefall-remote') {exit 0} } catch {} Start-Sleep -Milliseconds 400 }; exit 1"
  if errorlevel 1 (
    echo [Atrol] Center server failed to start. Check the Server window.
    pause
    exit /b 1
  )
) else (
  echo [Atrol] Center server already running on port %FFR_PORT%.
)

if exist "%~dp0data\agent-credential.json" (
  powershell -NoProfile -Command "if (Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'run_agent\.py' }) { exit 0 } else { exit 1 }"
  if errorlevel 1 (
    echo [Atrol] Starting local computer agent ...
    start "Atrol Agent" /min "%~dp0start-agent.cmd" run
  ) else (
    echo [Atrol] Local computer agent already running.
  )
) else (
  echo [Atrol] Pair this computer in the web console (Devices -> Pair Computer).
)
start "" "http://127.0.0.1:%FFR_PORT%"
echo [Atrol] Ready: http://127.0.0.1:%FFR_PORT%
