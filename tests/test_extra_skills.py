"""extra_skills.py - all hardware / network faked."""
import datetime
import os
import string
import time

import pytest

import extra_skills as ex
import policy
import think
import tools

UTC_18 = datetime.datetime(2026, 12, 1, 18, 0, tzinfo=datetime.timezone.utc)


@pytest.mark.parametrize("city, expected", [
    ("new york", "New York me abhi 01:00 PM, Tuesday hai - India se 10 ghante 30 minute peeche."),
    ("Tokyo", "Tokyo me abhi 03:00 AM, Wednesday hai (wahan kal hai) - India se 3 ghante 30 minute aage."),
    ("kathmandu", "Kathmandu me abhi 11:45 PM, Tuesday hai - India se 15 minute aage."),
    ("dubai me", "Dubai me abhi 10:00 PM, Tuesday hai - India se 1 ghante 30 minute peeche."),
])
def test_world_time(city, expected):
    assert ex.world_time({"city": city}, utc_now=UTC_18) == expected


def test_world_time_fallback_without_tz_database(monkeypatch):
    import builtins
    real = builtins.__import__

    def no_zoneinfo(name, *a, **k):
        if name == "zoneinfo":
            raise ImportError
        return real(name, *a, **k)
    monkeypatch.setattr(builtins, "__import__", no_zoneinfo)
    assert ex.world_time({"city": "tokyo"}, utc_now=UTC_18).startswith("Tokyo me abhi 03:00 AM")


def test_world_time_unknown():
    assert "nahi pata" in ex.world_time({"city": "atlantis"})


# ---------------- currency ----------------

RATES = {"USD": {"INR": 84.5, "EUR": 0.92}, "EUR": {"INR": 91.0}, "INR": {"USD": 0.0118}}


@pytest.mark.parametrize("query, parsed", [
    ("100 dollar kitne rupaye", (100.0, "USD", "INR")),
    ("50 euro to inr", (50.0, "EUR", "INR")),
    ("$20 in rupees", (20.0, "USD", "INR")),
    ("1,000 rupees to dollar", (1000.0, "INR", "USD")),
    ("dollar ka rate", (1.0, "USD", "INR")),
    ("aaj euro ka rate kya hai", (1.0, "EUR", "INR")),
])
def test_parse_currency(query, parsed):
    assert ex.parse_currency(query) == parsed


@pytest.mark.parametrize("query", ["100 pound to kg", "5 km to mile", "rupee ka rate",
                                   "100 dollar to dollar", "kal 5 baje"])
def test_not_currency(query):
    assert ex.parse_currency(query) is None


def test_convert_currency(monkeypatch):
    calls = []
    monkeypatch.setattr(ex, "_rate_cache", {})

    def fetch(base):
        calls.append(base)
        return RATES[base]
    assert ex.convert_currency({"query": "100 dollar kitne rupaye"}, fetch=fetch) == \
        "100 USD = 8,450 INR (aaj ka rate)."
    assert ex.convert_currency({"amount": 2.5, "from": "usd", "to": "euro"}, fetch=fetch) == \
        "2.5 USD = 2.3 EUR (aaj ka rate)."
    assert calls == ["USD"]                       # cached


def test_currency_offline(monkeypatch):
    monkeypatch.setattr(ex, "_rate_cache", {})

    def fail(base):
        raise OSError("offline")
    assert "internet" in ex.convert_currency({"query": "1 dollar to inr"}, fetch=fail)


# ---------------- random / password ----------------

def test_coin_and_dice():
    assert ex.coin_toss().split("... ")[1] in ("Heads (chit)!", "Tails (pat)!")
    for _ in range(50):
        n = int(ex.roll_dice().split()[2])
        assert 1 <= n <= 6
    assert "total" in ex.roll_dice({"count": 3})
    for _ in range(50):
        n = int(ex.random_number({"min": 5, "max": 7}).split(": ")[1])
        assert 5 <= n <= 7
    assert int(ex.random_number({"min": 9, "max": 9}).split(": ")[1]) == 9


def test_password_is_strong_and_not_spoken():
    seen = []
    reply = ex.generate_password({"length": 20}, copy=lambda p: seen.append(p) or True)
    pw = seen[0]
    assert len(pw) == 20 and pw not in reply
    assert any(c in string.ascii_lowercase for c in pw)
    assert any(c in string.ascii_uppercase for c in pw)
    assert any(c in string.digits for c in pw)
    assert len({ex.make_password() for _ in range(20)}) == 20
    assert len(ex.make_password(3)) == 8 and len(ex.make_password(500)) == 64


def test_password_clipboard_failure():
    assert "copy nahi" in ex.generate_password({}, copy=lambda p: False)


# ---------------- stopwatch ----------------

