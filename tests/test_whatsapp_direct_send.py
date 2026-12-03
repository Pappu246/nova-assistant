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
_REAL_RESOLVER = comms_agent._wa_resolve_phone_exact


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

BOUND = object()   # UIA wrapper of the very window that is foreground-checked and gets Enter
OTHER = object()   # some other WhatsApp window


@pytest.fixture
def phone_env(monkeypatch):
    """Fake WhatsApp model; opening the phone URL opens that chat with a prefilled draft.

    Header and composer readers answer ONLY for the bound window: a check made on
    any other window (or none) sees nothing, so the tests also prove the binding.
    """
    log = _install_fakes(monkeypatch)
    log.opened = []
    log.open_header = "Synthetic"     # chat the URL actually opens
    log.prefill = True                # URL text lands in the composer
    log.bound = BOUND                 # what _wa_uia_window_for() finds
    log.header_windows = []
    monkeypatch.setattr(comms_agent, "_wa_resolve_phone_exact",
                        lambda target: (comms_agent.WA_PHONE_OK, "919999999999"))
    monkeypatch.setattr(comms_agent, "_wa_uia_window_for", lambda gw_window: log.bound)

    def bound_header(target, window=None, gw_window=None):
        log.header_windows.append(window)
        if window is not BOUND:
            return False, "not the bound window"
        return log.header_check(target)

    def bound_composer(window):
        return log.composer_text() if window is BOUND else None
    monkeypatch.setattr(comms_agent, "_wa_chat_header_check", bound_header)
    monkeypatch.setattr(comms_agent, "_wa_composer_text_in", bound_composer)
    # Unbound (global "best WhatsApp window") readers see nothing on this path.
    monkeypatch.setattr(comms_agent, "_wa_composer_text", lambda: None)
    monkeypatch.setattr(comms_agent, "_wa_uia_window", lambda: OTHER)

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
    # Honest: a cleared composer means WhatsApp took the message, not delivery.
    assert "Delivery tick check nahi kiya" in result
    assert log.header_windows and all(w is BOUND for w in log.header_windows)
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


def _prefill_as(log, monkeypatch, text):
    """The URL opens the chat, but the composer ends up holding `text`."""
    def fake_open(url):
        log.opened.append(url)
        log.header = log.open_header
        log.focus, log.selected = "composer", False
        log.composer = text
        return True
    monkeypatch.setattr(comms_agent.webbrowser, "open", fake_open)


@pytest.mark.parametrize("composer", [
    "purana draft hello",    # old unsent draft kept in front of the pre-filled text
    "hello purana draft",
    "hello hello",
])
def test_phone_path_old_draft_around_message_never_presses_enter(phone_env, monkeypatch, composer):
    log = phone_env
    _prefill_as(log, monkeypatch, composer)
    result = comms_agent.whatsapp_send(dict(ARGS))
    assert log.sent == [] and not _enters(log), (composer, list(log))
    assert "bhej diya" not in result and "fail" in result.lower()
    assert log.composer == composer, "the user's draft stays untouched"


def test_phone_path_exact_match_ignores_only_case_and_spacing(phone_env, monkeypatch):
    log = phone_env
    _prefill_as(log, monkeypatch, "  HELLO \u200e")
    result = comms_agent.whatsapp_send(dict(ARGS))
    assert len(_enters(log)) == 1 and "bhej diya" in result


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
    real_check = comms_agent._wa_chat_header_check   # the bound fake
    seen = []

    def slow_switch(target, window=None, gw_window=None):
        seen.append(target)
        if len(seen) <= 6:          # first 3 attempts x 2 candidates: old chat
            return False, "header='Ravi'"
        return real_check(target, window=window, gw_window=gw_window)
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


# ================= window binding (Codex P2) =================

def test_phone_path_unbindable_window_never_presses_enter(phone_env):
    log = phone_env
    log.bound = None
    result = comms_agent.whatsapp_send(dict(ARGS))
    assert log.sent == [] and not _enters(log)
    assert "bhej diya" not in result and "fail" in result.lower()
    assert "window bind" in result          # fails closed at the binding step itself
    assert log.header_windows == []         # no header check on an unbound window


