"""skills.py - offline calculator, units, volume, battery, brightness, date,
timer and Windows settings. All hardware is faked; nothing touches the PC."""
import datetime
import sys
import types

import pytest

import policy
import skills
import think
import tools


# ------------------------------------------------------------ calculate ----

@pytest.mark.parametrize("text, answer", [
    ("25 into 4", "100"),
    ("2000 ka 15 percent", "300"),
    ("15% of 2000", "300"),
    ("15 percent of 2000", "300"),
    ("144 ka square root", "12"),
    ("square root of 81", "9"),
    ("5 ka square", "25"),
    ("3 ka cube", "27"),
    ("2 plus 2 kitna hota hai", "4"),
    ("what is 12 times 12", "144"),
    ("5 aur 3 ka jod", "8"),
    ("100 minus 45", "55"),
    ("45 minus 50", "-5"),
    ("2^10", "1,024"),
    ("2 ki power 10", "1,024"),
    ("5!", "120"),
    ("1,00,000 into 12", "12,00,000"),
    ("10 lakh into 12", "1,20,00,000"),
    ("2.5 crore ka 10 percent", "25,00,000"),
    ("5 hazaar plus 300", "5,300"),
    ("0.1 plus 0.2", "0.3"),
    ("100 divided by 8", "12.5"),
    ("calculate (12+8)*3", "60"),
    ("(12+8)*3", "60"),
])
def test_calculate(text, answer):
    assert skills.calculate({"expression": text}) == "Jawab hai " + answer + "."


def test_zero_division_is_explained():
    assert "zero" in skills.calculate({"expression": "10 / 0"})


@pytest.mark.parametrize("text", [
    "2 tablet lena", "kal 5 baje", "5 baje", "2 log aayenge", "25", "15 percent",
    "import os", "__import__('os').system('x')", "open('x')", "9876543210",
    "5 minute baad", "", "pinkesh ko call karo",
])
def test_non_maths_is_not_an_expression(text):
    assert skills.math_expression(text) is None


@pytest.mark.parametrize("text", [
    "__import__('os')", "open('x').read()", "(1).__class__", "x = 5", "lambda: 1",
    "2 ** 99999", "factorial(100000)",
])
def test_calculate_never_runs_code(text):
    reply = skills.calculate({"expression": text})
    assert not reply.startswith("Jawab")


def test_calculate_accepts_plain_string():
    assert skills.calculate("6 into 7") == "Jawab hai 42."


# -------------------------------------------------------- convert_units ----

@pytest.mark.parametrize("query, expected", [
    ("5 km to mile", "5 km = 3.1069 mile"),
    ("100 fahrenheit ko celsius", "100 °F = 37.7778 °C"),
    ("37 c to f", "37 °C = 98.6 °F"),
    ("300 kelvin to celsius", "300 K = 26.85 °C"),
    ("2 kilo kitne pound", "2 kilo = 4.4092 pound"),
    ("6 feet to cm", "6 feet = 182.88 cm"),
    ("1 gb to mb", "1 gb = 1,024 mb"),
    ("2 ghante me kitne minute", "2 ghante = 120 minute"),
    ("1 gallon to litre", "1 gallon = 3.7854 litre"),
    ("5,000 km to m", "5,000 km = 50,00,000 m"),
])
def test_convert(query, expected):
    assert skills.convert_units({"query": query}) == expected


def test_convert_structured_args():
    assert skills.convert_units({"value": 5, "from": "km", "to": "mile"}) == "5 km = 3.1069 mile"


@pytest.mark.parametrize("query", ["5 km to kg", "10 c to km"])
def test_incompatible_units(query):
    assert "convert nahi" in skills.convert_units({"query": query})


@pytest.mark.parametrize("query", ["kal 5 baje", "5 km", "2 tablet to 3 tablet", ""])
def test_not_a_conversion(query):
    assert skills.parse_conversion(query) is None


# ----------------------------------------------------------- set_volume ----

class FakeVolume:
    def __init__(self):
        self.level = None
        self.muted = True

    def SetMasterVolumeLevelScalar(self, value, ctx):
        self.level = value

    def SetMute(self, muted, ctx):
        self.muted = muted


@pytest.fixture
def fake_volume(monkeypatch):
    import app_control
    vol = FakeVolume()
    monkeypatch.setattr(app_control, "_get_endpoint_volume", lambda: vol)
    return vol


@pytest.mark.parametrize("level, expected", [(40, 0.40), ("70%", 0.70), (150, 1.0), (-5, 0.0)])
def test_set_volume_exact(fake_volume, level, expected):
    reply = skills.set_volume({"level": level})
    assert fake_volume.level == pytest.approx(expected)
    assert str(int(expected * 100)) + "%" in reply


def test_set_volume_unmutes_when_level_above_zero(fake_volume):
    skills.set_volume({"level": 30})
    assert fake_volume.muted is False


def test_set_volume_needs_a_number(fake_volume):
    assert "kitna" in skills.set_volume({"level": "loud"})
    assert fake_volume.level is None


# ---------------------------------------------------------- system_info ----

def _fake_psutil(battery):
    m = types.ModuleType("psutil")
    m.sensors_battery = lambda: battery
    m.cpu_percent = lambda interval=None: 23.0
    m.virtual_memory = lambda: types.SimpleNamespace(percent=61.0, available=6 * 1024 ** 3)
    m.disk_usage = lambda p: types.SimpleNamespace(free=120 * 1024 ** 3, percent=52.0)
    m.boot_time = lambda: datetime.datetime.now().timestamp() - 2 * 3600 - 330
    return m


