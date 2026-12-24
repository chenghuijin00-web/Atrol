@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"

echo ==================================================
echo   Atrol First-Time Setup
echo ==================================================

set "PY_EXE="
if defined ATROL_PYTHON if exist "%ATROL_PYTHON%" set "PY_EXE=%ATROL_PYTHON%"
if not defined PY_EXE if defined FFR_PYTHON if exist "%FFR_PYTHON%" set "PY_EXE=%FFR_PYTHON%"
if not defined PY_EXE if exist "%~dp0.venv\Scripts\python.exe" set "PY_EXE=%~dp0.venv\Scripts\python.exe"

if not defined PY_EXE (
  if exist "D:\Freefall\brain\python\python.exe" (
    set "PY_EXE=D:\Freefall\brain\python\python.exe"
    echo [Atrol] Using existing Freefall Python runtime: %PY_EXE%
  )
)

if not defined PY_EXE (
  where py >nul 2>nul && (
    echo [Atrol] Creating local virtualenv .venv using py -3 ...
    py -3 -m venv "%~dp0.venv"
  ) || (
    where python >nul 2>nul && (
      echo [Atrol] Creating local virtualenv .venv using python ...
      python -m venv "%~dp0.venv"
    ) || (
      echo [Error] Python 3.11+ not found. Please install Python 3.11+ from https://www.python.org/downloads/ and re-run setup.cmd.
      pause
      exit /b 1
    )
  )
  if not exist "%~dp0.venv\Scripts\python.exe" (
    echo [Error] Failed to create .venv.
    pause
    exit /b 1
  )
  set "PY_EXE=%~dp0.venv\Scripts\python.exe"
)

"%PY_EXE%" -c "import starlette, uvicorn, pydantic, cryptography, httpx, websockets, mss, PIL" >nul 2>nul
if errorlevel 1 (
  echo [Atrol] Installing Python dependencies from requirements.txt ...
  "%PY_EXE%" -m pip install --upgrade pip
  "%PY_EXE%" -m pip install -r "%~dp0requirements.txt"
  if errorlevel 1 (
    echo [Error] Python dependency installation failed.
    pause
    exit /b 1
  )
) else (
  echo [Atrol] Python dependencies already satisfied.
)

if not exist "%~dp0web\dist\index.html" (
  where npm >nul 2>nul
  if errorlevel 1 (
    echo [Error] Node.js / npm not found. Please install Node.js 18+ from https://nodejs.org/ and re-run setup.cmd.
    pause
    exit /b 1
  )
  echo [Atrol] Building web console in web\ ...
  pushd "%~dp0web"
  if not exist "node_modules" (
    call npm install
    if errorlevel 1 (
      popd
      echo [Error] npm install failed.
      pause
      exit /b 1
    )
  )
  call npm run build
  if errorlevel 1 (
    popd
    echo [Error] Frontend build failed.
    pause
    exit /b 1
  )
  popd
) else (
  echo [Atrol] Web console build already present.
)

echo.
echo [Atrol] Setup complete! Run start-all.cmd to launch Atrol.
exit /b 0
