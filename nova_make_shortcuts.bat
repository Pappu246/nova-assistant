@echo off
setlocal
cd /d "%~dp0"
title Make NOVA shortcuts
echo NOVA Start / NOVA Stop shortcuts bana raha hoon...

REM Desktop par do shortcut banata hai jo ISI folder ki files chalate hain:
REM   "NOVA Start.lnk" -> nova_startup.bat   (NOVA minimised window me)
REM   "NOVA Stop.lnk"  -> nova_stop.bat      (sirf isi folder ka NOVA band)
REM Sirf in do naam ke shortcut likhe/overwrite hote hain; Desktop ki koi aur file
REM nahi chhuti. Dono target files PEHLE check hoti hain: ek bhi gayab ho toh koi
REM shortcut nahi banta (adhoora kaam nahi). Folder ka path env var se jaata hai (space/quote se command na toote).
REM NOVA_SHORTCUT_DIR set ho toh Desktop ki jagah wahan banate hain (tests ke liye).
set "NOVA_DIR=%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -Command "$d = $env:NOVA_DIR; $out = $env:NOVA_SHORTCUT_DIR; if (-not $out) { $out = [Environment]::GetFolderPath('Desktop') }; if (-not (Test-Path -LiteralPath $out -PathType Container)) { Write-Output ('FAIL: folder nahi mila: ' + $out); exit 2 }; $items = @(@('NOVA Start', 'nova_startup.bat', 7), @('NOVA Stop', 'nova_stop.bat', 1)); foreach ($p in $items) { $target = Join-Path $d $p[1]; if (-not (Test-Path -LiteralPath $target -PathType Leaf)) { Write-Output ('FAIL: file nahi mili: ' + $target); exit 3 } }; $sh = New-Object -ComObject WScript.Shell; foreach ($p in $items) { $target = Join-Path $d $p[1]; $lnk = $sh.CreateShortcut((Join-Path $out ($p[0] + '.lnk'))); $lnk.TargetPath = $target; $lnk.WorkingDirectory = $d.TrimEnd('\'); $lnk.WindowStyle = $p[2]; $lnk.Description = $p[0] + ' (' + $d + ')'; $lnk.Save(); Write-Output ('OK: ' + $p[0] + ' -> ' + $target) }"
if errorlevel 1 (
    echo.
    echo Shortcut nahi bane. Upar ka FAIL message dekho.
    pause
    endlocal
    exit /b 1
)

echo.
echo Ho gaya Boss. Desktop par "NOVA Start" aur "NOVA Stop" dekho.
timeout /t 3 /nobreak >nul
endlocal