def test_battery_discharging(monkeypatch):
    bat = types.SimpleNamespace(percent=15.4, power_plugged=False, secsleft=3 * 3600)
    monkeypatch.setitem(sys.modules, "psutil", _fake_psutil(bat))
    reply = skills.system_info({"what": "battery"})
    assert reply.startswith("Battery 15% hai") and "3 ghante" in reply and "Charger" in reply


def test_battery_charging(monkeypatch):
    bat = types.SimpleNamespace(percent=80, power_plugged=True, secsleft=-2)
    monkeypatch.setitem(sys.modules, "psutil", _fake_psutil(bat))
    assert skills.system_info({"what": "battery"}) == "Battery 80% hai, charging chal rahi hai."


def test_desktop_without_battery(monkeypatch):
    monkeypatch.setitem(sys.modules, "psutil", _fake_psutil(None))
    assert "Battery nahi mili" in skills.system_info({"what": "battery"})


def test_system_info_all(monkeypatch):
    monkeypatch.setitem(sys.modules, "psutil", _fake_psutil(None))
    reply = skills.system_info({})
    for part in ("CPU 23%", "RAM 61%", "120 GB khali", "2 ghante 5 minute"):
        assert part in reply


# -------------------------------------------------------- set_brightness ---

def test_brightness_level(monkeypatch):
    seen = []
    sbc = types.ModuleType("screen_brightness_control")
    sbc.set_brightness = lambda v: seen.append(v)
    sbc.get_brightness = lambda: [50]
    monkeypatch.setitem(sys.modules, "screen_brightness_control", sbc)
    assert skills.set_brightness({"level": 70}) == "Brightness 70% kar di Boss."
    assert skills.set_brightness({"change": "up"}) == "Brightness 70% kar di Boss."
    assert skills.set_brightness({"change": "down"}) == "Brightness 30% kar di Boss."
    assert seen == [70, 70, 30]


def test_brightness_unsupported_screen(monkeypatch):
    monkeypatch.setitem(sys.modules, "screen_brightness_control", None)
    monkeypatch.setattr(skills.sys, "platform", "linux")
    assert "control nahi" in skills.set_brightness({"level": 50})
    assert "control nahi" in skills.set_brightness({"change": "up"})


# -------------------------------------------------------------- get_date ---

class FrozenDT(datetime.datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2026, 12, 1, 10, 0)          # a Tuesday


@pytest.fixture
def frozen(monkeypatch):
    monkeypatch.setattr(skills.datetime, "datetime", FrozenDT)


def test_today(frozen):
    assert skills.get_date({}) == "Aaj 01 December 2026, Tuesday (Mangalvar) hai."


def test_kal(frozen):
    assert skills.get_date({"target": "kal"}).startswith("Kal 02 December 2026, Wednesday")


def test_days_until_festival(frozen):
    assert skills.get_date({"target": "christmas"}).endswith("me 24 din baaki hain.")
    assert "2027" in skills.get_date({"target": "republic day"})


def test_unknown_target(frozen):
    assert "samajh nahi" in skills.get_date({"target": "blah"})


# ------------------------------------------------------------- set_timer ---

def test_timer_uses_reminder(monkeypatch):
    import reminders
    calls = []
    monkeypatch.setattr(reminders, "add_reminder",
                        lambda text, when: calls.append((text, when)) or "Theek hai Boss, x")
    assert skills.set_timer({"minutes": 5}).startswith("Timer laga diya Boss: 5 minute (")
    assert skills.set_timer({"seconds": 90, "label": "chai"}).startswith(
        "Timer laga diya Boss: 1 minute 30 second (")
    assert calls == [("Timer khatam", "5 minute baad"), ("chai", "1 minute 30 second baad")]


def test_timer_phrases_are_understood_by_reminder_parser():
    import reminders
    now = datetime.datetime(2026, 12, 1, 10, 0)
    assert reminders._parse_time("1 minute 30 second baad", now) == now + datetime.timedelta(seconds=90)
    assert reminders._parse_time("1 ghante 30 minute baad", now) == now + datetime.timedelta(minutes=90)


@pytest.mark.parametrize("args", [{}, {"minutes": 0}, {"hours": 30}, {"minutes": "x"}])
def test_timer_bad_duration(args):
    assert "kitni der" in skills.set_timer(args)


# --------------------------------------------------------- open_settings ---

def test_settings_whitelist(monkeypatch):
    opened = []
    monkeypatch.setattr(skills.sys, "platform", "win32")
    monkeypatch.setattr(skills.os, "startfile", lambda u: opened.append(u), raising=False)
    skills.open_settings({"page": "bluetooth settings"})
    skills.open_settings({"page": "night light"})
    skills.open_settings({"page": "C:\\Windows\\evil.exe"})
    assert opened == ["ms-settings:bluetooth", "ms-settings:nightlight", "ms-settings:"]


# ----------------------------------------------------------- integration ---

def test_skills_registered_and_safe():
    for name in skills.SKILL_TOOLS:
        assert name in tools.TOOLS
        assert name in think.TOOL_SPECS
        assert policy.classify(name, {}) == policy.SAFE


def test_prompt_has_current_date():
    ctx = think.now_context(datetime.datetime(2026, 12, 1, 22, 5))
    assert "Tuesday (Mangalvar), 01 December 2026, 10:05 PM" in ctx


def test_huge_powers_are_refused_before_computing():
    assert not skills.calculate({"expression": "1.0001 ** 5000"}).startswith("Jawab")
    assert skills.calculate({"expression": "1.5 ** 3"}) == "Jawab hai 3.375."
