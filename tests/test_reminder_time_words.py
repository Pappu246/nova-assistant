"""Hinglish time words for reminders/calendar (reminders._parse_time, comms_agent._parse_when).

Every case uses a fixed `now` so results never depend on the wall clock.
"""
import json
import os
import sys
from datetime import datetime, timedelta

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reminders  # noqa: E402

MORNING = datetime(2026, 6, 15, 10, 0)       # Monday 10:00
EVENING = datetime(2026, 6, 15, 20, 30)


def at(now, text):
    return reminders._parse_time(text, now)


def d(day, h, m=0):
    return datetime(2026, 6, day, h, m)


@pytest.fixture(autouse=True)
def _isolated_store(tmp_path, monkeypatch):
    monkeypatch.setattr(reminders, "DB_PATH", str(tmp_path / "reminders.json"))
    monkeypatch.setattr(reminders, "_reminders", [])
    monkeypatch.setattr(reminders, "_load_failed", False)


# ---------------- "am" inside words (the original bug) ----------------

@pytest.mark.parametrize("text, expected", [
    ("shaam 7 baje", d(15, 19)),          # was 07:00 tomorrow: "shaam" contains "am"
    ("sham 7 baje", d(15, 19)),
    ("shaam ko 7 baje", d(15, 19)),
    ("7 baje shaam", d(15, 19)),
    ("kaam 7 baje", d(15, 19)),           # "kaam" is not "am": plain ambiguous 7 -> next = 19:00
    ("naam 11 baje", d(15, 11)),
])
def test_am_inside_a_word_is_not_am(text, expected):
    assert at(MORNING, text) == expected


# ---------------- period words ----------------

@pytest.mark.parametrize("text, expected", [
    ("subah 9 baje", d(16, 9)),           # 09:00 passed at 10:00 -> tomorrow
    ("subah 11 baje", d(15, 11)),
    ("savere 6 baje", d(16, 6)),
    ("morning 8", d(16, 8)),
    ("dopahar 12 baje", d(15, 12)),
    ("dopahar 1 baje", d(15, 13)),
    ("dopahar 3:30", d(15, 15, 30)),
    ("shaam 5:30", d(15, 17, 30)),
    ("evening 6 pm", d(15, 18)),
    ("raat 9 baje", d(15, 21)),
    ("raat 12 baje", d(16, 0)),           # midnight
    ("raat 2 baje", d(16, 2)),            # early morning
    ("night 11", d(15, 23)),
    ("tonight 9", d(15, 21)),
    ("aaj raat 2 baje", d(16, 2)),
    ("12 noon", d(15, 12)),
    ("midnight", d(16, 0)),
    ("aadhi raat", d(16, 0)),
    ("shaam", d(15, 18)),                 # period alone -> its default hour
    ("raat", d(15, 21)),
])
def test_period_words(text, expected):
    assert at(MORNING, text) == expected


@pytest.mark.parametrize("text", [
    "subah 9 pm", "raat 9 am", "shaam 7 am", "subah 19 baje",   # contradictions
    "subah 12 baje", "raat 5 baje", "subah shaam 7 baje",
])
def test_contradicting_period_is_refused(text):
    assert at(MORNING, text) is None


# ---------------- days ----------------

@pytest.mark.parametrize("text, expected", [
    ("kal subah 9 baje", d(16, 9)),       # was 21:00 when said after noon
    ("kal 9 baje", d(16, 9)),             # was today: "kal" ignored once a time was found
    ("kal 5 baje", d(16, 17)),            # later day, no AM/PM: 1-6 -> PM
    ("kal 12 baje", d(16, 12)),
    ("kal 11 baje", d(16, 11)),
    ("kal shaam 7 baje", d(16, 19)),
    ("kal shaam 7", d(16, 19)),
    ("kal raat 12 baje", d(17, 0)),       # the night after tomorrow's evening
    ("kal raat 2 baje", d(17, 2)),
    ("tomorrow 9 am", d(16, 9)),
    ("tomorrow at 5:30 pm", d(16, 17, 30)),
    ("tomorrow evening", d(16, 18)),
    ("kal", d(16, 9)),
    ("kal shaam", d(16, 18)),
    ("parso 10 baje", d(17, 10)),
    ("parso shaam", d(17, 18)),
    ("day after tomorrow", d(17, 9)),
    ("day after tomorrow 4 pm", d(17, 16)),
    ("aaj shaam 6 baje", d(15, 18)),
    ("today 4 pm", d(15, 16)),
    ("kal 07:00", d(16, 7)),
])
def test_day_words(text, expected):
    assert at(MORNING if "aaj raat" not in text else EVENING, text) == expected


