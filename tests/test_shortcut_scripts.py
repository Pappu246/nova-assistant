"""Start/stop shortcut scripts: static checks of the script text (no process is run).

nova_startup.bat opens NOVA in a window titled "NOVA"; nova_stop.bat must stop
exactly that window's process tree, must not call missing helpers, and must not
force-kill the user's own browsers.
"""
import os
import re
import shutil

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(name):
    with open(os.path.join(ROOT, name), encoding="utf-8") as fh:
        return fh.read()


def _code_lines(text):
    """Executable lines only (REM comments dropped)."""
    out = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped and not stripped.lower().startswith("rem ") and stripped.lower() != "rem":
            out.append(stripped)
    return out


def test_startup_window_is_titled_nova():
    lines = _code_lines(_read("nova_startup.bat"))
    assert any(re.match(r'start\s+"NOVA"\s', l, re.I) and "main.py" in l for l in lines)


def test_stop_has_no_global_title_or_image_kills():
    """Another NOVA checkout's "NOVA" window, other python programs and the user's
    browsers must never be selected by a global title/image filter."""
    lines = _code_lines(_read("nova_stop.bat"))
    joined = "\n".join(lines).lower()
    assert "windowtitle" not in joined
    assert not re.search(r"/im\s", joined)
    assert "stop-process" not in joined
    taskkills = [l for l in lines if l.lower().startswith("taskkill")]
    assert taskkills == [], taskkills
    assert "NOVA-Server" not in joined and "NOVA-Voice" not in joined


def test_stop_script_own_title_cannot_match_its_kill_filter():
    titles = [l for l in _code_lines(_read("nova_stop.bat")) if l.lower().startswith("title ")]
    assert titles, "stop script should set its own title"
    for t in titles:
        own = t[len("title "):].strip()
        assert own != "NOVA" and not own.startswith("NOVA - "), own


def test_stop_does_not_call_missing_helpers():
    lines = _code_lines(_read("nova_stop.bat"))
    for line in lines:
        for script in re.findall(r"\b([\w.-]+\.py)\b", line):
            if line.lower().startswith("python") or line.lower().startswith("py "):
                assert os.path.exists(os.path.join(ROOT, script)), script
    assert not any("shutdown.py" in l for l in lines)


def test_stop_never_kills_browsers_by_name():
    lines = _code_lines(_read("nova_stop.bat"))
    for line in lines:
        low = line.lower()
        for exe in ("chromium.exe", "chrome.exe", "msedge.exe", "firefox.exe"):
            assert exe not in low, line


def test_startup_launches_main_by_absolute_install_path():
    lines = _code_lines(_read("nova_startup.bat"))
    start = [l for l in lines if l.lower().startswith("start ")]
    assert start and all('"%~dp0main.py"' in l for l in start), start


def test_stop_kills_only_this_installation_process_trees():
    text = _read("nova_stop.bat")
    lines = [l for l in _code_lines(text) if l.lower().startswith("powershell")]
    assert len(lines) == 1, lines
    line = lines[0]
    assert 'set "NOVA_DIR=%~dp0"' in text
    # The install path comes from the environment, never pasted into the PS string.
    assert "$env:NOVA_DIR" in line and "%~dp0" not in line
    assert "($d + 'main.py')" in line and "($d + 'rt_main.py')" in line
    assert "& taskkill.exe /PID $_.ProcessId /T /F" in line
    # No global command-line fragment match (another folder's main.py must survive).
    assert "-match" not in line and "--continuous" not in line


def test_main_and_rt_main_paths_do_not_overlap():
    # "<dir>main.py" must not be a substring of "<dir>rt_main.py" (and vice versa).
    d = "c:\\nova\\"
    assert (d + "main.py") not in (d + "rt_main.py")
    assert (d + "rt_main.py") not in (d + "main.py")


def test_startup_scripts_reference_existing_files():
    assert "main.py" in _read("nova_startup.bat") and os.path.exists(os.path.join(ROOT, "main.py"))
    vbs = _read("nova_silent.vbs")
    for bat in re.findall(r"([\w.-]+\.bat)", vbs):
        assert os.path.exists(os.path.join(ROOT, bat)), bat


def _powershell_commands():
    cmds = []
    for line in _code_lines(_read("nova_stop.bat")):
        m = re.match(r'powershell\s+.*?-Command\s+"(.*)"\s*>nul\s+2>&1$', line, re.I)
        if m:
            cmds.append(m.group(1))
    return cmds


