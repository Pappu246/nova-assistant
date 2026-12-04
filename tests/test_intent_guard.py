"""intent_guard: reminder/calendar time from Boss's own words; music without a name.

Real bugs seen on Boss's PC (Dec 2026, text mode):
- "kal shaam 7 baje meeting calendar mein daalo" -> LLM sent when="kal 7 baje"
  -> calendar saved 07:00 AM;
- "saadhe 5 baje yaad dilana call" -> LLM sent an unparseable / invented time;
- "youtube koi gaana bajao" -> NOVA asked "Kaunsa gaana bajana hai boss?".
The LLM (think) is replaced by a stub; reminders/calendar use isolated files.
"""
import datetime
import json

import pytest

import brain
import comms_agent
import intent_guard
import policy
import reminders


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    folder = tmp_path / "guard"
    folder.mkdir()
    monkeypatch.setattr(reminders, "DB_PATH", str(folder / "reminders.json"))
    monkeypatch.setattr(reminders, "_reminders", [])
    monkeypatch.setattr(reminders, "_load_failed", False)
    monkeypatch.setattr(comms_agent, "CALENDAR_PATH", str(folder / "calendar.json"))
    monkeypatch.setattr(policy, "_pending", {})
    return folder


def llm_says(monkeypatch, decision):
    monkeypatch.setattr(brain, "think", lambda *a, **k: decision)


def tomorrow():
    return datetime.date.today() + datetime.timedelta(days=1)


def saved_calendar(folder):
    return json.loads((folder / "calendar.json").read_text(encoding="utf-8"))


# ---------------- time comes from Boss's words ----------------

def test_calendar_keeps_shaam_that_the_llm_dropped(monkeypatch, isolated):
    llm_says(monkeypatch, {"mode": "tool", "tool": "calendar_add",
                           "args": {"title": "Meeting", "when": "kal 7 baje"}})
    reply = brain.ask_nova("kal shaam 7 baje meeting calendar mein daalo")
    events = saved_calendar(isolated)
    assert len(events) == 1
    when = datetime.datetime.fromisoformat(events[0]["when"])
    assert (when.date(), when.hour, when.minute) == (tomorrow(), 19, 0)
    assert "07:00 PM" in reply


def test_reminder_keeps_shaam_that_the_llm_dropped(monkeypatch):
    llm_says(monkeypatch, {"mode": "tool", "tool": "set_reminder",
                           "args": {"text": "dawai", "when": "kal 7 baje"}})
    reply = brain.ask_nova("kal shaam 7 baje yaad dilana dawai")
    assert len(reminders._reminders) == 1
    when = datetime.datetime.fromisoformat(reminders._reminders[0]["when"])
    assert (when.date(), when.hour) == (tomorrow(), 19)
    assert "07:00 PM" in reply


def test_llm_invented_am_pm_is_not_used(monkeypatch):
    """'kal saadhe 5 baje' (later day, no am/pm) -> 17:30 by NOVA's rules,
    whatever AM/PM the LLM made up."""
    llm_says(monkeypatch, {"mode": "tool", "tool": "set_reminder",
                           "args": {"text": "call", "when": "5:30 AM"}})
    brain.ask_nova("kal saadhe 5 baje yaad dilana call")
    when = datetime.datetime.fromisoformat(reminders._reminders[0]["when"])
    assert (when.date(), when.hour, when.minute) == (tomorrow(), 17, 30)


def test_label_numbers_do_not_block_the_users_time(monkeypatch):
    """'2 tablet' is part of the label; the time is still Boss's 'kal subah 9 baje'."""
    llm_says(monkeypatch, {"mode": "tool", "tool": "set_reminder",
                           "args": {"text": "2 tablet lena", "when": "kal 9 baje"}})
    brain.ask_nova("kal subah 9 baje yaad dilana 2 tablet lena")
    when = datetime.datetime.fromisoformat(reminders._reminders[0]["when"])
    assert (when.date(), when.hour) == (tomorrow(), 9)


@pytest.mark.parametrize("user, llm_when", [
    ("15 august 5 baje yaad dilana meeting", "5 PM"),        # month name: unsupported
    ("yaad dilana dawai", "shaam 7 baje"),                    # Boss gave no time
    ("subah 9 baje aur shaam 7 baje yaad dilana", "9 baje"),  # two times
])
def test_no_clear_time_in_users_words_asks_again(monkeypatch, user, llm_when):
    llm_says(monkeypatch, {"mode": "tool", "tool": "set_reminder",
                           "args": {"text": "synthetic", "when": llm_when}})
    reply = brain.ask_nova(user)
    assert reminders._reminders == []
    assert "samajh nahi aaya" in reply


