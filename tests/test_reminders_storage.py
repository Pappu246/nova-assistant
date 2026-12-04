"""reminders.json safety: atomic save, unreadable file never overwritten,
a malformed entry never blocks the others, speech runs outside the lock."""
import json
import os
import sys
import threading
from datetime import datetime, timedelta

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reminders  # noqa: E402


@pytest.fixture
def store(tmp_path, monkeypatch):
    folder = tmp_path / "rem"
    folder.mkdir()
    path = folder / "reminders.json"
    monkeypatch.setattr(reminders, "DB_PATH", str(path))
    monkeypatch.setattr(reminders, "_reminders", [])
    monkeypatch.setattr(reminders, "_load_failed", False)
    monkeypatch.setattr(reminders, "_bad_seen", set())
    return path


def _entry(text, when, done=False):
    return {"text": text, "when": when, "created": "2026-01-01T00:00:00", "done": done}


@pytest.mark.parametrize("content", [b"{not json", b'{"a": 1}', b'"text"', b"\xff\xfe\x00garbage"])
def test_unreadable_file_is_backed_up_not_overwritten(store, content):
    store.write_bytes(content)
    reminders._load()
    assert reminders._reminders == [] and reminders._load_failed is True
    assert store.read_bytes() == content                    # loading alone never touches it
    reminders.add_reminder("naya", "in 5 minutes")
    backups = [p for p in store.parent.iterdir() if p.name.startswith("reminders.json.corrupt-")]
    assert len(backups) == 1 and backups[0].read_bytes() == content
    assert [r["text"] for r in json.loads(store.read_text(encoding="utf-8"))] == ["naya"]
    assert reminders._load_failed is False
    reminders.add_reminder("doosra", "in 6 minutes")        # only one backup, ever
    assert len([p for p in store.parent.iterdir() if ".corrupt-" in p.name]) == 1


def test_valid_file_loads_and_is_kept(store):
    data = [_entry("a", "2099-01-01T09:00:00")]
    store.write_text(json.dumps(data), encoding="utf-8")
    reminders._load()
    assert reminders._reminders == data and reminders._load_failed is False


def test_missing_file_is_fine(store):
    reminders._load()
    assert reminders._reminders == [] and reminders._load_failed is False


def test_save_is_atomic_and_leaves_no_tmp(store, monkeypatch):
    store.write_text(json.dumps([_entry("old", "2099-01-01T09:00:00")]), encoding="utf-8")
    reminders._load()
    before = store.read_bytes()

    def boom(*_a, **_k):
        raise OSError("disk full")

    monkeypatch.setattr(reminders.json, "dump", boom)
    msg = reminders.add_reminder("new", "in 5 minutes")
    assert "save nahi hui" in msg
    assert store.read_bytes() == before                      # old file intact
    assert sorted(p.name for p in store.parent.iterdir()) == ["reminders.json"]


def test_save_failure_on_replace_keeps_old_file(store, monkeypatch):
    store.write_text("[]", encoding="utf-8")
    real_replace = os.replace

    def fail_replace(src, dst):
        if str(dst) == str(store):
            raise PermissionError("locked")
        return real_replace(src, dst)

    monkeypatch.setattr(reminders.os, "replace", fail_replace)
    assert reminders._save() is False
    assert store.read_text(encoding="utf-8") == "[]"
    assert sorted(p.name for p in store.parent.iterdir()) == ["reminders.json"]


def test_successful_add_has_no_warning(store):
    msg = reminders.add_reminder("ok", "in 5 minutes")
    assert "save nahi hui" not in msg and "yaad dilaunga" in msg


def test_malformed_entry_does_not_block_other_reminders(store, capsys):
    now = datetime(2026, 6, 15, 10, 0)
    reminders._reminders[:] = [
        _entry("bad-when", "not a date"),
        {"text": "no when"},
        "not even a dict",
        {"when": "2026-06-15T09:00:00"},                      # due but no text
        _entry("", "2026-06-15T09:00:00"),                    # due but empty text
        _entry("due", "2026-06-15T09:59:00"),
        _entry("later", "2026-06-15T11:00:00"),
    ]
    fired = []
    assert reminders._fire_due(fired.append, now) == ["due"]
    assert reminders._fire_due(fired.append, now) == []       # fired once
    assert fired == ["due"]                                   # never on_fire("")
    out = capsys.readouterr().out
    assert out.count("kharab entry skip") == 4               # reported once each
    saved = json.loads(store.read_text(encoding="utf-8"))
    assert len(saved) == 7                                    # nothing dropped
    assert not any(isinstance(x, dict) and x.get("done") and x.get("text") != "due" for x in saved)
    assert all("_bad" not in json.dumps(x) for x in saved)    # no bookkeeping in the file
    assert [x for x in saved if isinstance(x, dict) and x.get("text") == "due"][0]["done"] is True


def test_list_survives_malformed_entries(store):
    reminders._reminders[:] = [_entry("b", "2099-01-02T09:00:00"), _entry("x", "nope"),
                               "junk", _entry("a", "2099-01-01T09:00:00")]
    out = reminders.list_reminders()
    lines = out.splitlines()[1:]
    assert "a" in lines[0] and "b" in lines[1] and "samay kharab" in lines[2]


def test_clear_counts_only_real_pending(store):
    reminders._reminders[:] = [_entry("a", "2099-01-01T09:00:00"), "junk",
                               _entry("b", "2099-01-01T09:00:00", done=True)]
    assert reminders.clear_reminders().startswith("1 ")


