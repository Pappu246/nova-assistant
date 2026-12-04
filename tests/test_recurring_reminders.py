"""Repeating reminders: "roz subah 8 baje", "har 2 ghante", "har monday",
"weekdays 9 baje"; deleting one reminder by name. Synthetic clock + files."""
import datetime as _dt
import json

import pytest

import intent_guard
import reminders

TUE_10 = _dt.datetime(2026, 12, 1, 10, 0)          # a Tuesday


def d(day, h, m=0):
    return _dt.datetime(2026, 12, day, h, m)


@pytest.mark.parametrize("text, first, kind", [
    ("roz subah 8 baje dawai yaad dilana", d(2, 8), "daily"),
    ("roz 9 baje", d(2, 9), "daily"),                  # habit: 9 = morning (not 21:00)
    ("roz 5 baje", d(1, 17), "daily"),                 # 1-6 = evening
    ("daily 9 pm", d(1, 21), "daily"),
    ("har din raat 10 baje", d(1, 22), "daily"),
    ("har shaam 7 baje walk", d(1, 19), "daily"),
    ("roz raat 2 baje", d(2, 2), "daily"),
    ("kal se roz 9 baje", d(2, 9), "daily"),
    ("har monday 10 baje standup", d(7, 10), "weekly"),
    ("har saturday", d(5, 9), "weekly"),
    ("every friday 5 pm", d(4, 17), "weekly"),
    ("weekdays 9 baje", d(2, 9), "weekdays"),
])
def test_repeating_first_time(text, first, kind):
    t, rep = reminders.parse_reminder(text, TUE_10)
    assert t == first and rep["kind"] == kind


@pytest.mark.parametrize("text, seconds", [
    ("har 2 ghante paani peene ki yaad dilana", 7200),
    ("har ghante", 3600),
    ("hourly", 3600),
    ("har aadhe ghante", 1800),
    ("har 30 minute stretch karna", 1800),
    ("every 45 minutes", 2700),
])
def test_intervals(text, seconds):
    t, rep = reminders.parse_reminder(text, TUE_10)
    assert rep == {"kind": "interval", "seconds": seconds}
    assert t == TUE_10 + _dt.timedelta(seconds=seconds)


@pytest.mark.parametrize("text", [
    "har 1 minute", "har 2 minute", "har 30 ghante",     # too often / too rare
    "roz dawai",                                          # no time
    "roz har 2 ghante",                                   # two rules
    "har 2 ghante 9 baje se",                             # clock with interval: not yet
    "har ghante kal",
])
def test_unclear_repeats_ask_again(text):
    assert reminders.parse_reminder(text, TUE_10) == (None, None)


def test_one_time_unchanged():
    assert reminders.parse_reminder("kal 5 baje", TUE_10) == (d(2, 17), None)
    assert reminders.parse_reminder("5 minute baad", TUE_10) == (TUE_10 + _dt.timedelta(minutes=5), None)


def test_next_due_skips_missed():
    assert reminders.next_due({"kind": "daily"}, d(1, 8) - _dt.timedelta(days=6), TUE_10) == d(2, 8)
    assert reminders.next_due({"kind": "interval", "seconds": 7200}, d(1, 5), TUE_10) == d(1, 11)
    fri_9 = d(4, 9)
    assert reminders.next_due({"kind": "weekdays"}, fri_9, fri_9) == d(7, 9)   # skips weekend
    assert reminders.next_due({"kind": "weekly"}, d(1, 9), TUE_10) == d(8, 9)


def test_repeating_reminder_fires_and_moves_on():
    reminders._reminders[:] = [{"text": "dawai", "when": d(1, 8).isoformat(), "done": False,
                                "repeat": {"kind": "daily"}},
                               {"text": "once", "when": d(1, 9).isoformat(), "done": False}]
    said = []
    fired = reminders._fire_due(said.append, TUE_10)
    assert fired == ["dawai", "once"] == said
    rep, once = reminders._reminders
    assert rep["done"] is False and rep["when"] == d(2, 8).isoformat()
    assert once["done"] is True
    saved = json.load(open(reminders.DB_PATH, encoding="utf-8"))
    assert saved[0]["when"] == d(2, 8).isoformat()
    # not due again the same day
    assert reminders._fire_due(said.append, TUE_10 + _dt.timedelta(hours=1)) == []


def test_bad_repeat_rule_fires_once_like_normal():
    reminders._reminders[:] = [{"text": "x", "when": d(1, 8).isoformat(), "done": False,
                                "repeat": {"kind": "interval", "seconds": 1}}]
    reminders._fire_due(lambda t: None, TUE_10)
    assert reminders._reminders[0]["done"] is True


def test_add_reminder_message_and_storage():
    msg = reminders.add_reminder("paani peena", "har 2 ghante")
    assert msg.startswith("Theek hai Boss, har 2 ghante yaad dilaunga: paani peena")
    assert reminders._reminders[-1]["repeat"] == {"kind": "interval", "seconds": 7200}
    msg = reminders.add_reminder("dawai", "roz subah 8 baje")
    assert msg.startswith("Theek hai Boss, roz 08:00 AM pe yaad dilaunga: dawai")
    assert "(roz)" in reminders.list_reminders()


def test_intent_guard_accepts_repeating_phrase():
    args, retry = intent_guard.fix_time_args(
        "set_reminder", {"text": "paani peena", "when": "every 2 hours"},
        "har 2 ghante paani peene ki yaad dilana")
    assert retry is None and args["when"] == "har 2 ghante paani peene ki yaad dilana"


# ---------------- delete one reminder ----------------

def _seed(*texts):
    reminders._reminders[:] = [{"text": t, "when": d(5, 9).isoformat(), "done": False}
                               for t in texts]


def test_delete_single_match():
    _seed("chai peena", "dawai lena")
    assert "hata diya" in reminders.tool_delete_reminder({"text": "chai wala reminder"})
    assert [r["text"] for r in reminders._reminders] == ["dawai lena"]


def test_delete_ambiguous_deletes_nothing():
    _seed("call mummy", "call papa")
    reply = reminders.delete_reminder("call")
    assert "2 reminders milte hain" in reply and len(reminders._reminders) == 2


def test_delete_no_match_and_empty():
    _seed("chai")
    assert "nahi mila" in reminders.delete_reminder("gym")
    assert "Kaunsa" in reminders.delete_reminder("reminder hatao")
    assert len(reminders._reminders) == 1
