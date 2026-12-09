@echo off
rem Start the Clipsmith website (Windows). Double-click this file, or run it from a terminal.
rem Unlike web.ps1, this works even when PowerShell scripts are blocked.
cd /d "%~dp0"
".venv\Scripts\python.exe" -m clipper.web %*
pause
