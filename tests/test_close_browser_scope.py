"""tools.close_browser closes ONLY NOVA's automation browser.

Before: `taskkill /F /IM chrome.exe` + `taskkill /F /IM chromium.exe`, i.e.
every Chrome window of the user (all tabs) was force-killed. Now a browser
process is chosen only when it is a descendant of THIS NOVA process AND was
launched with an automation flag (remote debugging / --enable-automation).

A fake psutil is injected into sys.modules: no real process is listed or
signalled, and subprocess is fenced so a regression to taskkill fails loudly.
"""
import os
import subprocess
import sys
import types

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import tools


class NoSuchProcess(Exception):
    pass


class AccessDenied(Exception):
    pass


class ZombieProcess(NoSuchProcess):
    pass


class FakeProc:
    def __init__(self, world, pid, ppid, name, cmdline=(), survive_terminate=False,
                 survive_kill=False, deny_cmdline=False):
        self.world, self.pid, self._ppid = world, pid, ppid
        self._name, self._cmdline = name, list(cmdline)
        self.survive_terminate, self.survive_kill = survive_terminate, survive_kill
        self.deny_cmdline = deny_cmdline
        self.alive = True
        world.procs[pid] = self

    def name(self):
        return self._name

    def cmdline(self):
        if self.deny_cmdline:
            raise AccessDenied(self.pid)
        return self._cmdline

    def ppid(self):
        return self._ppid

    def children(self, recursive=False):
        kids = [p for p in self.world.procs.values() if p._ppid == self.pid]
        if recursive:
            out = []
            for kid in kids:
                out.append(kid)
                out.extend(kid.children(recursive=True))
            return out
        return kids

    def terminate(self):
        self.world.signals.append(("terminate", self.pid))
        if not self.survive_terminate:
            self.alive = False

    def kill(self):
        self.world.signals.append(("kill", self.pid))
        if not self.survive_kill:
            self.alive = False


class FakeWorld:
    def __init__(self, nova_pid):
        self.procs, self.signals = {}, []
        self.nova_pid = nova_pid

    def module(self):
        world = self
        mod = types.ModuleType("psutil")
        mod.NoSuchProcess, mod.AccessDenied, mod.ZombieProcess = (
            NoSuchProcess, AccessDenied, ZombieProcess)

        def process(pid):
            assert pid == world.nova_pid, "only NOVA's own process may be the root"
            return world.procs[pid]

        def wait_procs(procs, timeout=None):
            gone = [p for p in procs if not p.alive]
            alive = [p for p in procs if p.alive]
            return gone, alive

        mod.Process = process
        mod.wait_procs = wait_procs
        return mod

    def signalled(self):
        return {pid for _sig, pid in self.signals}


AUTOMATION = ["chrome.exe", "--remote-debugging-port=9242",
              "--user-data-dir=C:\\Users\\x\\.config\\browseruse\\profiles\\default"]
PLAYWRIGHT = ["chromium.exe", "--remote-debugging-pipe", "--user-data-dir=C:\\Temp\\pw-1"]
USER_CHROME = ["C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe",
               "--profile-directory=Default"]


@pytest.fixture
def world(monkeypatch):
    nova_pid = os.getpid()
    w = FakeWorld(nova_pid)
    FakeProc(w, nova_pid, 1, "python.exe", ["python", "main.py", "--continuous"])
    monkeypatch.setitem(sys.modules, "psutil", w.module())

    def no_subprocess(*_a, **_k):
        raise AssertionError("close_browser must not shell out (taskkill)")

    monkeypatch.setattr(subprocess, "run", no_subprocess)
    monkeypatch.setattr(subprocess, "Popen", no_subprocess)
    return w


def test_closes_nova_automation_browser_tree_only(world):
    nova = world.nova_pid
    FakeProc(world, 200, nova, "chrome.exe", AUTOMATION)            # browser-use root
    FakeProc(world, 201, 200, "chrome.exe", ["chrome.exe", "--type=renderer"])
    FakeProc(world, 202, 200, "chrome.exe", ["chrome.exe", "--type=gpu-process"])
    FakeProc(world, 300, 1, "chrome.exe", USER_CHROME)              # user's own Chrome
    FakeProc(world, 301, 300, "chrome.exe", ["chrome.exe", "--type=renderer"])
    FakeProc(world, 400, 1, "chrome.exe", AUTOMATION)               # someone else's automation
    reply = tools.close_browser({})
    assert world.signalled() == {200, 201, 202}, world.signals
    assert "band kar diya" in reply and "apna browser chheda nahi" in reply
    assert world.procs[300].alive and world.procs[301].alive and world.procs[400].alive


