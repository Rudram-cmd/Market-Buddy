@echo off
cd /d "%~dp0"
echo Starting NSE Stock Buddy...
echo Keep this window open while using the app.
echo.
py app.py
if errorlevel 1 (
  echo.
  echo The app stopped. Read the error above.
  pause
)