@pytest.mark.parametrize("text", [
    "aaj 5 am",            # already gone today
    "aaj subah 9 baje",
    "aaj 9:00",
    "aaj",                 # day but no time
    "today",
    "aaj kal 5 baje",      # two different days
    "kal parso",
])
def test_impossible_or_incomplete_day_is_refused(text):
    assert at(MORNING, text) is None


def test_aaj_ambiguous_hour_with_nothing_left_today_is_refused():
    assert at(EVENING, "aaj 5 baje") is None
    assert at(EVENING, "5 baje") == d(16, 5)          # no day named -> tomorrow


@pytest.mark.parametrize("text", ["kalpana", "kalam se likho", "aajkal", "parsooni"])
def test_day_words_only_as_whole_words(text):
    assert at(MORNING, text) is None


# ---------------- Hinglish fractions ----------------

@pytest.mark.parametrize("text, expected", [
    ("saadhe 5 baje", d(15, 17, 30)),
    ("sadhe 9 baje", d(15, 21, 30)),      # 09:30 already gone at 10:00 -> 21:30
    ("sawa 9 baje subah", d(16, 9, 15)),
    ("paune 1 baje", d(15, 12, 45)),
    ("paune 1 baje raat", d(16, 0, 45)),
    ("dedh baje", d(15, 13, 30)),
    ("dhai baje", d(15, 14, 30)),
    ("saadhe 5 pm", d(15, 17, 30)),
    ("kal saadhe 10 baje", d(16, 10, 30)),
])
def test_fractions(text, expected):
    assert at(MORNING, text) == expected


# ---------------- am/pm and 24h ----------------

@pytest.mark.parametrize("text, expected", [
    ("5pm", d(15, 17)), ("5 P.M.", d(15, 17)), ("5 p.m", d(15, 17)), ("11:15am", d(15, 11, 15)),
    ("9 o'clock", d(15, 21)), ("at 5", d(15, 17)), ("at 17:00", d(15, 17)),
    ("5:30", d(16, 5, 30)),              # HH:MM alone is 24-hour
    ("5:30 baje", d(15, 17, 30)),        # with baje it is a 12-hour reading
    ("07:00", d(16, 7)), ("17.45", d(15, 17, 45)),
    ("07 baje", d(16, 7)),               # leading zero = 24-hour (not 19:00)
    ("09:30 baje", d(16, 9, 30)),
])
def test_am_pm_and_24h(text, expected):
    assert at(MORNING, text) == expected


@pytest.mark.parametrize("text", ["13 pm", "0 am", "0 pm", "15:00 pm", "25 baje", "5:75 baje"])
def test_am_pm_needs_a_12_hour_value(text):
    assert at(MORNING, text) is None


# ---------------- numbers that are not understood ----------------

@pytest.mark.parametrize("text", [
    "25 dec shaam 6 baje",     # a date reminders does not handle: never "today 18:00"
    "25 dec",
    "5 baje 7 baje",           # two times
    "2026",
    "room 204 me 5 baje",
    "10 minute",               # no "baad/in"
    "kal 10 minute baad",      # day + duration
    "shaam 10 minute baad",
    "raat 2 ghante baad",
    "at 5 min",
    "in 400 days",             # absurd
    "in 0 minutes",
    "room 204 me 10 minute baad",
    "10 minute baad 7",
])
def test_unexplained_numbers_are_refused(text):
    assert at(MORNING, text) is None


def test_iso_datetime():
    assert at(MORNING, "2026-06-20 17:00") == d(20, 17)
    assert at(MORNING, "2026-06-20T07:05") == d(20, 7, 5)
    assert at(MORNING, "2026-06-15 09:00") is None          # past
    assert at(MORNING, "2026-02-30 10:00") is None          # not a date
    # The old parser read "2026-..." as 20:26 today.
    assert at(MORNING, "2026-06-20 17:00") != d(15, 20, 26)


# ---------------- relative ----------------

@pytest.mark.parametrize("text, delta", [
    ("10 minute baad", timedelta(minutes=10)),
    ("in 90 minutes", timedelta(minutes=90)),
    ("2 ghante baad", timedelta(hours=2)),
    ("1 ghanta 30 minute baad", timedelta(minutes=90)),     # was 30 minutes (hour dropped)
    ("in 2 hours 15 mins", timedelta(hours=2, minutes=15)),
    ("aadha ghanta baad", timedelta(minutes=30)),
    ("dedh ghante baad", timedelta(minutes=90)),
    ("dhai ghante mein", timedelta(minutes=150)),
    ("half an hour later", timedelta(minutes=30)),
    ("in 45 sec", timedelta(seconds=45)),
    ("3 din baad", timedelta(days=3)),
    ("5 min me", timedelta(minutes=5)),
])
def test_relative(text, delta):
    assert at(MORNING, text) == MORNING + delta


def test_relative_uses_wall_clock_by_default():
    before = datetime.now()
    got = reminders._parse_time("10 minute baad")
    assert before + timedelta(minutes=10) <= got <= datetime.now() + timedelta(minutes=10)


