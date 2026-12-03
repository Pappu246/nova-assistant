"""Synthetic pending-confirmation regressions; no real actions are run."""
import pytest

import brain
import policy
import rt_brain


@pytest.fixture
def harmless_pending(monkeypatch):
    calls = []
    tools = {
        "open_app": lambda args: calls.append(("open_app", dict(args))) or "synthetic result",
        "whatsapp_call": lambda args: calls.append(("whatsapp_call", dict(args))) or "synthetic result",
    }
    monkeypatch.setattr(policy, "_pending", {})
    monkeypatch.setattr(brain, "TOOLS", tools)
    monkeypatch.setattr(rt_brain, "TOOLS", tools)
    monkeypatch.setattr(brain, "think", lambda *args, **kwargs: {"mode": "chat", "reply": "synthetic"})
    monkeypatch.setattr(rt_brain, "_GROQ", False)
    return calls


def reply(path, text):
    if path == "text":
        return brain.ask_nova(text, [])
    return " ".join(value for kind, value in rt_brain.stream_reply(text, []) if kind in ("token", "done"))


@pytest.mark.parametrize("path", ["text", "stream"])
@pytest.mark.parametrize("tool,args,refusal", [
    ("open_app", {"app_name": "whatsapp"}, "whatsapp mat kholo"),
    ("open_app", {"app_name": "chrome"}, "yes no chrome"),
    ("whatsapp_call", {"contact": "Synthetic", "video": False}, "Synthetic ko call mat karo"),
    ("whatsapp_call", {"contact": "Synthetic", "video": False}, "do not call Synthetic"),
    ("whatsapp_call", {"contact": "Synthetic", "video": False}, "haan nahi"),
    ("whatsapp_call", {"contact": "Synthetic", "video": False}, "नहीं कॉल मत करो"),
])
def test_refusal_beats_yes_or_matching_action(harmless_pending, path, tool, args, refusal):
    policy.set_pending(tool, args)
    result = reply(path, refusal)
    assert harmless_pending == []
    assert policy.get_pending() is None
    assert "cancel" in result.lower()


@pytest.mark.parametrize("text", ["haan nahi", "yes no", "yes maybe", "haan later", "go ahead no"])
def test_ambiguous_answer_is_not_authorization(text):
    assert policy.is_confirmation(text) is False


@pytest.mark.parametrize("path", ["text", "stream"])
def test_repeat_with_different_call_kind_does_not_approve_old_call(harmless_pending, path):
    policy.set_pending("whatsapp_call", {"contact": "Synthetic", "video": False})
    reply(path, "Synthetic ko video call karo")
    assert harmless_pending == []
    assert policy.get_pending() is None


@pytest.mark.parametrize("path", ["text", "stream"])
@pytest.mark.parametrize("affirmation", ["haan", "हाँ"])
def test_explicit_yes_still_executes_pending_stub(harmless_pending, path, affirmation):
    policy.set_pending("open_app", {"app_name": "synthetic"})
    reply(path, affirmation)
    assert harmless_pending == [("open_app", {"app_name": "synthetic"})]
    assert policy.get_pending() is None