def test_powershell_commands_are_extractable():
    cmds = _powershell_commands()
    assert len(cmds) == 1 and "taskkill.exe" in cmds[0], cmds


_LIVE_ENUM = "Get-CimInstance Win32_Process"
_KILL = "& taskkill.exe /PID $_.ProcessId /T /F | Out-Null"
# Synthetic process list for the dry run: NO live process enumeration, so the test
# never reads real command lines. Single quotes only (survives argv quoting).
_SYNTHETIC_PROCS = (
    "@("
    "[pscustomobject]@{Name='python.exe'; ProcessId=101; "
    "CommandLine=('python ' + $env:NOVA_DIR + 'main.py --continuous')}, "
    "[pscustomobject]@{Name='pythonw.exe'; ProcessId=102; "
    "CommandLine=('pythonw ' + $env:NOVA_DIR.ToUpperInvariant() + 'RT_MAIN.PY')}, "
    "[pscustomobject]@{Name='python.exe'; ProcessId=103; "
    "CommandLine=('python ' + $env:NOVA_OTHER_DIR + 'main.py')}, "
    "[pscustomobject]@{Name='chrome.exe'; ProcessId=104; "
    "CommandLine=('chrome ' + $env:NOVA_DIR + 'main.py')}, "
    "[pscustomobject]@{Name='python.exe'; ProcessId=105; CommandLine=$null}, "
    "[pscustomobject]@{Name='python.exe'; ProcessId=106; "
    "CommandLine=('python ' + $env:NOVA_DIR + 'tools.py')}"
    ")"
)
_EXPECTED_SELECTED = {101, 102}


def _dry_run_command(cmd):
    """Kill -> Write-Output, live CIM -> synthetic objects. Both replacements asserted."""
    assert cmd.count(_LIVE_ENUM) == 1, "live process enumeration point not found exactly once"
    assert cmd.count(_KILL) == 1, "kill point not found exactly once"
    dry = cmd.replace(_LIVE_ENUM, _SYNTHETIC_PROCS).replace(_KILL, "Write-Output $_.ProcessId")
    low = dry.lower()
    assert "taskkill" not in low and "stop-process" not in low, "dry run must not be able to kill"
    assert "get-ciminstance" not in low and "get-process" not in low and "get-wmiobject" not in low, \
        "dry run must not enumerate real processes"
    return dry


def test_dry_run_rewrite_removes_kill_and_live_process_enumeration():
    """Runs everywhere: the Windows dry run below can never fall back to live data."""
    for cmd in _powershell_commands():
        dry = _dry_run_command(cmd)
        assert "[pscustomobject]" in dry and "Write-Output $_.ProcessId" in dry


@pytest.mark.skipif(os.name != "nt" or not shutil.which("powershell"),
                    reason="needs Windows PowerShell (runs on the Windows CI matrix)")
def test_powershell_commands_parse_and_dry_run_without_killing(tmp_path):
    """PowerShell parser accepts the command; a dry run on SYNTHETIC process objects
    (no Get-CimInstance, taskkill replaced by Write-Output, both asserted) selects
    exactly this install's main.py / rt_main.py python processes. Nothing is killed
    and no real process command line is read."""
    import subprocess
    other = tmp_path / "other"
    env = dict(os.environ, NOVA_DIR=str(tmp_path / "nova") + os.sep,
               NOVA_OTHER_DIR=str(other) + os.sep)
    for cmd in _powershell_commands():
        parse = ("$e = $null; [void][System.Management.Automation.Language.Parser]::ParseInput("
                 "$env:NOVA_PS_CMD, [ref]$null, [ref]$e); if ($e.Count) { $e | % { $_.Message }; exit 3 }")
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", parse],
                           env=dict(env, NOVA_PS_CMD=cmd), capture_output=True, text=True, timeout=120)
        assert r.returncode == 0, r.stdout + r.stderr
        dry = _dry_run_command(cmd)
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", dry],
                           env=env, capture_output=True, text=True, timeout=120)
        assert r.returncode == 0, r.stdout + r.stderr
        selected = {int(x) for x in r.stdout.split() if x.strip().isdigit()}
        assert os.getpid() not in selected
        assert selected == _EXPECTED_SELECTED, (selected, r.stdout, r.stderr)