# ---------------- clock on a calendar day ----------------

@pytest.mark.parametrize("text, expected", [
    ("10 baje", (10, 0, False)), ("10", (10, 0, False)), ("5 baje", (17, 0, False)),
    ("5", (17, 0, False)), ("shaam 6 baje", (18, 0, False)), ("6 pm", (18, 0, False)),
    ("10:30", (10, 30, False)), ("raat 2 baje", (2, 0, True)), ("raat 12 baje", (0, 0, True)),
    ("subah", (9, 0, False)), ("saadhe 4 baje", (16, 30, False)),
])
def test_parse_clock_on_day(text, expected):
    assert reminders.parse_clock_on_day(text) == expected


@pytest.mark.parametrize("text", ["kal 6 baje", "13 pm", "6 baje 7 baje", "baad", "", "25 baje",
                                  "room 5 shaam 6 baje", "6 baje 7",
                                  "subah 9 pm", "aaj shaam"])
def test_parse_clock_on_day_refuses(text):
    assert reminders.parse_clock_on_day(text) is None


# ---------------- calendar (comms_agent._parse_when) ----------------

class _Clock:
    def __init__(self, fixed):
        frozen = fixed

        class _DT(datetime):
            @classmethod
            def now(cls, tz=None):
                return frozen
        self.datetime = _DT
        self.timedelta = timedelta


@pytest.fixture
def frozen_both(monkeypatch):
    import comms_agent

    def _set(now):
        clock = _Clock(now)
        monkeypatch.setattr(reminders, "datetime", clock)
        monkeypatch.setattr(comms_agent, "datetime", clock)
        return comms_agent
    return _set


@pytest.mark.parametrize("text, expected", [
    ("25 dec 10 baje", datetime(2026, 12, 25, 10)),
    ("25 dec shaam 6 baje", datetime(2026, 12, 25, 18)),   # was refused / never 06:00
    ("25 dec 5 baje", datetime(2026, 12, 25, 17)),          # same rule as "kal 5 baje"
    ("25 dec 6 pm", datetime(2026, 12, 25, 18)),
    ("25 dec 10", datetime(2026, 12, 25, 10)),
    ("25/12 10:30", datetime(2026, 12, 25, 10, 30)),
    ("25 dec raat 2 baje", datetime(2026, 12, 26, 2)),
    ("25 dec 2026 18:30", datetime(2026, 12, 25, 18, 30)),
    ("2026-12-25 18:30", datetime(2026, 12, 25, 18, 30)),
    ("kal shaam 7 baje", datetime(2026, 6, 16, 19)),        # was 07:00
    ("kal 5 baje", datetime(2026, 6, 16, 17)),              # was 05:00
    ("kal subah 9 baje", datetime(2026, 6, 16, 9)),
    ("tomorrow 9 am", datetime(2026, 6, 16, 9)),
    ("kal", datetime(2026, 6, 16, 9)),
    ("parso shaam", datetime(2026, 6, 17, 18)),
    ("5 minute baad", datetime(2026, 6, 15, 10, 5)),
    ("next week", datetime(2026, 6, 22, 10)),
    ("25 sep", datetime(2026, 9, 25, 9)),
    ("1 jan 9 baje", datetime(2027, 1, 1, 9)),
])
def test_calendar_parse_when(frozen_both, text, expected):
    ca = frozen_both(MORNING)
    assert ca._parse_when(text) == expected


@pytest.mark.parametrize("text", ["25 dec 13 pm", "25 dec kal 6 baje", "kalpana",
                                  "25 dec subah 9 pm", "kalyan 5"])
def test_calendar_refuses_what_it_cannot_read(frozen_both, text):
    ca = frozen_both(MORNING)
    assert ca._parse_when(text) is None


# ---------------- add_reminder end to end ----------------

def test_add_reminder_stores_the_evening_time(monkeypatch):
    monkeypatch.setattr(reminders, "datetime", _Clock(MORNING))
    msg = reminders.add_reminder("dawai", "shaam 7 baje")
    assert "07:00 PM" in msg
    with open(reminders.DB_PATH, encoding="utf-8") as f:
        assert json.load(f)[0]["when"] == "2026-06-15T19:00:00"



# ---------------- Codex review follow-ups ----------------

def test_next_occurrence_compares_minutes_too():
    now = datetime(2026, 6, 15, 10, 30)
    assert at(now, "10:45 baje") == d(15, 10, 45)          # still ahead (was 22:45)
    assert at(now, "10:15 baje") == d(15, 22, 15)
    assert at(now, "saadhe 10 baje") == d(15, 22, 30)      # 10:30 is not ahead (== now)
    assert at(now, "paune 11 baje") == d(15, 10, 45)


