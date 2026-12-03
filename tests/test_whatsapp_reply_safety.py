"""Reply safety tests with synthetic arguments and inert doubles only."""
import sys
import types

import pytest

import comms_agent
import verifier


@pytest.mark.parametrize("args", [
    {}, {"message": "synthetic"}, {"contact": " ", "message": "synthetic"},
    {"contact": "Synthetic"}, None, "invalid",
])
def test_missing_recipient_or_message_has_no_side_effects(monkeypatch, args):
    calls = []
    monkeypatch.setattr(comms_agent, "whatsapp_send", lambda a: calls.append("send"))
    monkeypatch.setattr(comms_agent.webbrowser, "open", lambda *a: calls.append("browser"))
    monkeypatch.setattr(comms_agent.time, "sleep", lambda *a: calls.append("sleep"))
    fake_gui = types.SimpleNamespace(
        hotkey=lambda *a: calls.append("hotkey"),
        press=lambda *a: calls.append("press"),
        write=lambda *a, **k: calls.append("write"),
    )
    monkeypatch.setitem(sys.modules, "pyautogui", fake_gui)
    monkeypatch.setitem(sys.modules, "pyperclip", types.SimpleNamespace(copy=lambda *a: calls.append("copy")))
    result = comms_agent.whatsapp_reply(args)
    assert not calls
    assert "fail" in result.lower()
    assert verifier.verify({"tool": "whatsapp_reply"}, result, use_llm=False)[0] is False


@pytest.mark.parametrize("key", ["contact", "phone", "to"])
@pytest.mark.parametrize("requested_auto", [True, False, "yes"])
def test_explicit_recipient_delegates_only_manual_draft(monkeypatch, key, requested_auto):
    calls = []
    monkeypatch.setattr(comms_agent, "whatsapp_send", lambda a: calls.append(dict(a)) or "synthetic draft")
    args = {key: " Synthetic ", "message": " hello ", "auto_send": requested_auto}
    original = dict(args)
    assert comms_agent.whatsapp_reply(args) == "synthetic draft"
    assert calls == [{"contact": "Synthetic", "message": "hello", "auto_send": False}]
    assert args == original


def test_draft_cannot_be_verified_as_sent_even_with_success_keywords():
    ok, reason = verifier.verify(
        {"tool": "whatsapp_reply"}, "WhatsApp reply bhej diya", use_llm=False,
    )
    assert ok is False and "manual" in reason.lower()


@pytest.mark.parametrize("auto", [True, False, "yes"])
def test_phone_send_never_starts_delayed_auto_enter(monkeypatch, auto):
    opened = []
    monkeypatch.setattr(comms_agent, "_resolve_contact", lambda target: ("9999999999", None))
    monkeypatch.setattr(comms_agent.webbrowser, "open", lambda url: opened.append(url) or True)
    def forbidden_thread(*args, **kwargs):
        raise AssertionError("phone-path auto-send must not start")
    monkeypatch.setattr(comms_agent.threading, "Thread", forbidden_thread)
    result = comms_agent.whatsapp_send({"contact": "Synthetic", "message": "hello", "auto_send": auto})
    assert len(opened) == 1
    assert "khud send" in result and "proof nahi" in result
    ok, reason = verifier.verify({"tool": "whatsapp_send"}, result, use_llm=False)
    assert ok is False and "delivery" in reason.lower()
