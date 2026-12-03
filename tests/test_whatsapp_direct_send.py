"""WhatsApp send/reply run DIRECTLY on one command (user decision), with safeguards.

Covered, offline with synthetic data and inert doubles only:
  * normal mode (brain.ask_nova), realtime voice mode (rt_brain.stream_reply) and
    agent mode (agent_loop.run_task) execute whatsapp_send / whatsapp_reply on the
    first command, without a pending confirmation;
  * deletions and calls still wait for an explicit "haan";
  * phone-number path presses Enter exactly once and only after the WhatsApp window
    is foreground, the chat header matches the recipient and the composer holds the
    message; "bhej diya" only after the composer empties (verified send);
  * reply never targets an implicit "last chat".
No real WhatsApp, browser, pyautogui, UIA/OCR, Groq or network is used.
"""
import sys
import types

import pytest

import agent_loop
import brain
import comms_agent
import policy
import rt_brain
import verifier
from tests.test_whatsapp_call import _install_fakes

ARGS = {"contact": "Synthetic", "message": "hello"}


@pytest.fixture(autouse=True)
def isolated_pending(monkeypatch):
    monkeypatch.setattr(policy, "_pending", {})


# ================= normal mode (brain) =================

@pytest.mark.parametrize("tool", ["whatsapp_send", "whatsapp_reply"])
def test_normal_mode_sends_on_first_command(monkeypatch, tool):
    calls = []
    monkeypatch.setattr(brain, "TOOLS", {tool: lambda a: calls.append(dict(a)) or "synthetic result"})
    monkeypatch.setattr(brain, "think", lambda *a, **k: {"mode": "tool", "tool": tool, "args": dict(ARGS)})
    brain.ask_nova("Synthetic ko hello bhejo")
    assert calls == [ARGS]
    assert policy.get_pending() is None


# ================= realtime voice mode (rt_brain) =================

class _FakeResp:
    def __init__(self, content):
        msg = types.SimpleNamespace(content=content)
        self.choices = [types.SimpleNamespace(message=msg)]


def _fake_groq(decision_json):
    class _Completions:
        def create(self, **kw):
            return _FakeResp(decision_json)

    return lambda api_key=None: types.SimpleNamespace(chat=types.SimpleNamespace(completions=_Completions()))


@pytest.fixture
def rt_env(monkeypatch):
    monkeypatch.setattr(rt_brain, "_GROQ", True)
    monkeypatch.setenv("GROQ_API_KEY", "synthetic-not-a-key")
    monkeypatch.setattr(rt_brain, "_save_mem", lambda *a: None)
    monkeypatch.setitem(sys.modules, "memory", types.SimpleNamespace(
        get_memory_context=lambda **k: "", auto_extract=lambda *a: None,
        log_conversation=lambda *a: None))
    return monkeypatch


@pytest.mark.parametrize("tool", ["whatsapp_send", "whatsapp_reply"])
def test_voice_mode_sends_on_first_command(rt_env, tool):
    calls = []
    rt_env.setitem(rt_brain.TOOLS, tool, lambda a: calls.append(dict(a)) or "synthetic result")
    rt_env.setattr(rt_brain, "Groq", _fake_groq(
        '{"mode": "tool", "tool": "%s", "args": {"contact": "Synthetic", "message": "hello"}}' % tool),
        raising=False)
    out = list(rt_brain.stream_reply("Synthetic ko hello bhejo", []))
    assert calls == [ARGS], out
    assert ("done", "synthetic result") in out
    assert policy.get_pending() is None


def test_voice_mode_deletion_still_asks(rt_env):
    calls = []
    rt_env.setitem(rt_brain.TOOLS, "clear_reminders", lambda a: calls.append(a) or "ok")
    rt_env.setattr(rt_brain, "Groq", _fake_groq(
        '{"mode": "tool", "tool": "clear_reminders", "args": {}}'), raising=False)
    list(rt_brain.stream_reply("saare reminders hatao", []))
    assert not calls and policy.get_pending()["tool"] == "clear_reminders"


# ================= agent mode (agent_loop) =================

