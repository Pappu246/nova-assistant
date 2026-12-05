"""Agent approval guard regressions; all tools and planners are synthetic."""
import sys
import types

import pytest

import agent_loop
import policy


class FakeState:
    def __init__(self):
        self.completion = None
        self.actions = []

    def start_task(self, goal):
        pass

    def complete_task(self, status):
        self.completion = status

    def set_status(self, status):
        pass

    def set_step(self, step):
        pass

    def record_action(self, action):
        self.actions.append(action)

    def record_tool_result(self, result):
        pass

    def increment_retry(self):
        pass


@pytest.fixture
def isolated_agent(monkeypatch):
    state = FakeState()
    executed = []
    monkeypatch.setattr(agent_loop.agent_state, "get_state", lambda: state)
    monkeypatch.setattr(policy, "_pending", {})
    monkeypatch.setattr(agent_loop, "_record_task", lambda *args: None)
    monkeypatch.setattr(agent_loop, "_execute_single_step",
                        lambda step: (executed.append(step["tool"]) or True, "ok", "ok"))
    monkeypatch.setitem(sys.modules, "tools", types.SimpleNamespace(TOOLS={}))
    return state, executed


def set_plans(monkeypatch, plans):
    plans = iter(plans)
    monkeypatch.setitem(sys.modules, "planner", types.SimpleNamespace(
        create_plan=lambda goal, context=None: next(plans)))


def step(tool, args=None):
    return {"step": 1, "tool": tool, "args": args or {}, "description": "synthetic"}


@pytest.mark.parametrize("tool,args", [
    ("send_email", {"to": "synthetic@example.invalid"}),
    ("shutdown_pc", {}),
    ("lock_pc", {}),
    ("clear_reminders", {}),
    ("open_app", {"app_name": "C:\\synthetic\\x.exe"}),
    ("type_text", {"text": "synthetic\n"}),
    ("unknown_tool", {}),
])
def test_confirmation_required_anywhere_blocks_whole_plan(isolated_agent, monkeypatch, tool, args):
    state, executed = isolated_agent
    plan = [step("get_time"), step(tool, args)]
    callbacks = []
    set_plans(monkeypatch, [plan])
    result = agent_loop.run_task("synthetic goal", on_step=lambda *a: callbacks.append(a), force=True)
    assert executed == []
    assert callbacks == []
    assert state.completion == "blocked"
    assert "confirmation" in result.lower()
    assert policy.get_pending() is None


def test_call_guard_preserves_explanation(isolated_agent, monkeypatch):
    state, executed = isolated_agent
    set_plans(monkeypatch, [[step("whatsapp_call", {"contact": "Synthetic"})]])
    result = agent_loop.run_task("synthetic goal", force=True)
    assert executed == [] and state.completion == "blocked"
    assert "confirmation" in result.lower() and "haan" in result.lower()


def test_policy_block_does_not_run_or_replan(isolated_agent, monkeypatch):
    state, executed = isolated_agent
    set_plans(monkeypatch, [[step("type_text", {"text": "rm -rf /"})]])
    result = agent_loop.run_task("synthetic goal", force=True)
    assert executed == [] and state.completion == "blocked"
    assert "blocked" in result.lower()


def test_safe_plan_still_executes(isolated_agent, monkeypatch):
    state, executed = isolated_agent
    set_plans(monkeypatch, [[step("get_time")]])
    result = agent_loop.run_task("synthetic goal", force=True)
    assert executed == ["get_time"] and state.completion == "done"
    assert "kaam ho gaya" in result.lower()


def test_replan_with_ask_is_blocked_before_new_plan_executes(isolated_agent, monkeypatch):
    state, executed = isolated_agent
    def fail(step):
        executed.append(step["tool"])
        return False, None, "synthetic failure"
    monkeypatch.setattr(agent_loop, "_execute_single_step", fail)
    set_plans(monkeypatch, [[step("get_time")], [step("get_weather"), step("send_email")]])
    agent_loop.run_task("synthetic goal", force=True)
    assert executed == ["get_time"]
    assert state.completion == "blocked"


def test_step_mutated_in_callback_is_rechecked(isolated_agent, monkeypatch):
    state, executed = isolated_agent
    plan = [step("get_time")]
    set_plans(monkeypatch, [plan])
    def mutate(*args):
        plan[0]["tool"] = "send_email"
    agent_loop.run_task("synthetic goal", on_step=mutate, force=True)
    assert executed == [] and state.completion == "blocked"
