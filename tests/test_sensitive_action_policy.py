"""Policy checks for synthetic sensitive operations; no external effects."""
import pytest

import brain
import policy


@pytest.fixture(autouse=True)
def isolated_pending(monkeypatch):
    monkeypatch.setattr(policy, "_pending", {})


@pytest.mark.parametrize("tool", [
    "whatsapp_send", "whatsapp_reply", "calendar_delete", "clear_reminders",
    "forget", "ui_type_in_field", "ui_set_text", "ui_press_key", "ui_hotkey",
    "ui_click_element", "ui_double_click_element", "ui_right_click_element",
    "ui_menu_click", "ui_select_dropdown", "ui_check_checkbox", "ui_drag_drop",
    "ui_unknown_action",
])
def test_sensitive_and_unknown_ui_tools_require_confirmation(tool):
    assert policy.classify(tool) == policy.ASK


def test_ending_call_remains_safe():
    assert policy.classify("whatsapp_call_end") == policy.SAFE


def test_whatsapp_preview_identifies_target_and_message():
    msg = policy.make_confirmation_message("whatsapp_send", {
        "contact": "Synthetic", "message": "synthetic message",
    })
    assert "Synthetic" in msg and "synthetic message" in msg


def test_reply_requires_recipient_and_confirms_manual_draft():
    missing = policy.make_confirmation_message("whatsapp_reply", {"message": "synthetic"})
    assert "recipient missing" in missing
    msg = policy.make_confirmation_message("whatsapp_reply", {
        "contact": "Synthetic", "message": "hello",
    })
    assert "Synthetic" in msg and "hello" in msg and "khud" in msg


def test_calendar_delete_warns_all_matching_events():
    msg = policy.make_confirmation_message("calendar_delete", {"title": "synthetic"})
    assert "saare" in msg and "synthetic" in msg


def test_direct_message_requires_yes_before_synthetic_send(monkeypatch):
    calls = []
    args = {"contact": "Synthetic", "message": "hello"}
    monkeypatch.setattr(brain, "TOOLS", {"whatsapp_send": lambda value: calls.append(dict(value)) or "ok"})
    monkeypatch.setattr(brain, "think", lambda *a, **k: {"mode": "tool", "tool": "whatsapp_send", "args": args})
    prompt = brain.ask_nova("synthetic request")
    assert not calls and "Synthetic" in prompt and "hello" in prompt
    assert policy.get_pending()["tool"] == "whatsapp_send"
    brain.ask_nova("haan")
    assert calls == [args]
    assert policy.get_pending() is None
