@echo off
setlocal
cd /d "%~dp0"
echo Close the normal Freefall Remote Agent first.
echo Elevated remote input affects administrator windows. Only continue on a trusted computer.
choice /C YN /N /M "Run the paired Agent with administrator privileges? [Y/N] "
if errorlevel 2 exit /b 1
powershell -NoProfile -Command "Start-Process -FilePath (Join-Path (Get-Location) 'start-agent.cmd') -ArgumentList 'run' -Verb RunAs"