class _FakeState:
    def __init__(self):
        self.completion = None

    def start_task(self, goal):
        pass

    def complete_task(self, status):
        self.completion = status

    def set_status(self, status):
        pass

    def set_step(self, step):
        pass

    def record_action(self, action):
        pass

    def record_tool_result(self, result):
        pass

    def increment_retry(self):
        pass


@pytest.fixture
def agent_env(monkeypatch):
    state = _FakeState()
    executed = []
    monkeypatch.setattr(agent_loop.agent_state, "get_state", lambda: state)
    monkeypatch.setattr(agent_loop, "_record_task", lambda *a: None)
    monkeypatch.setattr(agent_loop, "_execute_single_step",
                        lambda step: (executed.append((step["tool"], dict(step["args"]))) or True,
                                      "synthetic result", "ok"))
    monkeypatch.setitem(sys.modules, "tools", types.SimpleNamespace(TOOLS={}))

    def set_plan(plan):
        plans = iter([plan, []])
        monkeypatch.setitem(sys.modules, "planner", types.SimpleNamespace(
            create_plan=lambda goal, context=None: next(plans)))
    return state, executed, set_plan


def _step(n, tool, args):
    return {"step": n, "tool": tool, "args": dict(args), "description": "synthetic"}


def test_agent_mode_runs_send_and_reply_without_confirmation(agent_env):
    state, executed, set_plan = agent_env
    set_plan([_step(1, "whatsapp_send", ARGS), _step(2, "whatsapp_reply", ARGS)])
    result = agent_loop.run_task("Synthetic ko hello bhejo aur reply karo", force=True)
    assert executed == [("whatsapp_send", ARGS), ("whatsapp_reply", ARGS)], result
    assert state.completion != "blocked"
    assert "confirmation" not in str(result).lower()
    assert policy.get_pending() is None


@pytest.mark.parametrize("tool", ["calendar_delete", "clear_reminders", "forget", "whatsapp_call"])
def test_agent_mode_still_blocks_deletions_and_calls(agent_env, tool):
    state, executed, set_plan = agent_env
    set_plan([_step(1, "whatsapp_send", ARGS), _step(2, tool, {"title": "synthetic"})])
    result = agent_loop.run_task("synthetic goal", force=True)
    assert executed == []  # whole plan blocked before any step runs
    assert state.completion == "blocked"
    assert "confirmation" in str(result).lower()


# ================= phone-number path: verified direct send =================

@pytest.fixture
def phone_env(monkeypatch):
    """Fake WhatsApp model; opening the phone URL opens that chat with a prefilled draft."""
    log = _install_fakes(monkeypatch)
    log.opened = []
    log.open_header = "Synthetic"     # chat the URL actually opens
    log.prefill = True                # URL text lands in the composer
    monkeypatch.setattr(comms_agent, "_resolve_contact", lambda target: ("9999999999", None))

    def fake_open(url):
        log.opened.append(url)
        log.header = log.open_header
        log.focus, log.selected = "composer", False
        if log.prefill:
            log.composer = "hello"
        return True
    monkeypatch.setattr(comms_agent.webbrowser, "open", fake_open)
    return log


def _enters(log):
    return [e for e in log if e == ("press", "enter")]


@pytest.mark.parametrize("tool", ["whatsapp_send", "whatsapp_reply"])
def test_phone_path_sends_directly_after_verification(phone_env, tool):
    log = phone_env
    result = getattr(comms_agent, tool)(dict(ARGS))
    assert len(log.opened) == 1 and log.opened[0].startswith("whatsapp://send?phone=919999999999")
    assert log.sent == [("Synthetic", "hello")]
    assert len(_enters(log)) == 1
    assert "bhej diya" in result and "verify ho gaya" in result
    assert verifier.verify({"tool": tool}, result, use_llm=False)[0] is True


def test_phone_path_header_may_show_the_number(phone_env):
    log = phone_env
    log.open_header = "+91 99999 99999"
    result = comms_agent.whatsapp_send({"contact": "9999999999", "message": "hello"})
    assert log.sent == [("+91 99999 99999", "hello")] and "bhej diya" in result


