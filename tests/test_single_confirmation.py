"""Boss's PC test (Dec 2026): "meeting wala calendar event delete karo" -> the
LLM asked "kya aap sure hain?", Boss said "haan", and NOVA asked AGAIN.
One "haan" to a question about the same action (and target) is enough; a
bare "haan" never approves an unrelated or different-target action.
Also: Urdu/Devanagari refusals, and the Urdu-script STT retry in the stop
listener and the realtime local fallback. All data synthetic.
"""
import types

import pytest

import brain
import policy
import rt_stt


@pytest.fixture(autouse=True)
def isolated_pending(monkeypatch):
    monkeypatch.setattr(policy, "_pending", {})


def hist(question):
    return [{"role": "user", "content": "synthetic"},
            {"role": "assistant", "content": question}]


DELETE_Q = "Kya aap sure hain ki 'meeting' wala calendar event delete karna hai?"


@pytest.mark.parametrize("tool, args, question", [
    ("calendar_delete", {"title": "meeting"}, DELETE_Q),
    ("calendar_delete", {"title": "Team Meeting"}, "'team meeting' event hata doon?"),
    ("shutdown_pc", {}, "PC band kar doon?"),
    ("lock_pc", {}, "PC lock kar doon?"),
    ("clear_reminders", {}, "Saare reminders delete kar doon?"),
    ("send_email", {"to": "a@example.com"}, "a@example.com ko email bhej doon?"),
])
def test_yes_to_same_action_question_counts(tool, args, question):
    assert policy.confirms_previous_question("haan", tool, args, hist(question))


@pytest.mark.parametrize("reply, tool, args, question", [
    ("haan", "calendar_delete", {"title": "doctor"}, DELETE_Q),        # other target
    ("haan", "calendar_delete", {"title": ""}, DELETE_Q),              # no target = all
    ("haan", "shutdown_pc", {}, DELETE_Q),                             # other action
    ("haan", "lock_pc", {}, "PC band kar doon?"),
    ("haan nahi", "calendar_delete", {"title": "meeting"}, DELETE_Q),
    ("haan doctor wala bhi", "calendar_delete", {"title": "meeting"}, DELETE_Q),
    ("haan", "calendar_delete", {"title": "meeting"},
     "'meeting' wala calendar event delete kar diya."),               # not a question
    ("haan", "send_email", {"to": "b@example.com"}, "a@example.com ko email bhej doon?"),
    ("haan", "open_app", {"app_name": "x"}, "x kholun?"),             # not an ASK tool
])
def test_yes_does_not_carry_over(reply, tool, args, question):
    assert not policy.confirms_previous_question(reply, tool, args, hist(question))


def test_no_history_never_confirms():
    assert not policy.confirms_previous_question("haan", "shutdown_pc", {}, [])
    assert not policy.confirms_previous_question("haan", "shutdown_pc", {}, None)


def _brain(monkeypatch, tool, args):
    calls = []
    monkeypatch.setattr(brain, "TOOLS", {tool: lambda a: calls.append(dict(a)) or "done"})
    monkeypatch.setattr(brain, "think", lambda *a, **k: {
        "mode": "tool", "tool": tool, "args": dict(args)})
    return calls


def test_calendar_delete_runs_after_one_haan(monkeypatch):
    calls = _brain(monkeypatch, "calendar_delete", {"title": "meeting"})
    assert brain.ask_nova("haan", history=hist(DELETE_Q)) == "done"
    assert calls == [{"title": "meeting"}] and policy.get_pending() is None


def test_first_command_still_asks_once(monkeypatch):
    calls = _brain(monkeypatch, "calendar_delete", {"title": "meeting"})
    reply = brain.ask_nova("meeting wala calendar event delete karo", history=[])
    assert calls == [] and "Haan ya nahi" in reply
    assert brain.ask_nova("haan") == "done" and calls == [{"title": "meeting"}]


def test_unrelated_previous_question_still_asks(monkeypatch):
    calls = _brain(monkeypatch, "shutdown_pc", {})
    reply = brain.ask_nova("haan", history=hist("Gaana bajaun?"))
    assert calls == [] and "Haan ya nahi" in reply


def test_think_prompt_tells_llm_not_to_ask_itself():
    import think
    src = open(think.__file__, encoding="utf-8").read()
    assert "KABHI khud" in src


def test_rt_brain_uses_same_rule():
    src = open(__import__("rt_brain").__file__, encoding="utf-8").read()
    assert "confirms_previous_question(user_text, tool_name, args, history)" in src


# ---------------- refusals in every script ----------------

@pytest.mark.parametrize("reply", ["نہیں", "نہیں۔", "مت کرو", "ना", "नहीं", "nahi", "रुको"])
def test_refusals_in_all_scripts(reply):
    assert policy.is_no(reply) is True
    assert policy.is_confirmation(reply) is False


@pytest.mark.parametrize("reply", ["haan", "ہاں", "हाँ", "nashta", "namaste"])
def test_yes_and_lookalikes_are_not_no(reply):
    assert policy.is_no(reply) is False


# ---------------- STT: Urdu script retry ----------------

class _Seg:
    def __init__(self, text):
        self.text = text


class FakeFW:
    def __init__(self, first_lang, first_text, second_text="ruko"):
        self.calls = []
        self.first = (first_lang, first_text)
        self.second = second_text

    def transcribe(self, audio, language=None, **kw):
        self.calls.append(language)
        if len(self.calls) == 1:
            return [_Seg(self.first[1])], types.SimpleNamespace(language=self.first[0])
        return [_Seg(self.second)], types.SimpleNamespace(language=language)


@pytest.mark.parametrize("lang, text", [("ur", "رکو"), ("fa", "x"), ("en", "رکو")])
def test_rt_local_retries_in_hindi(monkeypatch, lang, text):
    import numpy as np
    model = FakeFW(lang, text)
    monkeypatch.setattr(rt_stt, "_load_local_model", lambda: model)
    assert rt_stt._transcribe_local(np.zeros(16000, dtype=np.int16)) == "ruko"
    assert model.calls == [None, "hi"]


@pytest.mark.parametrize("lang", ["hi", "en"])
def test_rt_local_no_retry_when_fine(monkeypatch, lang):
    import numpy as np
    model = FakeFW(lang, "gaana bajao")
    monkeypatch.setattr(rt_stt, "_load_local_model", lambda: model)
    assert rt_stt._transcribe_local(np.zeros(16000, dtype=np.int16)) == "gaana bajao"
    assert model.calls == [None]


def test_stop_listener_uses_retrying_transcribe():
    import ast
    import pathlib
    src = (pathlib.Path(rt_stt.__file__).parent / "suno.py").read_text(encoding="utf-8")
    func = next(n for n in ast.parse(src).body
                if isinstance(n, ast.FunctionDef) and n.name == "listen_for_stop")
    calls = [c for c in ast.walk(func) if isinstance(c, ast.Call)]
    assert not [c for c in calls if isinstance(c.func, ast.Attribute)
                and c.func.attr == "transcribe"]
    assert [c for c in calls if isinstance(c.func, ast.Name) and c.func.id == "_transcribe"]