def test_phone_path_checks_on_another_window_never_authorise_enter(phone_env):
    """Header/composer of a different WhatsApp window must not authorise Enter in ours."""
    log = phone_env
    log.bound = OTHER
    result = comms_agent.whatsapp_send(dict(ARGS))
    assert log.sent == [] and not _enters(log) and "bhej diya" not in result
    assert log.header_windows and all(w is OTHER for w in log.header_windows)


def test_uia_window_for_matches_exact_hwnd(monkeypatch):
    from contextlib import nullcontext
    monkeypatch.setattr(comms_agent, "_wa_physical_pixels", lambda op: nullcontext(True))
    gw_win = types.SimpleNamespace(_hWnd=197)
    other = types.SimpleNamespace(handle=555)
    mine = types.SimpleNamespace(handle=197)
    monkeypatch.setattr(comms_agent, "_wa_uia_window_candidates",
                        lambda dump=False, backend="uia": [(9, "WhatsApp", None, other),
                                                          (1, "WhatsApp", None, mine)])
    assert comms_agent._wa_uia_window_for(gw_win) is mine
    monkeypatch.setattr(comms_agent, "_wa_uia_window_candidates",
                        lambda dump=False, backend="uia": [(9, "WhatsApp", None, other)])
    assert comms_agent._wa_uia_window_for(gw_win) is None
    assert comms_agent._wa_uia_window_for(types.SimpleNamespace()) is None   # no HWND


# ================= exact contact resolution (Codex P1) =================

OK, NONE = comms_agent.WA_PHONE_OK, comms_agent.WA_PHONE_NONE
AMBIGUOUS, INVALID = comms_agent.WA_PHONE_AMBIGUOUS, comms_agent.WA_PHONE_INVALID
LEGACY = comms_agent.WA_PHONE_LEGACY


@pytest.fixture
def contacts(monkeypatch):
    book = {}
    monkeypatch.setattr(comms_agent, "_load_json", lambda path: book)
    facts = {}
    monkeypatch.setitem(sys.modules, "memory", types.SimpleNamespace(get_fact=lambda k: facts.get(k)))
    return book, facts


def test_substring_contact_never_supplies_a_number(contacts):
    book, _ = contacts
    book["Samir"] = {"phone": "9000000001"}
    assert comms_agent._wa_resolve_phone_exact("Sam") == (NONE, "")


def test_exact_contact_name_supplies_its_number(contacts):
    book, _ = contacts
    book["Samir"] = {"phone": "+919000000001"}
    book["sam "] = {"phone": "+91 90000 00002"}
    assert comms_agent._wa_resolve_phone_exact("Sam") == (OK, "919000000002")
    assert comms_agent._wa_resolve_phone_exact("  SAMIR ") == (OK, "919000000001")


def test_conflicting_exact_entries_fail_closed(contacts):
    book, _ = contacts
    book["Sam"] = {"phone": "+919000000001"}
    book["sam"] = {"phone": "+919000000002"}
    assert comms_agent._wa_resolve_phone_exact("Sam") == (AMBIGUOUS, "")
    book["sam"] = {"phone": "+91 9000000001"}   # same number twice is not ambiguous
    assert comms_agent._wa_resolve_phone_exact("Sam") == (OK, "919000000001")


def test_conflicting_exact_entries_never_fall_back_to_name_search(contacts, monkeypatch):
    book, _ = contacts
    book["Sam"] = {"phone": "+919000000001"}
    book["sam"] = {"phone": "+14155552671"}
    monkeypatch.setattr(comms_agent, "_wa_send_by_name",
                        lambda *a, **k: pytest.fail("ambiguous contact must not use name search"))
    monkeypatch.setattr(comms_agent.webbrowser, "open",
                        lambda url: pytest.fail("ambiguous contact must not open any chat"))
    result = comms_agent.whatsapp_send({"contact": "Sam", "message": "hello"})
    assert "bhej diya" not in result and "fail" in result.lower() and "nahi bheja" in result
    assert verifier.verify({"tool": "whatsapp_send"}, result, use_llm=False)[0] is False


