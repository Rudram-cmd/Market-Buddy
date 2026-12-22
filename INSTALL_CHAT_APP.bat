@echo off
cd /d "%~dp0"
echo Installing Stock Buddy app requirements...
py -m pip install -r requirements_chat_app.txt
if errorlevel 1 (
  echo.
  echo Installation failed. Check that Python is installed and try again.
  pause
  exit /b 1
)
echo.
echo Installation complete.
pause
