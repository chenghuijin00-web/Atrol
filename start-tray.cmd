@echo off
setlocal
cd /d "%~dp0"
if not exist "FreefallRemote.exe" (
  echo [Atrol] Build the desktop app first:
  echo powershell -NoProfile -ExecutionPolicy Bypass -File desktop\build.ps1
  pause
  exit /b 1
)
start "" "%~dp0FreefallRemote.exe" --tray