def test_calendar_without_clear_time_asks_again(monkeypatch, isolated):
    llm_says(monkeypatch, {"mode": "tool", "tool": "calendar_add",
                           "args": {"title": "Meeting", "when": "kal 7 baje"}})
    reply = brain.ask_nova("meeting calendar mein daalo")
    assert not (isolated / "calendar.json").exists()
    assert "samajh nahi aaya" in reply and "calendar" in reply


def test_relative_time_still_works(monkeypatch):
    llm_says(monkeypatch, {"mode": "tool", "tool": "set_reminder",
                           "args": {"text": "chai", "when": "5 minute baad"}})
    before = datetime.datetime.now()
    brain.ask_nova("5 minute baad chai yaad dilana")
    when = datetime.datetime.fromisoformat(reminders._reminders[0]["when"])
    assert datetime.timedelta(minutes=4) < when - before < datetime.timedelta(minutes=6)


def test_fix_time_args_unit():
    args, retry = intent_guard.fix_time_args(
        "calendar_add", {"title": "x", "when": "kal 7 baje", "time": "7", "date": "kal"},
        "kal shaam 7 baje x calendar mein daalo")
    assert retry is None
    assert args["when"] == "kal shaam 7 baje x calendar mein daalo"
    assert "time" not in args and "date" not in args
    same = {"contact": "x"}
    assert intent_guard.fix_time_args("whatsapp_send", same, "anything") == (same, None)


def test_guard_error_never_lets_llm_time_through(monkeypatch):
    def boom():
        raise RuntimeError("synthetic")
    monkeypatch.setitem(intent_guard._TIME_TOOLS, "set_reminder",
                        ("text", boom, intent_guard.REMINDER_RETRY))
    decision = {"mode": "tool", "tool": "set_reminder",
                "args": {"text": "x", "when": "kal 7 baje"}}
    out = intent_guard.apply(decision, "kal shaam 7 baje yaad dilana x")
    assert out == {"mode": "chat", "reply": intent_guard.REMINDER_RETRY}


# ---------------- music without a song name ----------------

@pytest.mark.parametrize("text, query", [
    ("youtube koi gaana bajao", intent_guard.DEFAULT_SONG_QUERY),
    ("gaana bajao", intent_guard.DEFAULT_SONG_QUERY),
    ("koi accha sa song chalao", intent_guard.DEFAULT_SONG_QUERY),
    ("music play karo", intent_guard.DEFAULT_SONG_QUERY),
    ("kesariya gaana bajao", "kesariya"),
    ("arijit ke songs sunao", "arijit"),
])
def test_music_request(text, query):
    assert intent_guard.music_request(text) == query


@pytest.mark.parametrize("text", [
    "gaana band karo", "gaana mat bajao", "song stop karo", "next song",
    "kaunsa gaana accha hai", "youtube kholo", "time kya hai", "",
])
def test_not_a_play_request(text):
    assert intent_guard.music_request(text) is None


def test_chat_question_becomes_play(monkeypatch):
    played = []
    monkeypatch.setattr(brain, "TOOLS", {"play_youtube": lambda a: played.append(dict(a)) or "ok"})
    llm_says(monkeypatch, {"mode": "chat", "reply": "Kaunsa gaana bajana hai boss?"})
    brain.ask_nova("youtube koi gaana bajao")
    assert played == [{"query": intent_guard.DEFAULT_SONG_QUERY}]


def test_play_youtube_without_query_gets_default(monkeypatch):
    played = []
    monkeypatch.setattr(brain, "TOOLS", {"play_youtube": lambda a: played.append(dict(a)) or "ok"})
    llm_says(monkeypatch, {"mode": "tool", "tool": "play_youtube", "args": {"query": ""}})
    brain.ask_nova("koi gaana bajao")
    assert played == [{"query": intent_guard.DEFAULT_SONG_QUERY}]


def test_named_song_from_llm_is_kept():
    decision = {"mode": "tool", "tool": "play_youtube", "args": {"query": "Kesariya"}}
    assert intent_guard.apply(decision, "youtube pe kesariya chalao") == decision


def test_normal_chat_is_untouched():
    decision = {"mode": "chat", "reply": "Java ek programming language hai."}
    assert intent_guard.apply(decision, "java kya hai") == decision
    assert intent_guard.apply(None, "x") is None
