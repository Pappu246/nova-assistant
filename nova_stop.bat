@echo off
setlocal
cd /d "%~dp0"
title Stop NOVA assistant
echo Stopping NOVA...

REM Sirf ISI installation ka NOVA band hota hai:
REM   nova_startup.bat  ->  start "NOVA" /min cmd /c ""%~dp0.venv\Scripts\python.exe" "%~dp0main.py" --continuous"
REM Python process tabhi chuna jaata hai jab uski command line me is folder ka poora
REM path + main.py / rt_main.py ho. Window title ("NOVA") ya image name (python.exe,
REM chromium.exe) se global kill NAHI - doosri NOVA copy, doosre python program aur
REM user ka apna browser safe rehte hain.
REM taskkill /T = us NOVA process ka poora tree (uske child, jaise browser-use ka
REM chromium) bhi band; python band hote hi "cmd /c" wali NOVA window khud band ho jaati hai.
REM Path env var se jaata hai, taaki folder naam me quote/space se command na toote.
set "NOVA_DIR=%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -Command "$d = $env:NOVA_DIR.ToLowerInvariant(); $mine = @(($d + 'main.py'), ($d + 'rt_main.py')); Get-CimInstance Win32_Process | Where-Object { ($_.Name -eq 'python.exe' -or $_.Name -eq 'pythonw.exe') -and $_.CommandLine } | Where-Object { $cl = $_.CommandLine.ToLowerInvariant(); @($mine | Where-Object { $cl.Contains($_) }).Count -gt 0 } | ForEach-Object { & taskkill.exe /PID $_.ProcessId /T /F | Out-Null }" >nul 2>&1

echo.
echo NOVA band ho gaya Boss.
timeout /t 2 /nobreak >nul
endlocal
