"""Start/stop shortcut scripts: static checks of the script text (no process is run).

nova_startup.bat opens NOVA in a window titled "NOVA"; nova_stop.bat must stop
exactly that window's process tree, must not call missing helpers, and must not
force-kill the user's own browsers.
"""
import os
import re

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


def test_stop_targets_the_startup_window_title_with_process_tree():
    lines = _code_lines(_read("nova_stop.bat"))
    kills = [l for l in lines if l.lower().startswith("taskkill")]
    assert any('"WINDOWTITLE eq NOVA"' in l and "/T" in l for l in kills), kills
    assert any('"WINDOWTITLE eq NOVA - *"' in l and "/T" in l for l in kills), kills
    joined = "\n".join(lines)
    # Old titles were never set by any start script.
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


def test_stop_never_force_kills_all_browsers():
    lines = _code_lines(_read("nova_stop.bat"))
    for line in lines:
        low = line.lower()
        assert not re.search(r"/im\s+(chromium|chrome|msedge|firefox)\.exe", low), line
    chromium = [l for l in lines if "chromium.exe" in l.lower()]
    assert chromium and all("ms-playwright" in l for l in chromium), chromium


def test_stop_python_fallback_is_limited_to_nova_entry_points():
    lines = [l for l in _code_lines(_read("nova_stop.bat")) if "Stop-Process" in l and "python" in l]
    assert len(lines) == 1, lines
    assert r"main\.py\s+--continuous" in lines[0] and r"rt_main\.py" in lines[0]


def test_startup_scripts_reference_existing_files():
    assert "main.py" in _read("nova_startup.bat") and os.path.exists(os.path.join(ROOT, "main.py"))
    vbs = _read("nova_silent.vbs")
    for bat in re.findall(r"([\w.-]+\.bat)", vbs):
        assert os.path.exists(os.path.join(ROOT, bat)), bat
