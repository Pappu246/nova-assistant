"""Name-path direct send: unique chat, one bound window, exact composer (mock only).

Covers Codex round-3 findings on the NAME path (no number known for the contact):
  P1  several chats/groups with the same display name, or an unknown result
      count -> fail closed, Enter never pressed in the chat;
  P2  every read (search box, results, header, composer) and the last
      foreground check use the SAME window that receives the keystrokes;
  P2  an old unsent draft is never sent along: the composer must read EMPTY
      before the paste and EXACTLY the message after it.

No real WhatsApp, pyautogui, pywinauto or OCR runs: the fake chat model in
tests/test_whatsapp_call.py answers every read and records which window asked.
"""
import pytest

import comms_agent as c
import verifier
from tests.test_whatsapp_call import NAME_BOUND, _FakeEl, _FakeUIAWindow, _install_fakes
from tests.test_whatsapp_name_verify import _FakeInput

MSG = {"contact": "Pinkesh", "message": "hello"}


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setattr(c, "_resolve_contact", lambda _name: ("", ""))
    monkeypatch.setattr(c, "_wa_resolve_phone_exact", lambda _name: (c.WA_PHONE_NONE, ""))
    return _install_fakes(monkeypatch)


def _enter_after(log, entry):
    """Was Enter pressed after `entry` (e.g. the message copy) was logged?"""
    if entry not in log:
        return False
    return ("press", "enter") in log[log.index(entry):]


def _chat_enter_presses(log):
    """Enter presses after the NAME was pasted into search, minus the one that opens it."""
    i = log.index(("copy", "Pinkesh"))
    return [e for e in log[i:] if e == ("press", "enter")]


# ================= P1: unique exact-name search result =================

def test_unique_result_sends_directly(env):
    r = c.whatsapp_send(dict(MSG))
    assert env.sent == [("Pinkesh", "hello")] and "bhej diya" in r
    assert verifier.verify({"tool": "whatsapp_send"}, r, use_llm=False)[0] is True


@pytest.mark.parametrize("tool", ["whatsapp_send", "whatsapp_reply"])
def test_two_same_name_chats_fail_closed_before_opening(env, tool):
    env.result_count = 2        # e.g. a contact AND a group both called "Pinkesh"
    r = getattr(c, tool)(dict(MSG))
    assert env.sent == [] and ("copy", "hello") not in env, env
    assert _chat_enter_presses(env) == [], "search Enter must not even open a chat"
    assert "ko message bhej diya" not in r and "fail" in r.lower(), r
    assert verifier.verify({"tool": tool}, r, use_llm=False)[0] is False


def test_open_chat_reports_ambiguous_state(env):
    env.result_count = 3
    called = []
    res = c._wa_open_chat_and_run("Pinkesh", after_open=lambda *a: called.append(a) or (True, "x"))
    assert res[0] is False and res[2] == c.WA_CHAT_AMBIGUOUS and "3" in res[1], res
    assert not called


@pytest.mark.parametrize("count", [None, 0])
def test_unknown_or_zero_result_count_never_auto_sends(env, count):
    env.result_count = count    # UIA could not read the list / saw no exact row
    r = c.whatsapp_send(dict(MSG))
    assert env.sent == [] and ("copy", "hello") not in env, env
    assert "fail" in r.lower(), r


def test_unknown_count_still_allows_explicit_draft_only(env):
    env.result_count = None
    r = c.whatsapp_send(dict(MSG, auto_send=False))
    assert env.sent == [] and env.composer == "hello"
    assert not _enter_after(env, ("copy", "hello"))
    assert "Enter tum daba do" in r


def test_ambiguous_call_is_blocked_with_honest_reason(env, monkeypatch):
    env.result_count = 2
    monkeypatch.setattr(c, "_wa_call_already_active", lambda *a, **k: False)
    r = c.whatsapp_call({"contact": "Pinkesh"})
    assert "ek se zyada chats" in r and "laga diya" not in r, r


# ---- the real UIA row counter ----

SEARCH_BOX = (20, 60, 280, 100)     # top-left search input of the 1000x800 window


def _list_row(i, name, wrapper=True):
    top = 150 + i * 70
    els = [_FakeEl("t%d" % i, name, "Text", (90, top + 8, 250, top + 28))]
    if wrapper:  # ListItem wrapping the row; its own name is composite
        els.append(_FakeEl("li%d" % i, name + ", last message, 10:30", "ListItem",
                           (10, top, 290, top + 66)))
        els.append(_FakeEl("lt%d" % i, name, "ListItem", (10, top, 290, top + 66)))
    return els


def _count(els):
    return c._wa_search_result_count("Pinkesh", _FakeUIAWindow(els))


def test_row_counter_counts_rows_not_wrappers():
    search = _FakeInput("s", "Pinkesh", SEARCH_BOX, focused=True)
    assert _count([search] + _list_row(0, "Pinkesh")) == 1
    assert _count([search] + _list_row(0, "Pinkesh") + _list_row(1, "Pinkesh")) == 2


def test_row_counter_ignores_other_names_header_bubbles_and_the_search_box():
    search = _FakeInput("s", "Pinkesh", SEARCH_BOX, focused=True)
    els = ([search] + _list_row(0, "Pinkesh") + _list_row(1, "Pinkesh Sharma")
           + [_FakeEl("hdr", "Pinkesh", "Text", (320, 30, 420, 60)),       # open chat header
              _FakeEl("bubble", "Pinkesh", "Text", (400, 400, 600, 420))])  # message area
    assert _count(els) == 1


