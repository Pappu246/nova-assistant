"""nova_make_shortcuts.bat: creates ONLY "NOVA Start.lnk" / "NOVA Stop.lnk".

Static checks run everywhere. On Windows (CI matrix) the script really runs,
but with NOVA_SHORTCUT_DIR pointing at a tmp folder: the real Desktop is never
written, nothing is started (a .lnk is only created, not opened), and the
created shortcuts are read back to prove where they point.
"""
import os
import re
import shutil
import subprocess

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "nova_make_shortcuts.bat")


def _read():
    with open(SCRIPT, encoding="utf-8") as fh:
        return fh.read()


def _code_lines():
    out = []
    for line in _read().splitlines():
        s = line.strip()
        if s and not s.lower().startswith("rem ") and s.lower() != "rem":
            out.append(s)
    return out


def _ps_command():
    for line in _code_lines():
        m = re.match(r'powershell\s+.*?-Command\s+"(.*)"$', line, re.I)
        if m:
            return m.group(1)
    raise AssertionError("powershell line not found")


def test_targets_are_this_folders_scripts():
    cmd = _ps_command()
    assert 'set "NOVA_DIR=%~dp0"' in _read()
    assert "$env:NOVA_DIR" in cmd and "%~dp0" not in cmd
    assert "'nova_startup.bat'" in cmd and "'nova_stop.bat'" in cmd
    for name in ("nova_startup.bat", "nova_stop.bat"):
        assert os.path.exists(os.path.join(ROOT, name)), name


def test_only_two_named_shortcuts_are_written():
    cmd = _ps_command()
    assert "'NOVA Start'" in cmd and "'NOVA Stop'" in cmd
    assert cmd.count(".Save()") == 1 and cmd.count("CreateShortcut(") == 1
    low = cmd.lower()
    for bad in ("remove-item", "del ", "erase ", "move-item", "rename-item", "set-content",
                "out-file", "taskkill", "stop-process", "start-process", "invoke-item"):
        assert bad not in low, bad


def test_script_never_starts_or_stops_nova():
    lines = [l.lower() for l in _code_lines()]
    for line in lines:
        assert not line.startswith("start "), line
        assert not line.startswith("call "), line
        assert "python" not in line, line
        assert not re.match(r'"?nova_(startup|stop)\.bat', line), line


def test_missing_target_or_folder_fails_closed_in_text():
    cmd = _ps_command()
    assert "Test-Path -LiteralPath $out -PathType Container" in cmd and "exit 2" in cmd
    assert "Test-Path -LiteralPath $target -PathType Leaf" in cmd and "exit 3" in cmd
    assert "if errorlevel 1 (" in _read()


def test_all_targets_checked_before_any_shortcut_is_created():
    cmd = _ps_command()
    last_check = cmd.rfind("-PathType Leaf")
    assert last_check != -1 and last_check < cmd.find("CreateShortcut(")
    assert last_check < cmd.find("New-Object -ComObject WScript.Shell")


def _read_lnk(path):
    ps = ("$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:LNK); "
          "Write-Output $s.TargetPath; Write-Output $s.WorkingDirectory; Write-Output $s.WindowStyle")
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                       env=dict(os.environ, LNK=str(path)), capture_output=True, text=True,
                       timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr
    return [x.strip() for x in r.stdout.strip().splitlines()]


def _run(env_dir, script=SCRIPT):
    env = dict(os.environ, NOVA_SHORTCUT_DIR=str(env_dir))
    return subprocess.run(["cmd", "/c", str(script)], env=env, stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=180)


windows_only = pytest.mark.skipif(os.name != "nt" or not shutil.which("powershell"),
                                  reason="needs Windows cmd + PowerShell (Windows CI matrix)")


@windows_only
def test_creates_both_shortcuts_in_given_folder_only(tmp_path):
    out = tmp_path / "desk"
    out.mkdir()
    (out / "keep.txt").write_text("user file", encoding="utf-8")
    r = _run(out)
    assert r.returncode == 0, r.stdout + r.stderr
    assert sorted(p.name for p in out.iterdir()) == ["NOVA Start.lnk", "NOVA Stop.lnk", "keep.txt"]
    assert (out / "keep.txt").read_text(encoding="utf-8") == "user file"
    start = _read_lnk(out / "NOVA Start.lnk")
    stop = _read_lnk(out / "NOVA Stop.lnk")
    root = os.path.normcase(os.path.abspath(ROOT))
    assert os.path.normcase(start[0]) == os.path.join(root, "nova_startup.bat"), start
    assert os.path.normcase(stop[0]) == os.path.join(root, "nova_stop.bat"), stop
    assert os.path.normcase(start[1]) == root and os.path.normcase(stop[1]) == root
    assert start[2] == "7" and stop[2] == "1"


@windows_only
def test_rerun_overwrites_same_two_shortcuts(tmp_path):
    out = tmp_path / "desk"
    out.mkdir()
    assert _run(out).returncode == 0
    assert _run(out).returncode == 0
    assert sorted(p.name for p in out.iterdir()) == ["NOVA Start.lnk", "NOVA Stop.lnk"]


@windows_only
def test_missing_folder_creates_nothing(tmp_path):
    missing = tmp_path / "nope"
    r = _run(missing)
    assert r.returncode != 0, r.stdout
    assert "FAIL" in r.stdout
    assert not missing.exists()


@windows_only
def test_missing_stop_script_creates_no_shortcut_at_all(tmp_path):
    """Startup present, stop missing: neither shortcut may be left behind."""
    install = tmp_path / "nova copy"
    install.mkdir()
    shutil.copy(SCRIPT, install / "nova_make_shortcuts.bat")
    shutil.copy(os.path.join(ROOT, "nova_startup.bat"), install / "nova_startup.bat")
    out = tmp_path / "desk"
    out.mkdir()
    r = _run(out, install / "nova_make_shortcuts.bat")
    assert r.returncode != 0, r.stdout
    assert "FAIL" in r.stdout and "nova_stop.bat" in r.stdout
    assert list(out.iterdir()) == []