# ---- legacy entries: old save_contact kept only the LAST 10 digits (Codex round 4) ----

def test_legacy_bare_ten_digit_entry_is_never_used_as_a_number(contacts):
    book, _ = contacts
    book["Alex"] = {"phone": "4155552671"}   # may be a truncated +1 415 555 2671
    assert comms_agent._wa_resolve_phone_exact("Alex") == (LEGACY, "")


def test_legacy_entry_next_to_a_trusted_number(contacts):
    book, _ = contacts
    book["Alex"] = {"phone": "4155552671"}
    book["alex"] = {"phone": "+1 415 555 2671"}   # same last 10 digits -> trusted one wins
    assert comms_agent._wa_resolve_phone_exact("Alex") == (OK, "14155552671")
    book["alex"] = {"phone": "+1 650 555 0000"}   # a different number -> ambiguous
    assert comms_agent._wa_resolve_phone_exact("Alex") == (AMBIGUOUS, "")


def test_legacy_contact_never_opens_a_phone_url_and_says_resave(contacts, monkeypatch):
    book, _ = contacts
    book["Alex"] = {"phone": "4155552671"}
    monkeypatch.setattr(comms_agent.webbrowser, "open",
                        lambda url: pytest.fail("legacy number must not open a phone chat: " + url))
    names = []
    monkeypatch.setattr(comms_agent, "_wa_send_by_name",
                        lambda name, message, auto=True: names.append(name)
                        or (False, "search me 'Alex' ka ek hi (unique) chat verify nahi hua, "
                                   "Enter nahi dabaya"))
    result = comms_agent.whatsapp_send({"contact": "Alex", "message": "hello"})
    assert names == ["Alex"], "verified name path is the only route"
    assert "fail" in result.lower() and "dobara save karo" in result and "country code" in result
    assert verifier.verify({"tool": "whatsapp_send"}, result, use_llm=False)[0] is False


def test_legacy_contact_can_still_send_via_the_verified_name_path(contacts, monkeypatch):
    book, _ = contacts
    book["Alex"] = {"phone": "4155552671"}
    monkeypatch.setattr(comms_agent.webbrowser, "open", lambda url: pytest.fail(url))
    monkeypatch.setattr(comms_agent, "_wa_send_by_name",
                        lambda name, message, auto=True: (True, "desktop"))
    result = comms_agent.whatsapp_send({"contact": "Alex", "message": "hello"})
    assert "bhej diya" in result


# ---- save_contact keeps the country code ----

@pytest.fixture
def contact_file(tmp_path, monkeypatch):
    path = tmp_path / "contacts.json"
    monkeypatch.setattr(comms_agent, "CONTACTS_PATH", str(path))
    return path


def _saved(path, name):
    import json
    return json.loads(path.read_text(encoding="utf-8"))[name]["phone"]


@pytest.mark.parametrize("spoken,stored", [
    ("9876543210", "+919876543210"),
    ("98765 43210", "+919876543210"),
    ("09876543210", "+919876543210"),
    ("+91 98765 43210", "+919876543210"),
    ("+1 415-555-2671", "+14155552671"),
    ("001 415 555 2671", "+14155552671"),
    ("+44 20 7946 0958", "+442079460958"),
    ("nine eight seven six five four three two one zero", "+919876543210"),
    ("plus one four one five five five five two six seven one", "+14155552671"),
])
def test_save_contact_stores_the_full_international_number(contact_file, spoken, stored):
    r = comms_agent.save_contact({"name": "Synthetic", "phone": spoken})
    assert "save ho gaya" in r and _saved(contact_file, "Synthetic") == stored
    full = stored[1:]
    assert comms_agent._wa_resolve_phone_exact("Synthetic") == (OK, full)


@pytest.mark.parametrize("spoken", [
    "14155552671",          # 11 digits, no '+': country unknown
    "4155552671 9",
    "+0 415 555 2671",
])
def test_save_contact_refuses_numbers_it_would_have_to_guess(contact_file, spoken):
    r = comms_agent.save_contact({"name": "Synthetic", "phone": spoken})
    assert "save ho gaya" not in r and "save nahi kiya" in r, r
    assert not contact_file.exists(), "nothing written for an unsafe number"


