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
def test_explicit_recipient_delegates_to_direct_send(monkeypatch, key):
    calls = []
    monkeypatch.setattr(comms_agent, "whatsapp_send", lambda a: calls.append(dict(a)) or "synthetic result")
    args = {key: " Synthetic ", "message": " hello "}
    original = dict(args)
    assert comms_agent.whatsapp_reply(args) == "synthetic result"
    # No auto_send override: whatsapp_send defaults to a direct (verified) send.
    assert calls == [{"contact": "Synthetic", "message": "hello"}]
    assert comms_agent._wa_send_auto_name(calls[0]) is True
    assert args == original


@pytest.mark.parametrize("requested_auto", [True, False, "no"])
def test_reply_passes_explicit_auto_send_through(monkeypatch, requested_auto):
    calls = []
    monkeypatch.setattr(comms_agent, "whatsapp_send", lambda a: calls.append(dict(a)) or "synthetic result")
    comms_agent.whatsapp_reply({"contact": "Synthetic", "message": "hello", "auto_send": requested_auto})
    assert calls == [{"contact": "Synthetic", "message": "hello", "auto_send": requested_auto}]


@pytest.mark.parametrize("tool", ["whatsapp_send", "whatsapp_reply"])
@pytest.mark.parametrize("text", [
    "WhatsApp reply bhej diya",
    "WhatsApp me Synthetic ki chat draft ke saath kholi. Enter tum daba do, main nahi bheja.",
    "WhatsApp khola: Synthetic, message ready",
])
def test_success_keywords_without_verified_send_never_verify(tool, text):
    ok, reason = verifier.verify({"tool": tool}, text, use_llm=False)
    assert ok is False and "not verified" in reason.lower()


def test_phone_send_never_starts_delayed_blind_enter_thread(monkeypatch):
    monkeypatch.setattr(comms_agent, "_wa_resolve_phone_exact",
                        lambda target: (comms_agent.WA_PHONE_OK, "919999999999"))
    monkeypatch.setattr(comms_agent.webbrowser, "open", lambda url: True)
    monkeypatch.setattr(comms_agent, "_wa_send_by_phone_verified",
                        lambda *a, **k: (False, "synthetic block; Enter nahi dabaya"))

    def forbidden_thread(*args, **kwargs):
        raise AssertionError("the old blind 4-second Enter thread must not return")
    monkeypatch.setattr(comms_agent.threading, "Thread", forbidden_thread)
    result = comms_agent.whatsapp_send({"contact": "Synthetic", "message": "hello"})
    assert "bhej diya" not in result and "fail" in result.lower()
    assert verifier.verify({"tool": "whatsapp_send"}, result, use_llm=False)[0] is False
