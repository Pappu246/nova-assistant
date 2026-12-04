@echo off
cd /d "%~dp0"
title NOVA

echo ============================================
echo   NOVA Starting
echo   Bas bolo - "time kya hai"
echo ============================================
echo.

REM NOVA ke packages isi folder ke .venv me install hote hain (README: Installation).
REM System "python" (jaise 3.14) me woh packages nahi hote, isliye NOVA minimised
REM window me chupchaap crash ho jaata tha. Ab sirf .venv ka Python chalta hai.
if not exist "%~dp0.venv\Scripts\python.exe" goto :no_venv

REM Absolute path: nova_stop.bat sirf ISI installation ka main.py pehchaan ke band kare.
start "NOVA" /min cmd /c ""%~dp0.venv\Scripts\python.exe" "%~dp0main.py" --continuous"

echo NOVA ready hai Boss - HUD bottom-right mein.
timeout /t 2 /nobreak >nul
exit /b 0

:no_venv
echo NOVA start nahi hua: .venv nahi mila
echo   %~dp0.venv\Scripts\python.exe
echo.
echo Is folder me ek baar ye chalao - Python 3.12 chahiye:
echo   py -3.12 -m venv .venv
echo   .venv\Scripts\python.exe -m pip install -r requirements.txt
echo.
pause
exit /b 1
