"""
P1 regression: ``calendar.json`` is a LIST of events, not a mapping.

The Gmail hardening work made ``comms_agent._load_json()`` reject any top-level
JSON value that is not an object. That rule is correct for the credential and
configuration files - every one of those callers indexes the result as a
mapping - but it silently emptied the calendar, because ``calendar_add()``,
``calendar_list()`` and the delete path all load a list.

A rejected load falls back to the caller's default, so the failure was not an
exception the user would notice: the next ``calendar_add()`` would read ``[]``,
append one event and write back, destroying every existing event.

The fix is caller-specific (``expect=list``) rather than a blanket permissive
loader, so the Gmail/config protection is unchanged. These tests pin both
halves of that contract.
"""
import json
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import comms_agent


EVENT_A = {
    "title": "Dentist",
    "when": "2031-03-04T09:00:00",
    "notes": "bring card",
    "created": "2031-03-01T10:00:00",
}
EVENT_B = {
    "title": "Standup",
    "when": "2031-03-05T09:30:00",
    "notes": "",
    "created": "2031-03-01T10:05:00",
}


@pytest.fixture
def calendar(tmp_path, monkeypatch):
    """An existing calendar on disk holding two events."""
    path = tmp_path / "calendar.json"
    path.write_text(json.dumps([EVENT_A, EVENT_B]), encoding="utf-8")
    monkeypatch.setattr(comms_agent, "CALENDAR_PATH", str(path))
    return path


def test_existing_list_calendar_is_loaded_not_reset(calendar):
    """A valid list must load as a list - not silently become []."""
    events = comms_agent._load_json(str(calendar), [], expect=list)
    assert isinstance(events, list)
    assert len(events) == 2
    assert [e["title"] for e in events] == ["Dentist", "Standup"]


def test_calendar_list_shows_existing_events(calendar):
    """Listing must surface the events that are already there."""
    listing = comms_agent.calendar_list({"when": "all"})
    assert "Dentist" in listing
    assert "Standup" in listing


def test_adding_an_event_preserves_every_earlier_event(calendar):
    """
    The data-loss scenario: add on top of an existing list.

    Before the fix the old events were dropped (load returned [], append wrote
    a one-element list). Now every prior event survives, semantically intact.
    """
    before = json.loads(calendar.read_text(encoding="utf-8"))

    result = comms_agent.calendar_add(
        {"title": "Groceries", "when": "5 minute baad", "notes": "milk"})
    assert "add" in result.lower() or "ho gaya" in result.lower()

    after = json.loads(calendar.read_text(encoding="utf-8"))
    assert len(after) == len(before) + 1, "an existing event was lost"
    assert after[:len(before)] == before, "earlier events were modified"
    assert after[-1]["title"] == "Groceries"


def test_calendar_bytes_are_not_reset_when_only_listing(calendar):
    """A read-only listing must never rewrite the file."""
    before = calendar.read_bytes()
    comms_agent.calendar_list({"when": "all"})
    assert calendar.read_bytes() == before


# ---------------------------------------------------------------------------
# The Gmail/config half of the contract must be unchanged by the fix.
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("bad", ['["a", "b"]', '"just a string"', "42",
                                 "null", '{"gmail": "a@b.com"}'])
def test_config_still_rejects_non_object_top_level(tmp_path, bad):
    """
    Strict config loading must still refuse a non-object top level.

    ``{"gmail": ...}`` is an object and is therefore still ACCEPTED (it is a
    valid config); the other four are wrong-shaped and must raise, so a writer
    cannot overwrite a file it does not understand.
    """
    path = tmp_path / "comms_config.json"
    path.write_text(bad, encoding="utf-8")

    if bad.startswith("{"):
        assert isinstance(
            comms_agent._load_json(str(path), strict=True), dict)
        return

    with pytest.raises(comms_agent.ConfigUnreadable):
        comms_agent._load_json(str(path), strict=True)


def test_calendar_still_rejects_object_top_level(tmp_path):
    """The mirror case: a mapping where a list is required is also refused."""
    path = tmp_path / "calendar.json"
    path.write_text('{"events": []}', encoding="utf-8")
    with pytest.raises(comms_agent.ConfigUnreadable):
        comms_agent._load_json(str(path), [], strict=True, expect=list)
