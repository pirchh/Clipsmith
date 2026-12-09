@echo off
rem One-time setup on Windows. Double-click this file, or run it from a terminal.
rem Runs install.ps1 for this one time only, even when PowerShell scripts are blocked on this PC.
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1"
pause
