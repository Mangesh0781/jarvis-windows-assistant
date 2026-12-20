@echo off
cd /d "%~dp0"
if exist ".venv\Scripts\activate.bat" (
    call ".venv\Scripts\activate.bat"
)
python jarvis.py
if errorlevel 1 (
    echo.
    echo Jarvis exited with an error. Check logs\jarvis.log for details.
    pause
)
