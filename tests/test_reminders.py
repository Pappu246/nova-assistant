import json
import os
import sys
import pytest
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reminders


# Derive the production default independently of the collection-time override.
# Do not read this file: it may contain a developer's private reminders.
_REAL_DB_PATH = os.path.join(os.path.dirname(os.path.abspath(reminders.__file__)),
                             "reminders.json")


@pytest.fixture(autouse=True)
def _isolated_store(tmp_path, monkeypatch):
    """Keep every test away from the user's real reminders.json.

    add_reminder()/clear_reminders() call _save(), which writes DB_PATH -
    the reminders.json next to reminders.py, i.e. the live data file on a
    developer machine. clear_reminders() also empties the whole list, so
    without this fixture a local `pytest` run silently deleted the user's
    pending reminders. Redirect the store to a per-test temp file and start
    from an empty in-memory list (monkeypatch restores both afterwards).
    """
    monkeypatch.setattr(reminders, "DB_PATH", str(tmp_path / "reminders.json"))
    monkeypatch.setattr(reminders, "_reminders", [])


class _FrozenClock:
    """Stand-in for the `datetime` module inside reminders with a fixed now().

    reminders only uses datetime.datetime and datetime.timedelta, so those are
    the only two attributes provided.
    """

    def __init__(self, fixed_now):
        frozen = fixed_now

        class _DT(datetime):
            @classmethod
            def now(cls, tz=None):
                return frozen

        self.datetime = _DT
        self.timedelta = timedelta


def _freeze(monkeypatch, fixed_now):
    monkeypatch.setattr(reminders, "datetime", _FrozenClock(fixed_now))


def test_parse_minutes():
    target = reminders._parse_time("10 minute baad")
    assert target is not None
    diff = target - datetime.now()
    assert 9 <= diff.total_seconds() / 60 <= 11


def test_parse_hours():
    target = reminders._parse_time("2 ghante baad")
    assert target is not None
    diff = target - datetime.now()
    assert 1.9 <= diff.total_seconds() / 3600 <= 2.1


def test_parse_baje():
    target = reminders._parse_time("5 baje")
    assert target is not None
    assert target.hour in (5, 17)


def test_parse_tomorrow():
    target = reminders._parse_time("kal 9 baje")
    assert target is not None
    # Compare full dates: comparing .day alone failed across a month boundary
    # (e.g. 30 Nov -> 1 Dec gives 1 >= 30 == False).
    assert target.date() >= datetime.now().date()


def test_bad_parse_returns_none():
    assert reminders._parse_time("kabhi bhi nahi") is None


def test_invalid_hour_time_returns_none_and_handles_gracefully():
    assert reminders._parse_time("25 baje") is None
    assert reminders._parse_time("25:00") is None
    assert reminders._parse_time("14:75") is None
    r = reminders.add_reminder("test", "25 baje")
    assert "samajh nahi aaya" in r.lower()


# Clock times chosen so both branches of the "baje" afternoon inference
# (now.hour < 12 and now.hour >= 12) are exercised deterministically.
_MORNING = datetime(2026, 6, 15, 8, 0, 0)
_AFTERNOON = datetime(2026, 6, 15, 14, 0, 0)


@pytest.mark.parametrize("fixed_now", [_MORNING, _AFTERNOON], ids=["morning", "afternoon"])
@pytest.mark.parametrize("text", [
    "24:00", "25:00", "99:00",          # hour out of range, 24h form
    "10:60", "10:99", "14:75", "0:60",  # minute out of range
    "24 baje", "25 baje", "99 baje",    # hour out of range, Hinglish form
    "13:60 pm", "25 pm", "25 am",       # out of range with an AM/PM marker
])
def test_out_of_range_time_returns_none(monkeypatch, fixed_now, text):
    _freeze(monkeypatch, fixed_now)
    assert reminders._parse_time(text) is None