def test_save_contact_number_given_in_another_field(contact_file):
    r = comms_agent.save_contact({"name": "Synthetic", "phone": "number", "note": "+1 415 555 2671"})
    assert "save ho gaya" in r and _saved(contact_file, "Synthetic") == "+14155552671"


@pytest.mark.parametrize("text,expected", [
    ("+91 99999 99999", "919999999999"),
    ("9999999999", "919999999999"),
    ("09999999999", "919999999999"),
    ("919999999999", "919999999999"),
    ("+1 415-555-2671", "14155552671"),
    ("001 415 555 2671", "14155552671"),
    ("+44 20 7946 0958", "442079460958"),
    ("plus one four one five five five five two six seven one", "14155552671"),
])
def test_numbers_keep_their_country_code(contacts, text, expected):
    assert comms_agent._wa_resolve_phone_exact(text) == (OK, expected)


@pytest.mark.parametrize("text", [
    "14155552671",                 # 11 digits, no '+': country unknown -> never truncated
    "4155552671 9",                # 11 digits
    "one four one five five five five two six seven one",
    "+1 415",                      # too short for E.164
    "+0 999 999 9999",             # no country code starts with 0
])
def test_unsupported_number_formats_fail_closed(contacts, text):
    assert comms_agent._wa_resolve_phone_exact(text) == (INVALID, "")


def test_international_number_is_never_rewritten_to_india(phone_env, monkeypatch):
    log = phone_env
    monkeypatch.setattr(comms_agent, "_wa_resolve_phone_exact", _REAL_RESOLVER)
    log.open_header = "+1 (415) 555-2671"
    result = comms_agent.whatsapp_send({"contact": "+1 415-555-2671", "message": "hello"})
    assert log.opened and "phone=14155552671&" in log.opened[0]
    assert log.sent == [("+1 (415) 555-2671", "hello")] and "bhej diya" in result


def test_invalid_number_never_opens_or_sends(phone_env, monkeypatch):
    log = phone_env
    monkeypatch.setattr(comms_agent, "_wa_resolve_phone_exact", _REAL_RESOLVER)
    monkeypatch.setattr(comms_agent, "_wa_send_by_name",
                        lambda *a, **k: pytest.fail("invalid number must not fall back to name search"))
    result = comms_agent.whatsapp_send({"contact": "14155552671", "message": "hello"})
    assert log.opened == [] and log.sent == [] and len(log) == 0
    assert "bhej diya" not in result and "fail" in result.lower() and "country code" in result


def test_header_with_other_country_code_never_matches():
    # Same last 10 digits, different country: must not count as the recipient.
    assert not comms_agent._wa_name_matches("+14155552671", "+91 41555 52671")
    assert comms_agent._wa_name_matches("+14155552671", "+1 (415) 555-2671")
    assert comms_agent._wa_name_matches("+919876543210", "98765 43210")


def test_memory_fact_must_be_phone_like(contacts):
    _, facts = contacts
    facts["ravi"] = "born 1990 05 12, flat 1234"
    assert comms_agent._wa_resolve_phone_exact("Ravi") == (NONE, "")
    facts["ravi"] = "+91 98765-43210"
    assert comms_agent._wa_resolve_phone_exact("Ravi") == (OK, "919876543210")


def test_send_to_substring_name_uses_verified_name_path(contacts, monkeypatch):
    book, _ = contacts
    book["Samir"] = {"phone": "9000000001"}
    calls = []
    monkeypatch.setattr(comms_agent, "_wa_send_by_name",
                        lambda name, message, auto=True: calls.append((name, message, auto)) or (False, "synthetic"))
    monkeypatch.setattr(comms_agent.webbrowser, "open",
                        lambda url: pytest.fail("phone URL must not open for a substring match"))
    result = comms_agent.whatsapp_send({"contact": "Sam", "message": "hello"})
    assert calls == [("Sam", "hello", True)]
    assert "bhej diya" not in result
