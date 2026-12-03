@echo off
cd /d "%~dp0"
title NOVA

echo ============================================
echo   NOVA Starting
echo   Bas bolo - "time kya hai"
echo ============================================
echo.

REM Absolute path: nova_stop.bat sirf ISI installation ka main.py pehchaan ke band kare.
start "NOVA" /min cmd /c "python "%~dp0main.py" --continuous"

echo NOVA ready hai Boss - HUD bottom-right mein.
timeout /t 2 /nobreak >nul
