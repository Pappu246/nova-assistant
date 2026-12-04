"""Boss's decision (Dec 2026): normal kaam bina confirmation, ek "haan" kaafi.

- open_app / type_text / normal UI clicks run directly;
- irreversible things still ask once (shutdown, email, call, deletions, file
  paths, Enter in typed text, Delete/Pay/Submit buttons);
- every way Whisper writes a spoken "haan" approves a pending action;
- agent plans that type and press Enter, or type into WhatsApp/terminal, are
  still refused (agent mode has no approval channel).
All tools are synthetic.
"""
import sys
import types

import pytest

import agent_loop
import brain
import policy


@pytest.fixture(autouse=True)
def isolated_pending(monkeypatch):
    monkeypatch.setattr(policy, "_pending", {})


@pytest.mark.parametrize("name", [
    "notepad", "chrome", "whatsapp", "vs code", "calculator", "steam",
    "downloads", "youtube", "",
])
def test_open_app_by_name_runs_directly(name):
    assert policy.classify("open_app", {"app_name": name}) == policy.SAFE


@pytest.mark.parametrize("name", [
    "C:\\Users\\synthetic\\x.exe", "setup.bat", "x.ps1", "ms-settings:",
    "file:///c:/x", "..\\x", "%TEMP%\\x", "\\\\server\\share", "~/x",
    "a" * 41, 123, None,
])
def test_open_app_path_like_or_odd_names_ask(name):
    assert policy.classify("open_app", {"app_name": name}) == policy.ASK


def test_open_app_non_dict_args_ask():
    assert policy.classify("open_app", "notepad") == policy.ASK


@pytest.mark.parametrize("text, expected", [
    ("hello world", policy.SAFE),
    ("Boss ki report", policy.SAFE),
    ("dir\n", policy.ASK),
    ("line1\r\nline2", policy.ASK),
    ("a\tb", policy.ASK),
])
def test_type_text_asks_only_when_it_would_press_enter_or_tab(text, expected):
    assert policy.classify("type_text", {"text": text}) == expected


@pytest.mark.parametrize("tool", [
    "shutdown_pc", "lock_pc", "send_email", "whatsapp_call",
    "calendar_delete", "clear_reminders", "forget", "ui_drag_drop",
])
def test_irreversible_actions_still_ask(tool):
    assert policy.classify(tool, {}) == policy.ASK


def test_block_patterns_still_win():
    assert policy.classify("type_text", {"text": "rm -rf /"}) == policy.BLOCK
    assert policy.classify("open_app", {"app_name": "format c:"}) == policy.BLOCK


def test_open_app_runs_on_first_command(monkeypatch):
    calls = []
    monkeypatch.setattr(brain, "TOOLS", {"open_app": lambda a: calls.append(dict(a)) or "ok"})
    monkeypatch.setattr(brain, "think", lambda *a, **k: {
        "mode": "tool", "tool": "open_app", "args": {"app_name": "notepad"}})
    brain.ask_nova("notepad kholo")
    assert calls == [{"app_name": "notepad"}]
    assert policy.get_pending() is None


# ---------------- one "haan" is enough ----------------

@pytest.mark.parametrize("reply", [
    "haan", "Haan.", "haan ji", "ji", "ji haan", "theek hai", "bilkul", "ok",
    "हाँ", "हां।", "जी हाँ", "हाँ जी", "ठीक है", "ہاں", "ہاں۔", "جی ہاں",
])
def test_spoken_yes_variants_confirm(reply):
    assert policy.is_confirmation(reply) is True


@pytest.mark.parametrize("reply", [
    "haan nahi", "nahi", "ruko", "haan whatsapp kholo", "ji nahi", "नहीं",
])
def test_refusals_and_new_commands_do_not_confirm(reply):
    assert policy.is_confirmation(reply) is False


