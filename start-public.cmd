@echo off
setlocal
cd /d "%~dp0"
if not defined FFR_PORT set "FFR_PORT=18765"
if not defined FFR_CPOLAR_REGION set "FFR_CPOLAR_REGION=cn_top"

set "CPOLAR_EXE="
if defined ATROL_CPOLAR_BIN if exist "%ATROL_CPOLAR_BIN%" set "CPOLAR_EXE=%ATROL_CPOLAR_BIN%"
if not defined CPOLAR_EXE if defined FFR_CPOLAR_BIN if exist "%FFR_CPOLAR_BIN%" set "CPOLAR_EXE=%FFR_CPOLAR_BIN%"
if not defined CPOLAR_EXE (
  for /f "delims=" %%P in ('where cpolar 2^>nul') do if not defined CPOLAR_EXE set "CPOLAR_EXE=%%P"
)
if not defined CPOLAR_EXE if exist "%ProgramFiles%\cpolar\cpolar.exe" set "CPOLAR_EXE=%ProgramFiles%\cpolar\cpolar.exe"
if not defined CPOLAR_EXE if exist "D:\cpolar\cpolar.exe" set "CPOLAR_EXE=D:\cpolar\cpolar.exe"

if not defined CPOLAR_EXE (
  echo [Error] cpolar.exe not found. Install cpolar or set ATROL_CPOLAR_BIN, or use Cloudflare Tunnel / Tailscale.
  pause
  exit /b 1
)

echo [Atrol] Starting cpolar HTTPS public tunnel for port %FFR_PORT% ...
"%CPOLAR_EXE%" http %FFR_PORT% -region=%FFR_CPOLAR_REGION%