def test_user_chrome_started_by_nova_is_untouched(world):
    """webbrowser.open() can make the user's normal Chrome a NOVA child: no automation flag."""
    FakeProc(world, 210, world.nova_pid, "chrome.exe", USER_CHROME)
    FakeProc(world, 211, 210, "chrome.exe", ["chrome.exe", "--type=renderer"])
    reply = tools.close_browser({})
    assert world.signals == []
    assert "khula nahi mila" in reply and "apna browser chheda nahi" in reply


def test_playwright_style_browser_under_driver_is_closed(world):
    FakeProc(world, 220, world.nova_pid, "node.exe", ["node.exe", "playwright", "run-driver"])
    FakeProc(world, 221, 220, "chromium.exe", PLAYWRIGHT)
    FakeProc(world, 222, 221, "chromium.exe", ["chromium.exe", "--type=renderer"])
    tools.close_browser({})
    assert world.signalled() == {221, 222}, world.signals   # driver (node) not touched


def test_nested_automation_children_are_not_double_rooted(world):
    FakeProc(world, 230, world.nova_pid, "chrome.exe", AUTOMATION)
    FakeProc(world, 231, 230, "chrome.exe", ["chrome.exe", "--type=renderer",
                                            "--remote-debugging-port=9242"])
    tools.close_browser({})
    assert [s for s in world.signals if s[0] == "terminate"].count(("terminate", 231)) == 1


def test_non_browser_child_with_debug_flag_is_untouched(world):
    FakeProc(world, 240, world.nova_pid, "python.exe", ["python", "--remote-debugging-port=1"])
    FakeProc(world, 241, world.nova_pid, "Code.exe", ["Code.exe", "--remote-debugging-port=2"])
    reply = tools.close_browser({})
    assert world.signals == [] and "khula nahi mila" in reply


def test_unreadable_cmdline_is_skipped(world):
    FakeProc(world, 250, world.nova_pid, "chrome.exe", AUTOMATION, deny_cmdline=True)
    FakeProc(world, 260, world.nova_pid, "chrome.exe", AUTOMATION)
    tools.close_browser({})
    assert world.signalled() == {260}


def test_stubborn_process_is_killed_after_terminate(world):
    FakeProc(world, 270, world.nova_pid, "chrome.exe", AUTOMATION, survive_terminate=True)
    reply = tools.close_browser({})
    assert ("terminate", 270) in world.signals and ("kill", 270) in world.signals
    assert "band kar diya" in reply


def test_unkillable_process_is_reported_honestly(world):
    FakeProc(world, 280, world.nova_pid, "chrome.exe", AUTOMATION,
             survive_terminate=True, survive_kill=True)
    reply = tools.close_browser({})
    assert "poora band nahi hua" in reply and "band kar diya" not in reply


def test_psutil_missing_closes_nothing(monkeypatch):
    monkeypatch.setitem(sys.modules, "psutil", None)          # import psutil -> ImportError
    monkeypatch.setattr(subprocess, "run",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("no taskkill")))
    reply = tools.close_browser({})
    assert "band nahi kiya" in reply and "chheda nahi" in reply


def test_process_list_error_closes_nothing(world, monkeypatch):
    mod = sys.modules["psutil"]

    def broken(_pid):
        raise AccessDenied("no")

    monkeypatch.setattr(mod, "Process", broken)
    reply = tools.close_browser({})
    assert world.signals == [] and "band nahi kiya" in reply


def test_source_has_no_global_taskkill():
    import inspect
    src = inspect.getsource(tools.close_browser) + inspect.getsource(tools._nova_browser_roots)
    assert "taskkill" not in src and "/IM" not in src


def test_registry_and_policy_unchanged():
    import policy
    assert tools.TOOLS["close_browser"] is tools.close_browser
    assert policy.classify("close_browser") == "safe"