def test_speech_runs_outside_the_lock(store, monkeypatch):
    reminders._reminders[:] = [_entry("bolo", "2000-01-01T00:00:00")]
    seen = []

    def on_fire(text):
        got = reminders._lock.acquire(timeout=1)              # would deadlock/timeout if held
        seen.append((text, got))
        if got:
            reminders._lock.release()
        monkeypatch.setattr(reminders, "_stop", True)

    monkeypatch.setattr(reminders, "_stop", False)
    monkeypatch.setattr(reminders.time, "sleep", lambda _s: None)
    t = threading.Thread(target=reminders._check_loop, args=(on_fire,), daemon=True)
    t.start()
    t.join(5)
    assert seen == [("bolo", True)]


def test_on_fire_error_does_not_stop_the_loop(store, monkeypatch):
    reminders._reminders[:] = [_entry("one", "2000-01-01T00:00:00"), _entry("two", "2000-01-01T00:00:01")]
    fired = []

    def on_fire(text):
        fired.append(text)
        if text == "one":
            raise RuntimeError("tts down")
        monkeypatch.setattr(reminders, "_stop", True)

    monkeypatch.setattr(reminders, "_stop", False)
    monkeypatch.setattr(reminders.time, "sleep", lambda _s: None)
    reminders._check_loop(on_fire)
    assert fired == ["one", "two"]


def test_existing_backup_is_never_overwritten(store, monkeypatch):
    class _Fixed:
        class datetime(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime(2026, 6, 15, 10, 0, 0)
        timedelta = timedelta

    monkeypatch.setattr(reminders, "datetime", _Fixed)
    old_backup = store.parent / "reminders.json.corrupt-20260615-100000"
    old_backup.write_bytes(b"older")
    store.write_bytes(b"{bad")
    reminders._load()
    assert reminders._save() is True
    assert old_backup.read_bytes() == b"older"
    assert (store.parent / "reminders.json.corrupt-20260615-100000-2").read_bytes() == b"{bad"



def test_each_reminder_is_saved_done_only_after_its_announcement(store):
    """Crash after the first of two due reminders: the second is still pending on disk."""
    now = datetime(2026, 6, 15, 10, 0)
    reminders._reminders[:] = [_entry("first", "2026-06-15T09:00:00"),
                               _entry("second", "2026-06-15T09:30:00")]
    disk_at_call = []

    class Crash(BaseException):
        pass

    def on_fire(text):
        on_disk = json.loads(store.read_text(encoding="utf-8")) if store.exists() else []
        disk_at_call.append((text, [x["text"] for x in on_disk if x.get("done")]))
        if text == "second":
            raise Crash()                                  # NOVA dies mid-announcement

    with pytest.raises(Crash):
        reminders._fire_due(on_fire, now)
    assert disk_at_call == [("first", []), ("second", ["first"])]
    on_disk = json.loads(store.read_text(encoding="utf-8"))
    assert [x["text"] for x in on_disk if not x["done"]] == ["second"]
    reminders._load()                                      # restart
    again = []
    reminders._fire_due(again.append, now)
    assert again == ["second"]


def test_due_reminders_fire_oldest_first(store):
    now = datetime(2026, 6, 15, 10, 0)
    reminders._reminders[:] = [_entry("b", "2026-06-15T09:30:00"), _entry("a", "2026-06-15T08:00:00")]
    got = []
    reminders._fire_due(got.append, now)
    assert got == ["a", "b"]


def test_failed_announcement_is_not_repeated_every_15_seconds(store):
    now = datetime(2026, 6, 15, 10, 0)
    reminders._reminders[:] = [_entry("x", "2026-06-15T09:00:00")]
    calls = []

    def on_fire(text):
        calls.append(text)
        raise RuntimeError("tts down")

    reminders._fire_due(on_fire, now)
    reminders._fire_due(on_fire, now)
    assert calls == ["x"]



def test_reminders_cleared_while_speaking_are_not_announced(store):
    now = datetime(2026, 6, 15, 10, 0)
    reminders._reminders[:] = [_entry("first", "2026-06-15T09:00:00"),
                               _entry("second", "2026-06-15T09:10:00"),
                               _entry("third", "2026-06-15T09:20:00")]
    spoken = []

    def on_fire(text):
        spoken.append(text)
        if text == "first":
            reminders.clear_reminders()                # user: "saare reminders hata do"

    reminders._fire_due(on_fire, now)
    assert spoken == ["first"]
    assert json.loads(store.read_text(encoding="utf-8")) == []


def test_reminder_marked_done_elsewhere_is_not_repeated(store):
    now = datetime(2026, 6, 15, 10, 0)
    reminders._reminders[:] = [_entry("a", "2026-06-15T09:00:00"), _entry("b", "2026-06-15T09:10:00")]
    spoken = []

    def on_fire(text):
        spoken.append(text)
        reminders._reminders[1]["done"] = True

    reminders._fire_due(on_fire, now)
    assert spoken == ["a"]


def test_offset_aware_timestamps_do_not_break_the_batch(store):
    local_now = datetime(2026, 6, 15, 10, 0)
    aware_past = (local_now - timedelta(hours=1)).astimezone().isoformat()     # local, with offset
    aware_future = (local_now + timedelta(hours=1)).astimezone().isoformat()
    reminders._reminders[:] = [_entry("aware-due", aware_past), _entry("plain-due", "2026-06-15T09:30:00"),
                               _entry("aware-later", aware_future)]
    got = []
    reminders._fire_due(got.append, local_now)
    assert got == ["aware-due", "plain-due"]
    assert "aware-later" in reminders.list_reminders()


def test_utc_timestamp_is_converted_to_local():
    t = reminders._due_time({"when": "2026-06-15T09:00:00+00:00"})
    expected = datetime(2026, 6, 15, 9, 0, tzinfo=__import__("datetime").timezone.utc).astimezone().replace(tzinfo=None)
    assert t == expected and t.tzinfo is None
