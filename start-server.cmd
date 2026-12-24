@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
if not defined FFR_PORT set "FFR_PORT=18765"
if not defined FFR_ALLOW_REGISTER set "FFR_ALLOW_REGISTER=0"
if not defined FFR_AUTO_PUBLIC set "FFR_AUTO_PUBLIC=1"

set "PY_EXE="
if defined ATROL_PYTHON if exist "%ATROL_PYTHON%" set "PY_EXE=%ATROL_PYTHON%"
if not defined PY_EXE if defined FFR_PYTHON if exist "%FFR_PYTHON%" set "PY_EXE=%FFR_PYTHON%"
if not defined PY_EXE if exist "%~dp0.venv\Scripts\python.exe" set "PY_EXE=%~dp0.venv\Scripts\python.exe"
if not defined PY_EXE if exist "D:\Freefall\brain\python\python.exe" set "PY_EXE=D:\Freefall\brain\python\python.exe"
if not defined PY_EXE (
  for /f "delims=" %%P in ('where python 2^>nul') do if not defined PY_EXE set "PY_EXE=%%P"
)
if not defined PY_EXE (
  echo [Atrol] Python 3.11+ not found. Please run setup.cmd first or set ATROL_PYTHON.
  pause
  exit /b 1
)

echo [Atrol] Starting center server on http://0.0.0.0:%FFR_PORT% (public register=%FFR_ALLOW_REGISTER%, auto public=%FFR_AUTO_PUBLIC%) ...
"%PY_EXE%" -B -X utf8 -m uvicorn server.app:app --app-dir "%CD%" --host 0.0.0.0 --port %FFR_PORT% --log-level warning --ws-ping-timeout 35 --proxy-headers --forwarded-allow-ips="127.0.0.1"