def test_stopwatch(monkeypatch):
    monkeypatch.setattr(ex, "_sw", {"start": None, "elapsed": 0.0})
    t = [100.0]
    clk = lambda: t[0]
    assert "chal nahi" in ex.stopwatch({}, clock=clk)
    assert ex.stopwatch({"action": "start"}, clock=clk) == "Stopwatch shuru."
    t[0] = 175
    assert ex.stopwatch({"action": "status"}, clock=clk) == "Stopwatch: 1 minute 15 second."
    assert ex.stopwatch({"action": "stop"}, clock=clk) == "Stopwatch roki: 1 minute 15 second."
    t[0] = 500
    assert ex.stopwatch({}, clock=clk) == "Stopwatch: 1 minute 15 second (ruki hui)."
    assert "phir se" in ex.stopwatch({"action": "start"}, clock=clk)
    assert ex.stopwatch({"action": "reset"}, clock=clk) == "Stopwatch reset kar di."


# ---------------- network / window / theme ----------------

def test_network_status():
    assert ex.network_status({}, online=lambda: (True, 40)) == "Internet chal raha hai (40 ms, tez)."
    assert "nahi chal raha" in ex.network_status({}, online=lambda: (False, None))


@pytest.mark.parametrize("action, keys", [
    ("show desktop", ("win", "d")), ("maximize", ("win", "up")),
    ("snap-left", ("win", "left")), ("switch", ("alt", "tab")),
])
def test_window_action(action, keys):
    seen = []
    ex.window_action({"action": action}, hotkey=lambda *k: seen.append(k))
    assert seen == [keys]


def test_window_action_unknown_or_dangerous():
    seen = []
    assert "nahi pata" in ex.window_action({"action": "close"}, hotkey=lambda *k: seen.append(k))
    assert "nahi pata" in ex.window_action({"action": "alt+f4"}, hotkey=lambda *k: seen.append(k))
    assert seen == []


class FakeReg:
    HKEY_CURRENT_USER, KEY_SET_VALUE, REG_DWORD = "HKCU", 2, 4

    def __init__(self):
        self.values = {}

    def OpenKey(self, root, path, res, access):
        outer = self

        class K:
            def __enter__(self):
                return path

            def __exit__(self, *a):
                return False
        return K()

    def SetValueEx(self, key, name, res, kind, value):
        self.values[name] = value


def test_set_theme():
    reg = FakeReg()
    assert ex.set_theme({"mode": "dark"}, reg=reg) == "Dark mode on kar diya Boss."
    assert reg.values == {"AppsUseLightTheme": 0, "SystemUsesLightTheme": 0}
    ex.set_theme({"mode": "light"}, reg=reg)
    assert reg.values == {"AppsUseLightTheme": 1, "SystemUsesLightTheme": 1}
    assert "dark mode chahiye" in ex.set_theme({"mode": "blue"}, reg=reg)


# ---------------- briefing ----------------

def test_daily_briefing_parts(monkeypatch):
    import reminders
    now = datetime.datetime.now()
    later = now + datetime.timedelta(minutes=30)
    if later.date() == now.date():
        reminders._reminders[:] = [{"text": "dawai", "when": later.isoformat(), "done": False}]
    reply = ex.daily_briefing({}, parts={"weather": lambda: "Jaipur 22 degree, saaf mausam.",
                                         "calendar": lambda: None, "todo": lambda: None,
                                         "news": lambda: "Top news: synthetic."})
    assert reply.split(" ")[0] in ("Good", "Boss,")
    assert "Aaj " in reply and "Jaipur 22 degree" in reply and "Top news: synthetic." in reply
    if later.date() == now.date():
        assert "dawai" in reply


def test_daily_briefing_survives_failures():
    def boom():
        raise OSError("offline")
    reply = ex.daily_briefing({"news": "no"}, parts={"weather": boom, "calendar": boom, "todo": boom})
    assert "Aaj " in reply and "news" not in reply.lower()


# ---------------- latest download ----------------

def _mk(folder, name, age):
    p = folder / name
    p.write_text("x")
    t = time.time() - age
    os.utime(p, (t, t))
    return str(p)


def test_latest_download_opens_documents(tmp_path):
    folder = tmp_path / "dl"
    folder.mkdir()
    _mk(folder, "old.pdf", 100)
    newest = _mk(folder, "report.pdf", 10)
    _mk(folder, "partial.crdownload", 1)
    seen = []
    reply = ex.open_latest_download({}, opener=lambda p, select=False: seen.append((p, select)),
                                    folder=str(folder))
    assert seen == [(newest, False)] and "report.pdf" in reply


def test_latest_download_never_runs_programs(tmp_path):
    folder = tmp_path / "dl2"
    folder.mkdir()
    exe = _mk(folder, "setup.exe", 1)
    seen = []
    reply = ex.open_latest_download({}, opener=lambda p, select=False: seen.append((p, select)),
                                    folder=str(folder))
    assert seen == [(exe, True)] and "chalaya nahi" in reply


