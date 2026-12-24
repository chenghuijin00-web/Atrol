@echo off
setlocal
cd /d "%~dp0"
call "%~dp0start-agent.cmd" setup
if errorlevel 1 pause