def test_row_counter_is_unknown_without_window_or_search_box():
    assert c._wa_search_result_count("Pinkesh", None) is None
    assert _count(_list_row(0, "Pinkesh")) is None        # no search input -> unknown
    assert _count([_FakeInput("s", "Pinkesh", SEARCH_BOX)]) == 0


def test_row_counter_unreadable_tree_is_unknown():
    win = _FakeUIAWindow([])

    def boom():
        raise RuntimeError("UIA tree read failed")
    win.descendants = boom
    assert c._wa_search_result_count("Pinkesh", win) is None


def test_stable_count_keeps_the_max_while_results_load(monkeypatch):
    reads = iter([1, 2, None, 1])   # a row appears, then a read fails, then lags
    monkeypatch.setattr(c, "_wa_search_result_count", lambda name, window: next(reads))
    monkeypatch.setattr(c.time, "sleep", lambda *_: None)
    assert c._wa_stable_result_count("Pinkesh", object(), reads=4) == 2
    monkeypatch.setattr(c, "_wa_search_result_count", lambda name, window: None)
    assert c._wa_stable_result_count("Pinkesh", object()) is None


# ================= P2: one bound window =================

def test_every_read_is_bound_to_the_keyed_window(env):
    env.global_reads_blind = True      # a global "best WhatsApp window" read sees nothing
    r = c.whatsapp_send(dict(MSG))
    assert env.sent == [("Pinkesh", "hello")], (env.sent, r)
    assert env.read_windows and all(w is NAME_BOUND for w in env.read_windows), env.read_windows


def test_no_window_bind_means_no_keystrokes(env):
    env.bound = None                   # UIA wrapper for the activated HWND not found
    r = c.whatsapp_send(dict(MSG))
    assert env.sent == [] and not any(e[0] in ("hotkey", "press") for e in env), env
    assert "fail" in r.lower(), r


def test_reads_from_another_window_never_unlock_enter(env, monkeypatch):
    other = object()
    monkeypatch.setattr(c, "_wa_uia_window_for", lambda gw_window: other)
    r = c.whatsapp_send(dict(MSG))      # model only answers for NAME_BOUND
    assert env.sent == [] and "fail" in r.lower(), r


def test_foreground_lost_right_before_enter_blocks_send(env, monkeypatch):
    real = c._wa_screen_click_allowed
    ops = []

    def allowed(operation, window=None):
        ops.append((operation, window))
        return False if operation == "name send enter" else real(operation, window)
    monkeypatch.setattr(c, "_wa_screen_click_allowed", allowed)
    r = c.whatsapp_send(dict(MSG))
    assert env.sent == [] and not _enter_after(env, ("copy", "hello")), env
    assert "fail" in r.lower(), r
    last_op, last_window = ops[-1]
    assert last_op == "name send enter" and getattr(last_window, "_hWnd", None) == 197


def test_binding_is_cleared_after_the_callback_even_on_error(env):
    seen = []

    def cb(pg, clip, mode):
        seen.append(c._wa_current_binding())
        raise RuntimeError("synthetic")
    res = c._wa_open_chat_and_run("Pinkesh", after_open=cb)
    assert res[0] is False
    assert seen and seen[0]["uia"] is NAME_BOUND and seen[0]["unique"] is True
    assert c._wa_current_binding() is None


# ================= P2: empty composer before, exact message after =================

def test_old_draft_is_never_sent_or_deleted(env):
    env.composer = "purana unsent draft"     # sits in Pinkesh's chat before we start
    r = c.whatsapp_send(dict(MSG))
    assert env.sent == [] and ("copy", "hello") not in env, env
    assert env.composer == "purana unsent draft", "user's draft must stay untouched"
    assert "draft" in r and "fail" in r.lower(), r
    assert verifier.verify({"tool": "whatsapp_send"}, r, use_llm=False)[0] is False


def _scripted_composer(monkeypatch, env, after_paste):
    def read(window=None):
        if window is not env.bound:
            return None
        return "" if ("copy", "hello") not in env else after_paste
    monkeypatch.setattr(c, "_wa_composer_text", read)


@pytest.mark.parametrize("after_paste", [
    "old draft hello",       # contains the message, but more than it
    "hello hello",
    "hell",
    None,                    # unreadable after the paste
])
def test_composer_must_equal_the_message_exactly(env, monkeypatch, after_paste):
    _scripted_composer(monkeypatch, env, after_paste)
    r = c.whatsapp_send(dict(MSG))
    assert not _enter_after(env, ("copy", "hello")), (after_paste, list(env))
    assert env.sent == [] and "fail" in r.lower(), r


def test_composer_exact_match_ignores_only_case_and_spacing(env, monkeypatch):
    _scripted_composer(monkeypatch, env, "  Hello \u200e")
    c.whatsapp_send(dict(MSG))
    assert _enter_after(env, ("copy", "hello"))


def test_unreadable_composer_before_paste_blocks_auto_send(env, monkeypatch):
    monkeypatch.setattr(c, "_wa_composer_text", lambda window=None: None)
    r = c.whatsapp_send(dict(MSG))
    assert ("copy", "hello") not in env and env.sent == [] and "fail" in r.lower(), r