@pytest.mark.parametrize("text, expected", [
    ("at 17", d(15, 17)), ("at 0", d(16, 0)), ("at 07", d(16, 7)), ("at 23", d(15, 23)),
    ("shaam 19", d(15, 19)), ("tonight 21", d(15, 21)),
])
def test_bare_24h_hours_are_exact(text, expected):
    assert at(datetime(2026, 6, 15, 10, 0), text) == expected


def test_bare_17_after_five_pm_is_tomorrow_17_not_5_am():
    assert at(datetime(2026, 6, 15, 18, 0), "at 17") == d(16, 17)


@pytest.mark.parametrize("text", ["at 24", "at 99", "subah 19", "raat 15"])
def test_bad_bare_hours_are_refused(text):
    assert at(MORNING, text) is None


def test_calendar_night_rollover_before_year(frozen_both):
    ca = frozen_both(datetime(2026, 12, 25, 3, 0))           # 25 Dec, after 02:00
    assert ca._parse_when("25 dec raat 2 baje") == datetime(2026, 12, 26, 2, 0)
    ca = frozen_both(datetime(2026, 12, 26, 3, 0))           # that moment has passed
    assert ca._parse_when("25 dec raat 2 baje") == datetime(2027, 12, 26, 2, 0)



@pytest.mark.parametrize("text", [
    "agle hafte 5 baje", "next week",
    "dec 5 baje", "march mein 5 baje", "is saal", "date 5 baje",
    "tue 5 pm", "mon 5 baje",                     # short forms stay refused (ambiguous)
    "monday ya friday 5 baje", "kal monday 5 baje", "monday 2 ghante baad",
    "monday monday 5 baje", "next", "agle 5 baje",
])
def test_unsupported_date_words_are_refused_not_dropped(text):
    assert at(datetime(2026, 6, 16, 10, 0), text) is None    # a Tuesday


TUESDAY_10 = datetime(2026, 6, 16, 10, 0)


@pytest.mark.parametrize("text, expected", [
    ("monday at 5", d(22, 17)),                   # coming Monday, later-day rules
    ("monday ko 5 baje", d(22, 17)),
    ("somvar shaam 6 baje", d(22, 18)),
    ("friday 5 pm", d(19, 17)),
    ("next friday", d(19, 9)),                    # day only -> 09:00
    ("sunday 10 baje", d(21, 10)),
    ("ravivar 10 baje", d(21, 10)),
    ("shukravar ko subah 9 baje", d(19, 9)),
    ("wednesday 9 baje", d(17, 9)),               # tomorrow by weekday: 9 = morning
    ("tuesday 5 baje", d(16, 17)),                # said on Tuesday, still ahead -> today
    ("mangalvar subah 9 baje", d(23, 9)),         # today's 09:00 passed -> next Tuesday
    ("agle tuesday 5 baje", d(23, 17)),           # "agle" never means today
    ("next monday 11:30 am", d(22, 11, 30)),
    ("monday 5 baje yaad dilana meeting", d(22, 17)),
])
def test_weekdays(text, expected):
    assert at(TUESDAY_10, text) == expected


@pytest.mark.parametrize("text", ["monday 5 baje", "shaam 6 baje next"])
def test_unsupported_date_words_in_calendar_clock(text):
    assert reminders.parse_clock_on_day(text) is None


def test_ordinary_words_are_not_date_words():
    now = datetime(2026, 6, 15, 10, 0)
    assert at(now, "sun 5 baje") == d(15, 17)                 # "sun" = listen, not Sunday
    assert at(now, "shaam ko 7 baje mandir") == d(15, 19)



@pytest.mark.parametrize("text, expected", [
    ("next week 5 pm", datetime(2026, 6, 22, 17, 0)),
    ("agle hafte 5 baje", datetime(2026, 6, 22, 17, 0)),
    ("agle hafte shaam 7 baje", datetime(2026, 6, 22, 19, 0)),
    ("next week 10:30", datetime(2026, 6, 22, 10, 30)),
    ("agle hafte mein subah 9 baje", datetime(2026, 6, 22, 9, 0)),
    ("next week raat 2 baje", datetime(2026, 6, 23, 2, 0)),
    ("next week", datetime(2026, 6, 22, 10, 0)),
    ("agle hafte", datetime(2026, 6, 22, 10, 0)),
])
def test_calendar_next_week_keeps_the_clock(frozen_both, text, expected):
    ca = frozen_both(MORNING)
    assert ca._parse_when(text) == expected


@pytest.mark.parametrize("text", ["next week 13 pm", "next week monday 5 baje", "agle hafte kal 5 baje",
                                  "next week subah 9 pm", "next week 5 baje 6 baje"])
def test_calendar_next_week_with_unreadable_time_is_refused(frozen_both, text):
    ca = frozen_both(MORNING)
    assert ca._parse_when(text) is None