def test_phone_path_wrong_chat_never_presses_enter(phone_env):
    log = phone_env
    log.open_header = "Someone Else"
    result = comms_agent.whatsapp_send(dict(ARGS))
    assert log.sent == [] and not _enters(log)
    assert "bhej diya" not in result and "fail" in result.lower()
    assert verifier.verify({"tool": "whatsapp_send"}, result, use_llm=False)[0] is False


def test_phone_path_unreadable_header_never_presses_enter(phone_env):
    log = phone_env
    log.header_readable = False
    result = comms_agent.whatsapp_send(dict(ARGS))
    assert log.sent == [] and not _enters(log) and "bhej diya" not in result


def test_phone_path_missing_draft_never_presses_enter(phone_env):
    log = phone_env
    log.prefill = False
    result = comms_agent.whatsapp_send(dict(ARGS))
    assert log.sent == [] and not _enters(log)
    assert "bhej diya" not in result and "fail" in result.lower()


def test_phone_path_unreadable_composer_never_presses_enter(phone_env):
    log = phone_env
    log.composer_readable = False
    result = comms_agent.whatsapp_send(dict(ARGS))
    assert log.sent == [] and not _enters(log) and "bhej diya" not in result


def test_phone_path_background_window_never_presses_enter(phone_env, monkeypatch):
    log = phone_env
    monkeypatch.setattr(comms_agent, "_wa_foreground_info", lambda: (1, "Some Other App"))
    result = comms_agent.whatsapp_send(dict(ARGS))
    assert log.sent == [] and not _enters(log) and "bhej diya" not in result


def test_phone_path_focus_lost_right_before_enter_never_presses(phone_env, monkeypatch):
    log = phone_env
    calls = []

    def allowed(operation, window=None):
        calls.append(operation)
        return operation != "phone send enter"   # focus stolen after verification
    monkeypatch.setattr(comms_agent, "_wa_screen_click_allowed", allowed)
    result = comms_agent.whatsapp_send(dict(ARGS))
    assert calls == ["phone send", "phone send enter"]
    assert log.sent == [] and not _enters(log) and "bhej diya" not in result


def test_phone_path_waits_for_slow_chat_switch(phone_env, monkeypatch):
    """Desktop app abhi purani chat dikha raha hai; kuch checks ke baad switch hota hai."""
    log = phone_env
    real_check = log.header_check
    seen = []

    def slow_switch(target, window=None):
        seen.append(target)
        if len(seen) <= 6:          # first 3 attempts x 2 candidates: old chat
            return False, "header='Ravi'"
        return real_check(target, window)
    monkeypatch.setattr(comms_agent, "_wa_chat_header_check", slow_switch)
    result = comms_agent.whatsapp_send(dict(ARGS))
    assert log.sent == [("Synthetic", "hello")] and "bhej diya" in result


def test_phone_path_unverified_send_is_reported_honestly(phone_env):
    log = phone_env
    log.send_clears = False
    result = comms_agent.whatsapp_send(dict(ARGS))
    assert len(_enters(log)) == 1
    assert "bhej diya" not in result and "send verify nahi hua" in result
    assert verifier.verify({"tool": "whatsapp_send"}, result, use_llm=False)[0] is False


def test_phone_path_explicit_auto_send_false_only_opens_draft(phone_env):
    log = phone_env
    result = comms_agent.whatsapp_send({**ARGS, "auto_send": False})
    assert log.sent == [] and not _enters(log)
    assert "bhej diya" not in result and "Enter tum daba do" in result
    assert verifier.verify({"tool": "whatsapp_send"}, result, use_llm=False)[0] is False


def test_phone_path_browser_failure_is_honest(phone_env, monkeypatch):
    monkeypatch.setattr(comms_agent.webbrowser, "open", lambda url: False)
    result = comms_agent.whatsapp_send(dict(ARGS))
    assert "bhej diya" not in result and "nahi bheja" in result


@pytest.mark.parametrize("args", [{"message": "hello"}, {"contact": "", "message": "hello"}, None, "x"])
def test_reply_without_explicit_recipient_never_touches_whatsapp(phone_env, args):
    log = phone_env
    result = comms_agent.whatsapp_reply(args)
    assert log.opened == [] and len(log) == 0
    assert "fail" in result.lower() and "nahi bheja" in result.lower()
