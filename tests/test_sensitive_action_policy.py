"""Policy checks for synthetic sensitive operations; no external effects."""
import pytest

import brain
import policy


@pytest.fixture(autouse=True)
def isolated_pending(monkeypatch):
    monkeypatch.setattr(policy, "_pending", {})


@pytest.mark.parametrize("tool", [
    "calendar_delete", "clear_reminders",
    "forget", "ui_type_in_field", "ui_set_text", "ui_press_key", "ui_hotkey",
    "ui_click_element", "ui_double_click_element", "ui_right_click_element",
    "ui_menu_click", "ui_select_dropdown", "ui_check_checkbox", "ui_drag_drop",
    "ui_unknown_action",
])
def test_sensitive_and_unknown_ui_tools_require_confirmation(tool):
    assert policy.classify(tool) == policy.ASK


def test_ending_call_remains_safe():
    assert policy.classify("whatsapp_call_end") == policy.SAFE


@pytest.mark.parametrize("tool", ["whatsapp_send", "whatsapp_reply"])
def test_whatsapp_message_tools_are_direct_one_command(tool):
    # User decision: WhatsApp send/reply run on a single command, no confirmation.
    assert policy.classify(tool) == policy.SAFE
    assert policy.requires_confirmation(tool, {"contact": "Synthetic", "message": "hello"}) is False


@pytest.mark.parametrize("tool", ["calendar_delete", "clear_reminders", "forget", "whatsapp_call"])
def test_deletions_and_calls_still_require_confirmation(tool):
    assert policy.requires_confirmation(tool, {}) is True


def test_calendar_delete_warns_all_matching_events():
    msg = policy.make_confirmation_message("calendar_delete", {"title": "synthetic"})
    assert "saare" in msg and "synthetic" in msg


@pytest.mark.parametrize("tool", ["whatsapp_send", "whatsapp_reply"])
def test_direct_message_runs_on_first_command_without_pending(monkeypatch, tool):
    calls = []
    args = {"contact": "Synthetic", "message": "hello"}
    monkeypatch.setattr(brain, "TOOLS", {tool: lambda value: calls.append(dict(value)) or "synthetic result"})
    monkeypatch.setattr(brain, "think", lambda *a, **k: {"mode": "tool", "tool": tool, "args": args})
    brain.ask_nova("synthetic request")
    assert calls == [args]
    assert policy.get_pending() is None


def test_calendar_delete_still_waits_for_yes(monkeypatch):
    calls = []
    args = {"title": "synthetic"}
    monkeypatch.setattr(brain, "TOOLS", {"calendar_delete": lambda value: calls.append(dict(value)) or "ok"})
    monkeypatch.setattr(brain, "think", lambda *a, **k: {"mode": "tool", "tool": "calendar_delete", "args": args})
    brain.ask_nova("synthetic request")
    assert not calls and policy.get_pending()["tool"] == "calendar_delete"
    brain.ask_nova("haan")
    assert calls == [args]
    assert policy.get_pending() is None
