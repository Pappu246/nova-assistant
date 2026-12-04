"""App names must never reach cmd.exe with shell metacharacters.

The app name comes from speech or the LLM. app_control.open_app used to fall
back to `subprocess.Popen("start " + name, shell=True)`, and tools._launch_windows
still has `start` fallbacks through the shell, so "notepad & del x" could run a
second command. The app_control fix is the owner's local change from his PC,
ported unchanged; tools gets the same guard (plus ^ % " for cmd).

All OS calls are replaced: nothing is launched.
"""
import os
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import app_control
import tools

EVIL = ["notepad & calc", "notepad | calc", "notepad; calc", "calc > x.txt", "calc < x",
        "calc `x`", "calc $x", "calc\r\nwhoami", "calc\nwhoami"]
TOOLS_ONLY_EVIL = ["calc ^& whoami", "%COMSPEC%", 'calc" & "whoami']


@pytest.fixture
def no_launch(monkeypatch):
    calls = []

    def rec(kind):
        def fn(*a, **k):
            calls.append((kind, a, k))
            return None
        return fn

    monkeypatch.setattr(subprocess, "Popen", rec("popen"))
    monkeypatch.setattr(subprocess, "run", rec("run"))
    monkeypatch.setattr(os, "startfile", rec("startfile"), raising=False)
    monkeypatch.setattr(app_control.time, "sleep", lambda *_a: None)
    return calls


@pytest.mark.parametrize("name", EVIL)
def test_app_control_rejects_metacharacters(no_launch, monkeypatch, name):
    monkeypatch.setattr(app_control, "IS_WIN", True)
    reply = app_control.open_app(name)
    assert reply.startswith("App nahi mila"), reply
    assert no_launch == []


def test_app_control_never_uses_shell(no_launch, monkeypatch):
    """Unknown app whose startfile fails: no `start` through cmd.exe any more."""
    monkeypatch.setattr(app_control, "IS_WIN", True)

    def failing_startfile(*_a, **_k):
        no_launch.append(("startfile", _a, _k))
        raise OSError("not found")

    monkeypatch.setattr(os, "startfile", failing_startfile, raising=False)
    import shutil
    monkeypatch.setattr(shutil, "which", lambda _n: None)
    reply = app_control.open_app("someapp")
    assert reply == "App nahi mila: someapp"
    assert not any(kind == "popen" for kind, _a, _k in no_launch), no_launch
    assert not any(k.get("shell") for _kind, _a, k in no_launch)


def test_app_control_known_app_still_opens(no_launch, monkeypatch):
    monkeypatch.setattr(app_control, "IS_WIN", True)
    import shutil
    monkeypatch.setattr(shutil, "which", lambda n: "C:\\Windows\\System32\\notepad.exe")
    monkeypatch.setattr(app_control, "APP_MAP", {"notepad": ["notepad"]})
    reply = app_control.open_app("Notepad")
    assert "khol diya" in reply
    assert no_launch and no_launch[0][0] == "popen"
    assert no_launch[0][1][0] == ["C:\\Windows\\System32\\notepad.exe"]
    assert not no_launch[0][2].get("shell")


def test_app_control_protocol_still_opens(no_launch, monkeypatch):
    monkeypatch.setattr(app_control, "IS_WIN", True)
    reply = app_control.open_app("ms-settings:")
    assert "khol diya" in reply and no_launch[0][0] == "startfile"


@pytest.mark.parametrize("name", EVIL + TOOLS_ONLY_EVIL)
def test_tools_launch_rejects_metacharacters(no_launch, name):
    assert tools._launch_windows(name) is False
    assert no_launch == []


@pytest.mark.parametrize("raw", ["notepad & calc kholo", "spotify | whoami", "chrome; calc"])
def test_tools_open_app_does_not_launch_injected_names(no_launch, monkeypatch, raw):
    monkeypatch.setattr(tools.platform, "system", lambda: "Windows")
    opened = []
    monkeypatch.setattr(tools.webbrowser, "open", lambda url: opened.append(url))
    tools.open_app({"app_name": raw})
    assert not any(kind in ("popen", "run") for kind, _a, _k in no_launch), no_launch
    assert not any(k.get("shell") for _kind, _a, k in no_launch)


@pytest.mark.parametrize("name", ["notepad", "visual studio code", "ms-settings:", "whatsapp",
                                  "C:\\Program Files\\App\\app.exe", "calc.exe"])
def test_safe_names_are_allowed(name):
    assert tools._is_safe_launch_name(name) is True
    assert app_control._is_safe_app_name(name) is True


@pytest.mark.parametrize("name", ["", "   ", None, 5])
def test_empty_or_non_string_is_not_safe(name):
    assert tools._is_safe_launch_name(name) is False


def test_tools_safe_name_still_launches(no_launch):
    assert tools._launch_windows("ms-settings:") is True
    assert no_launch[0][0] == "startfile"
