@echo off
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 (
  python app.py --fresh %*
) else (
  py -3 app.py --fresh %*
)
if errorlevel 1 pause