def test_single_haan_runs_the_pending_action(monkeypatch):
    calls = []
    args = {"mode": "shutdown"}
    monkeypatch.setattr(brain, "TOOLS", {"shutdown_pc": lambda a: calls.append(dict(a)) or "ok"})
    monkeypatch.setattr(brain, "think", lambda *a, **k: {
        "mode": "tool", "tool": "shutdown_pc", "args": args})
    brain.ask_nova("pc band karo")
    assert calls == [] and policy.get_pending()["tool"] == "shutdown_pc"
    brain.ask_nova("हाँ")
    assert calls == [args] and policy.get_pending() is None


# ---------------- agent plans ----------------

def step(tool, args=None):
    return {"step": 1, "tool": tool, "args": args or {}, "description": "synthetic"}


@pytest.mark.parametrize("plan", [
    [step("open_app", {"app_name": "whatsapp"}), step("type_text", {"text": "hello"}),
     step("press_key", {"key": "enter"})],
    [step("type_text", {"text": "hello"}), step("press_key", {"key": "Return"})],
    [step("type_text", {"text": "shutdown /s\n"})],
    [step("open_app", {"app_name": "cmd"}), step("type_text", {"text": "dir"})],
    [step("focus_window", {"title": "Windows PowerShell"}), step("type_text", {"text": "x"})],
    [step("open_app", {"app_name": "telegram"}), step("ui_type_in_field",
                                                       {"window": "Telegram", "text": "x"})],
    [step("type_text", {"text": "x"}), step("ui_hotkey", {"keys": ["ctrl", "enter"]})],
])
def test_agent_plans_that_could_send_or_run_need_confirmation(plan):
    assert policy.plan_requires_confirmation(plan) is True


@pytest.mark.parametrize("plan", [
    [step("open_app", {"app_name": "whatsapp"}), step("take_screenshot")],
    [step("open_app", {"app_name": "notepad"}), step("type_text", {"text": "hello"})],
    [step("press_key", {"key": "enter"})],                       # no typing
    [step("open_app", {"app_name": "notepad"}), step("type_text", {"text": "x"}),
     step("smart_action", {"intent": "save"})],
    [],
    None,
])
def test_harmless_agent_plans_run(plan):
    assert policy.plan_requires_confirmation(plan) is False


class FakeState:
    def __init__(self):
        self.completion = None

    def __getattr__(self, name):
        return lambda *a, **k: None

    def complete_task(self, status):
        self.completion = status


@pytest.fixture
def agent(monkeypatch):
    state = FakeState()
    executed = []
    monkeypatch.setattr(agent_loop.agent_state, "get_state", lambda: state)
    monkeypatch.setattr(agent_loop, "_record_task", lambda *args: None)
    monkeypatch.setattr(agent_loop, "_execute_single_step",
                        lambda s: (executed.append(s["tool"]) or True, "ok", "ok"))
    monkeypatch.setitem(sys.modules, "tools", types.SimpleNamespace(TOOLS={}))

    def run(plan, on_step=None):
        monkeypatch.setitem(sys.modules, "planner", types.SimpleNamespace(
            create_plan=lambda goal, context=None: plan))
        return agent_loop.run_task("synthetic goal", on_step=on_step, force=True)
    return state, executed, run


def test_agent_refuses_whatsapp_typing_plan_before_any_step(agent):
    state, executed, run = agent
    result = run([step("open_app", {"app_name": "whatsapp"}),
                  step("type_text", {"text": "hello"}), step("press_key", {"key": "enter"})])
    assert executed == [] and state.completion == "blocked"
    assert "confirmation" in result.lower() and "message karo" in result


def test_agent_runs_harmless_plan_with_open_app(agent):
    state, executed, run = agent
    run([step("open_app", {"app_name": "whatsapp"}), step("take_screenshot")])
    assert executed == ["open_app", "take_screenshot"]


def test_agent_rechecks_plan_mutated_into_submit(agent):
    state, executed, run = agent
    plan = [step("open_app", {"app_name": "notepad"}), step("type_text", {"text": "x"})]

    def mutate(*_a):
        plan[1]["args"]["text"] = "x\n"
    run(plan, on_step=mutate)
    assert executed == [] and state.completion == "blocked"