def test_latest_download_empty(tmp_path):
    folder = tmp_path / "dl3"
    folder.mkdir()
    assert "koi file nahi" in ex.open_latest_download({}, opener=lambda *a, **k: None, folder=str(folder))


# ---------------- sleep / recycle bin ----------------

def test_sleep_and_recycle_bin_need_confirmation():
    assert policy.classify("sleep_pc", {}) == policy.ASK
    assert policy.classify("empty_recycle_bin", {}) == policy.ASK
    calls = []
    assert "sleep" in ex.sleep_pc({}, runner=lambda: calls.append(1))
    assert calls == [1]


class FakeShell:
    def __init__(self, rc):
        self.rc, self.calls = rc, []

    def SHEmptyRecycleBinW(self, hwnd, root, flags):
        self.calls.append(flags)
        return self.rc


def test_recycle_bin():
    sh = FakeShell(0)
    assert ex.empty_recycle_bin({}, shell=sh) == "Recycle Bin khali kar diya Boss."
    assert sh.calls == [7]
    assert "code" in ex.empty_recycle_bin({}, shell=FakeShell(5))


# ---------------- registration ----------------

def test_registered_specs_and_policy():
    for name in ex.EXTRA_TOOLS:
        assert name in tools.TOOLS and name in think.TOOL_SPECS
        expected = policy.ASK if name in ("sleep_pc", "empty_recycle_bin") else policy.SAFE
        assert policy.classify(name, {}) == expected
    for name in ("list_add", "list_show", "list_remove", "list_clear", "delete_reminder"):
        assert name in tools.TOOLS and name in think.TOOL_SPECS


def test_tool_retrieval_keeps_prompt_small_but_names_every_tool():
    names = [n for n in think.TOOL_SPECS if n in think.TOOLS
             and n not in think._PROMPT_HIDDEN_ALIASES]
    small = think._build_tool_list("java kya hai")
    for n in names:
        assert n in small                              # every tool at least by name
    assert "- world_time:" not in small and "- get_time:" in small
    assert "- world_time:" in think._build_tool_list("new york me kitne baje")
    assert "- convert_currency:" in think._build_tool_list("100 dollar kitne rupaye")
    assert len(small) < len(think._build_tool_list())


# ---------------- clipboard / help ----------------

def test_read_clipboard():
    assert ex.read_clipboard({}, paste=lambda: "  hello\n world ") == "Clipboard me likha hai: hello world"
    assert ex.read_clipboard({}, paste=lambda: "") == "Clipboard khali hai."
    assert "aage aur bhi" in ex.read_clipboard({}, paste=lambda: "x" * 700)
    assert "padh nahi" in ex.read_clipboard({}, paste=lambda: None)


def test_help_mentions_new_features():
    text = ex.help_features()
    for word in ("roz", "timer", "shopping", "currency", "dark mode", "briefing"):
        assert word in text


# ---------------- proactive battery alerts ----------------

import types as _types

import system_watch


def bat(p, plugged):
    return _types.SimpleNamespace(percent=p, power_plugged=plugged)


def test_battery_watch_sequence():
    w = system_watch.BatteryWatch()
    assert w.check(bat(50, False)) is None
    assert w.check(bat(20, False)) == "Boss, battery sirf 20% bachi hai. Charger laga lo."
    assert w.check(bat(18, False)) is None                      # said once
    assert w.check(bat(9, False)) == "Boss, battery sirf 9% bachi hai. Jaldi charger lagao!"
    assert w.check(bat(8, False)) is None
    assert w.check(bat(30, True)) is None                       # charger in -> reset
    assert w.check(bat(100, True)) == "Boss, battery full ho gayi hai, charger nikal sakte ho."
    assert w.check(bat(100, True)) is None
    assert w.check(bat(19, False)) == "Boss, battery sirf 19% bachi hai. Charger laga lo."
    assert w.check(None) is None


def test_battery_watch_jump_straight_to_critical():
    w = system_watch.BatteryWatch()
    assert "Jaldi" in w.check(bat(5, False))
    assert w.check(bat(15, False)) is None                      # 20% warning not repeated after


def test_system_watch_can_be_disabled(monkeypatch):
    monkeypatch.setenv("NOVA_SYSTEM_WATCH", "0")
    monkeypatch.setattr(system_watch, "_started", False)
    assert system_watch.start(lambda m: None) is False


def test_main_and_rt_main_start_system_watch():
    import pathlib
    root = pathlib.Path(system_watch.__file__).parent
    for name in ("main.py", "rt_main.py"):
        assert "system_watch.start(" in (root / name).read_text(encoding="utf-8")