@pytest.mark.parametrize("fixed_now", [_MORNING, _AFTERNOON], ids=["morning", "afternoon"])
@pytest.mark.parametrize("text, hour, minute", [
    ("0:00", 0, 0),          # lower bounds
    ("00:00", 0, 0),
    ("23:59", 23, 59),       # upper bounds
    ("12:00", 12, 0),
    ("12 am", 0, 0),         # midnight
    ("12:30 am", 0, 30),
    ("12 pm", 12, 0),        # noon
    ("1 am", 1, 0),
    ("1 pm", 13, 0),
    ("11:59 pm", 23, 59),
    ("11:59 am", 11, 59),
])
def test_boundary_times_still_parse(monkeypatch, fixed_now, text, hour, minute):
    _freeze(monkeypatch, fixed_now)
    target = reminders._parse_time(text)
    assert target is not None
    assert (target.hour, target.minute, target.second) == (hour, minute, 0)
    # A clock time is never scheduled in the past: it rolls to tomorrow.
    assert fixed_now <= target < fixed_now + timedelta(days=1)


def test_ambiguous_baje_means_the_next_matching_clock_time(monkeypatch):
    # "5 baje" with no AM/PM is the next 5 o'clock still ahead. Previously at
    # 08:00 it became 05:00 TOMORROW (21 hours away) instead of 17:00 today.
    _freeze(monkeypatch, _MORNING)
    assert reminders._parse_time("5 baje") == datetime(2026, 6, 15, 17, 0)
    assert reminders._parse_time("9 baje") == datetime(2026, 6, 15, 9, 0)    # 9 AM is still ahead
    assert reminders._parse_time("7 baje") == datetime(2026, 6, 15, 19, 0)   # 7 AM is gone
    assert reminders._parse_time("12 baje") == datetime(2026, 6, 15, 12, 0)
    _freeze(monkeypatch, _AFTERNOON)
    assert reminders._parse_time("5 baje") == datetime(2026, 6, 15, 17, 0)
    assert reminders._parse_time("11 baje") == datetime(2026, 6, 15, 23, 0)
    assert reminders._parse_time("12 baje") == datetime(2026, 6, 16, 0, 0)   # midnight is next
    _freeze(monkeypatch, datetime(2026, 6, 15, 23, 30))
    assert reminders._parse_time("5 baje") == datetime(2026, 6, 16, 5, 0)    # nothing left today


def test_relative_times_unchanged(monkeypatch):
    _freeze(monkeypatch, _AFTERNOON)
    assert reminders._parse_time("in 90 minutes") == _AFTERNOON + timedelta(minutes=90)
    assert reminders._parse_time("30 minute baad") == _AFTERNOON + timedelta(minutes=30)
    assert reminders._parse_time("2 ghante baad") == _AFTERNOON + timedelta(hours=2)
    assert reminders._parse_time("tomorrow") == datetime(2026, 6, 16, 9, 0)


def test_tool_set_reminder_rejects_invalid_time_without_saving():
    # Previously the ValueError escaped through the tool wrapper to the caller.
    r = reminders.tool_set_reminder({"text": "chai", "when": "25:00"})
    assert "samajh nahi aaya" in r.lower()
    assert reminders._reminders == []
    assert not os.path.exists(reminders.DB_PATH)


def test_valid_reminder_is_saved_to_isolated_store_only():
    r = reminders.add_reminder("isolated", "23:59")
    assert "yaad dilaunga" in r.lower()
    assert reminders.DB_PATH != _REAL_DB_PATH
    with open(reminders.DB_PATH, encoding="utf-8") as f:
        saved = json.load(f)
    assert [x["text"] for x in saved] == ["isolated"]
    reminders.clear_reminders()


def test_add_reminder_bad_time_asks():
    r = reminders.add_reminder("test", "ajib samay")
    assert "samajh nahi aaya" in r.lower()


def test_add_reminder_valid():
    r = reminders.add_reminder("test meeting", "30 minute baad")
    assert "yaad dilaunga" in r.lower() or "theek hai" in r.lower()
    reminders.clear_reminders()


def test_clear_reminders():
    reminders.add_reminder("t1", "10 minute baad")
    reminders.add_reminder("t2", "20 minute baad")
    result = reminders.clear_reminders()
    assert "2" in result or "0" in result
