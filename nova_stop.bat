@echo off
setlocal
cd /d "%~dp0"
REM Is window ka title "NOVA" se shuru NAHI hona chahiye, warna neeche wala
REM WINDOWTITLE filter isi stop script ko bhi maar dega.
title Stop NOVA assistant
echo Stopping NOVA...

REM 1) nova_startup.bat ye chalata hai:  start "NOVA" /min cmd /c "python main.py --continuous"
REM    Chalte waqt cmd us window ka title "NOVA - python  main.py --continuous" kar deta hai.
REM    /T = poora process tree (cmd + python) band; sirf window band karne se python bach sakta tha.
taskkill /FI "WINDOWTITLE eq NOVA" /T /F >nul 2>&1
taskkill /FI "WINDOWTITLE eq NOVA - *" /T /F >nul 2>&1

REM 2) Fallback: agar title badal gaya ho to sirf NOVA ke python process (command line se match):
REM    "main.py --continuous" (startup shortcut) ya "rt_main.py" (realtime mode).
REM    Koi aur python program nahi chhuta.
powershell -NoProfile -ExecutionPolicy Bypass -Command "Get-CimInstance Win32_Process | Where-Object { ($_.Name -eq 'python.exe' -or $_.Name -eq 'pythonw.exe') -and ($_.CommandLine -match 'main\.py\s+--continuous' -or $_.CommandLine -match 'rt_main\.py') } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }" >nul 2>&1

REM 3) Sirf Playwright (browser-use) wala bundled chromium band karo - user ka apna
REM    Chrome/Chromium/Edge kabhi nahi. Pehle yahan saare chromium.exe force-kill hote the.
powershell -NoProfile -ExecutionPolicy Bypass -Command "Get-CimInstance Win32_Process | Where-Object { $_.Name -eq 'chromium.exe' -and $_.ExecutablePath -like '*ms-playwright*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }" >nul 2>&1

echo.
echo NOVA band ho gaya Boss.
timeout /t 2 /nobreak >nul
endlocal
