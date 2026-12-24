@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"

set "PY_EXE="
if defined ATROL_PYTHON if exist "%ATROL_PYTHON%" set "PY_EXE=%ATROL_PYTHON%"
if not defined PY_EXE if defined FFR_PYTHON if exist "%FFR_PYTHON%" set "PY_EXE=%FFR_PYTHON%"
if not defined PY_EXE if exist "%~dp0.venv\Scripts\python.exe" set "PY_EXE=%~dp0.venv\Scripts\python.exe"
if not defined PY_EXE if exist "D:\Freefall\brain\python\python.exe" set "PY_EXE=D:\Freefall\brain\python\python.exe"
if not defined PY_EXE (
  for /f "delims=" %%P in ('where python 2^>nul') do if not defined PY_EXE set "PY_EXE=%%P"
)
if not defined PY_EXE (
  echo [Atrol] Python 3.11+ not found. Install Python 3.11+, run setup.cmd (or pip install -r requirements-agent.txt), or set ATROL_PYTHON.
  exit /b 1
)

if "%~1"=="" (
  "%PY_EXE%" -B "%~dp0run_agent.py" run
) else (
  "%PY_EXE%" -B "%~dp0run_agent.py" %*
)
