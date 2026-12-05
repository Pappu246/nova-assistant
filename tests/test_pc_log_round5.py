"""Fixes for everything that failed in Boss's PC test log (PR #28, Part 5)."""
import datetime
import sys
import types

import pytest

import brain
import fast_router
import hinglish
import policy
import reminders
import stt_utils


# --------------------------------------------------------- hinglish -------
@pytest.mark.parametrize("raw, expected", [
    ("agle monday 5 bhaje meeting", "agle monday 5 baje meeting"),
    ("6 bje ka alarm", "6 baje ka alarm"),
    ("har paanch minute paani", "har 5 minute paani"),
    ("रोज सुबा आट baje दवाई", "roz subah 8 baje dawai"),
    ("मैंने दो गलास पानी पिया", "maine 2 glass paani piya"),
    ("10 lakh का loan 9% पे 5 साल MEI", "10 lakh ka loan 9% pe 5 saal MEI"),
    ("2 hajaar ka gst", "2 hazaar ka gst"),
    ("focus mode bandh karo", "focus mode band karo"),
    ("stop watch start karo", "stopwatch start karo"),
    ("eyecare on karo", "eye care on karo"),
    ("clip pad padho", "clipboard padho"),
    ("paanch sau rupaye chai pe kharch kiye", "500 rupaye chai pe kharch kiye"),
])
def test_normalize(raw, expected):
    assert hinglish.normalize(raw) == expected


@pytest.mark.parametrize("text", ["laga do", "bata do", "notepad kholo", "ek baat batao", "do"])
def test_normalize_leaves_plain_commands(text):
    assert hinglish.normalize(text) == text


# ----------------------------------------------------- PC-log phrases -----
@pytest.mark.parametrize("text, tool, args", [
    ("stop watch start karo", "stopwatch", {"action": "start"}),
    ("focus mode bandh karo", "focus_mode", {"action": "stop"}),
    ("focus mode khatam karo", "focus_mode", {"action": "stop"}),
    ("focus band", "focus_mode", {"action": "stop"}),
    ("eyecare on karo", "set_reminder", {"text": fast_router.EYE_TEXT, "when": "har 20 minute"}),
    ("eye care bandh karo", "delete_reminder", {"text": "Aankhon ko aaram"}),
    ("sum kya kya kar sakte ho", "help_features", {}),
    ("kya kya kar sakte ho", "help_features", {}),
    ("clip pad padho", "read_clipboard", {}),
    ("clipboard batao", "read_clipboard", {}),
    ("pc ko sleep karo", "sleep_pc", {}),
    ("pc log karo. haan", "lock_pc", {}),
    ("computer lock kar do", "lock_pc", {}),
    ("मैंने दो गलास पानी पिया", "log_habit", {"habit": "paani", "count": 2}),
    ("6 bhaje ka alarm laga do", "set_reminder", {"text": "Alarm", "when": "6 baje"}),
    ("bluetooth on karo", "radio_toggle", {"radio": "bluetooth", "state": "on"}),
    ("bluetooth band karo", "radio_toggle", {"radio": "bluetooth", "state": "off"}),
    ("wifi off kar do", "radio_toggle", {"radio": "wifi", "state": "off"}),
    ("joog sunao", "tell_joke", {}),
])
def test_pc_log_routes(text, tool, args):
    d = fast_router.route(text)
    assert d is not None and d["tool"] == tool and d["args"] == args


def test_devanagari_loan_reaches_finance():
    d = fast_router.route("10 lakh का loan 9% पे 5 साल MEI")
    assert d["tool"] == "finance_calc"
    import life_skills
    assert "20,758" in life_skills.finance_calc(d["args"])


def test_hajaar_is_thousand():
    import life_skills
    assert life_skills.parse_amount(hinglish.normalize("2 hajaar")) == 2000


def test_pc_sleep_and_lock_still_ask_once(monkeypatch):
    ran = []
    monkeypatch.setattr(brain, "TOOLS", {"sleep_pc": lambda a: ran.append(a) or "so gaya",
                                         "lock_pc": lambda a: ran.append(a) or "lock"})
    monkeypatch.setattr(brain, "think", lambda *a, **k: pytest.fail("LLM must not be asked"))
    policy.clear_pending()
    out = brain.ask_nova("pc ko sleep karo")
    assert "Haan ya nahi" in out and ran == []
    assert brain.ask_nova("haan") == "so gaya"
    out = brain.ask_nova("pc log karo. haan")              # "haan" in the same breath
    assert "Haan ya nahi" in out and len(ran) == 1
    policy.clear_pending()


# ------------------------------------------------- loop control words -----
@pytest.mark.parametrize("text", ["stop", "ruko", "bas karo", "chup ho jao", "bas", "stop it nova", "Ruko!"])
def test_stop_words(text):
    assert fast_router.is_stop_command(text)


@pytest.mark.parametrize("text", ["stop watch start karo", "bus stand kahan hai", "ruko mat gaana bajao",
                                  "basmati chawal list me daalo", "bas 5 minute ka timer lagao", "gaana stop karke news sunao"])
def test_not_stop_words(text):
    assert not fast_router.is_stop_command(text)


@pytest.mark.parametrize("text, bye", [("bye", True), ("ok bye nova", True), ("alvida boss", True), ("bye bye", True),
                                       ("pc shutdown karo", False), ("maybe kal", False), ("goodbye message bhejo", False)])
def test_bye(text, bye):
    assert fast_router.is_bye(text) is bye


@pytest.mark.parametrize("text, wake", [("nova", True), ("uth jao", True), ("hello nova", True), ("", True),
                                        ("temporary files saaf karo", False), ("nova time batao", False)])
def test_wake_only(text, wake):
    assert fast_router.is_wake_only(text) is wake


def test_stop_word_in_whole_words_only():
    words = ["stop", "bas", "ruko", "रुको"]
    assert stt_utils.stop_word_in("ruko ruko", words) == "ruko"
    assert stt_utils.stop_word_in("रुको", words) == "रुको"
    assert stt_utils.stop_word_in("basically stopwatch", words) is None


def _main_loop_source():
    import pathlib
    return pathlib.Path(__file__).resolve().parent.parent.joinpath("main.py").read_text(encoding="utf-8")


def test_main_loop_has_no_substring_stop_or_bye_checks():
    src = _main_loop_source()
    assert 'for w in ["stop", "ruko", "chup", "bas"]' not in src
    assert 'for w in ["bye", "goodbye", "shutdown"]' not in src
    assert "_is_stop(text)" in src and "_is_bye(text)" in src and "_is_wake_only(text)" in src


# -------------------------------------------------- compound commands -----
def test_split_compound():
    assert fast_router.split_compound("dark mode karo phir light mode karo") == ["dark mode karo", "light mode karo"]
    assert fast_router.split_compound("paheli pucho aur phir jawab batao") == ["paheli pucho", "jawab batao"]
    assert fast_router.split_compound("phir se bolo") == []
    assert fast_router.split_compound("gaana bajao phir se") == []
    assert fast_router.split_compound("time batao phir se bolo") == []
    assert fast_router.split_compound("notepad kholo") == []


def test_compound_runs_every_part_in_order(monkeypatch):
    calls = []
    tools = {"set_theme": lambda a: calls.append(a["mode"]) or ("Theme " + a["mode"])}
    monkeypatch.setattr(brain, "TOOLS", tools)
    monkeypatch.setattr(brain, "think", lambda *a, **k: pytest.fail("LLM must not be asked"))
    assert brain.ask_nova("dark mode karo phir light mode karo") == "Theme dark Theme light"
    assert calls == ["dark", "light"]


def test_compound_riddle_then_answer(monkeypatch):
    import fun_skills
    monkeypatch.setattr(brain, "TOOLS", {"riddle": fun_skills.riddle, "riddle_answer": fun_skills.riddle_answer})
    monkeypatch.setattr(brain, "think", lambda *a, **k: pytest.fail("LLM must not be asked"))
    out = brain.ask_nova("paheli pucho phir jawab batao")
    assert out.startswith("Paheli: ") and "Jawab hai: " in out


def test_compound_with_unknown_part_goes_to_llm(monkeypatch):
    monkeypatch.setattr(brain, "TOOLS", {"set_theme": lambda a: "x"})
    monkeypatch.setattr(brain, "think", lambda *a, **k: {"mode": "chat", "reply": "llm"})
    assert brain.ask_nova("dark mode karo phir mummy ko message bhejo") == "llm"


def test_compound_stops_at_confirmation(monkeypatch):
    ran = []
    monkeypatch.setattr(brain, "TOOLS", {"set_theme": lambda a: ran.append("theme") or "Theme",
                                         "sleep_pc": lambda a: ran.append("sleep") or "Sleep"})
    policy.clear_pending()
    out = brain.ask_nova("dark mode karo phir pc ko sleep karo")
    assert out.startswith("Theme") and "Haan ya nahi" in out and ran == ["theme"]
    assert policy.get_pending()["tool"] == "sleep_pc"
    policy.clear_pending()


# ------------------------------------------------------------ reminders ----
NOW = datetime.datetime(2026, 12, 1, 10, 0)


@pytest.mark.parametrize("when, expected", [
    ("agle monday 5 bhaje", datetime.datetime(2026, 12, 7, 17, 0)),
    ("6 bhaje", datetime.datetime(2026, 12, 1, 18, 0)),
    ("subah 6 bje", datetime.datetime(2026, 12, 2, 6, 0)),
    ("रोज सुबा आट baje", datetime.datetime(2026, 12, 2, 8, 0)),
])
def test_reminder_time_words(when, expected):
    assert reminders.parse_reminder_time(when, NOW) == expected


def test_recurring_with_hindi_number():
    rep, _rest, err = reminders.parse_repeat("har paanch minute paani")
    assert rep == {"kind": "interval", "seconds": 300} and not err
    rep, _rest, err = reminders.parse_repeat("रोज सुबा आट baje दवाई")
    assert rep == {"kind": "daily"} and not err


# ---------------------------------------------------------------- bolo ------
def test_tts_word_fixes_are_whole_words():
    import bolo
    assert bolo._fix_tts_words("FAIL") == "FAIL"
    assert bolo._fix_tts_words("mailbox TRAIN SHIP") == "mailbox TRAIN SHIP"
    assert bolo._fix_tts_words("mera IP batao") == "mera eye pee batao"
    assert bolo._fix_tts_words("Email bhejo") == "ee mail bhejo"
    assert "Fay" not in bolo._clean_text_for_speech("Test FAIL hua")


def test_equals_sign_is_spoken():
    import bolo
    assert bolo._clean_text_for_speech("5 km = 3.1069 mi") == "5 km barabar 3.1069 mi"
    assert "barabar" in bolo._clean_text_for_speech("100 USD = 8,300 INR")
    assert "barabar" not in bolo._clean_text_for_speech("a == b")


def _fake_edge(monkeypatch, fail_times):
    state = {"calls": 0}

    class Communicate:
        def __init__(self, text, voice, rate=None, pitch=None):
            state["voice"] = voice

        async def save(self, path):
            state["calls"] += 1
            if state["calls"] <= fail_times:
                raise ConnectionError("service closed the connection, close code 1006")
            with open(path, "wb") as f:
                f.write(b"x" * 1000)

    monkeypatch.setitem(sys.modules, "edge_tts", types.SimpleNamespace(Communicate=Communicate))
    return state


def test_edge_tts_retries_once(monkeypatch, tmp_path):
    import bolo
    monkeypatch.setattr(bolo._time, "sleep", lambda s: None)
    state = _fake_edge(monkeypatch, fail_times=1)
    assert bolo._edge_tts("namaste", str(tmp_path / "a.mp3")) is True
    assert state["calls"] == 2


def test_speak_falls_back_offline_when_edge_fails(monkeypatch, tmp_path):
    import bolo
    monkeypatch.setattr(bolo._time, "sleep", lambda s: None)
    _fake_edge(monkeypatch, fail_times=5)
    spoken = []
    monkeypatch.setattr(bolo, "_pyttsx3", lambda t: False)
    monkeypatch.setattr(bolo, "_sapi", lambda t: spoken.append(t))
    bolo.speak("Theek hai Boss")
    assert spoken == ["Theek hai Boss"]


def test_voice_choice_is_used_and_printed(monkeypatch, tmp_path, capsys):
    import bolo
    import pc_tools
    monkeypatch.setattr(pc_tools, "SETTINGS_PATH", str(tmp_path / "s.json"))
    pc_tools.set_voice({"voice": "female"})
    state = _fake_edge(monkeypatch, fail_times=0)
    monkeypatch.setattr(bolo, "_play_file", lambda p: True)
    bolo.speak("hello")
    assert state["voice"] == "hi-IN-SwaraNeural"
    assert "edge-tts hi-IN-SwaraNeural" in capsys.readouterr().out


# ------------------------------------------------------------- think ------
class _Err(Exception):
    def __init__(self, msg, body=None):
        super().__init__(msg)
        self.body = body


class _FakeClient:
    def __init__(self, script):
        self.script = list(script)
        self.calls = []
        self.chat = types.SimpleNamespace(completions=types.SimpleNamespace(create=self._create))

    def _create(self, **kw):
        self.calls.append(kw)
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        msg = types.SimpleNamespace(content=item)
        return types.SimpleNamespace(choices=[types.SimpleNamespace(message=msg)])


TOOL_ERR = "Error code: 400 - {'error': {'message': 'Tool choice is none, but model called a tool', 'code': 'tool_use_failed'}}"


def test_groq_create_retries_after_tool_call_error():
    import think
    client = _FakeClient([_Err(TOOL_ERR), '{"mode": "chat", "reply": "ok"}'])
    resp = think.groq_create(client, "m", [{"role": "user", "content": "hi"}])
    assert resp.choices[0].message.content.startswith('{"mode"')
    assert "response_format" not in client.calls[1]
    assert "Do NOT call any function" in client.calls[1]["messages"][-1]["content"]


def test_tool_call_rescued_from_failed_generation():
    import think
    body = {"error": {"code": "tool_use_failed",
                      "failed_generation": '{"name": "lock_pc", "arguments": {}}'}}
    d = think.tool_call_from_error(_Err(TOOL_ERR, body), tools={"lock_pc": None})
    assert d == {"mode": "tool", "tool": "lock_pc", "args": {}}
    assert think.tool_call_from_error(_Err(TOOL_ERR, {"error": {"failed_generation": '{"name": "x"}'}}),
                                      tools={"lock_pc": None}) is None


def test_think_survives_429_then_tool_error(monkeypatch):
    import think
    monkeypatch.setenv("GROQ_API_KEY", "k")
    rate = _Err("Error code: 429 - rate limit")
    client = _FakeClient([rate, _Err(TOOL_ERR), _Err(TOOL_ERR), '{"mode": "chat", "reply": "Haan Boss"}'])
    monkeypatch.setattr(think, "_GROQ", True)
    monkeypatch.setattr(think, "Groq", lambda api_key: client, raising=False)
    d = think.think("hello")
    assert d == {"mode": "chat", "reply": "Haan Boss"}
    assert client.calls[-1]["model"] == think.GROQ_FALLBACK2


# --------------------------------------------------------- misc fixes -----
def test_list_remove_sounds_like(monkeypatch):
    import lists
    lists.list_add({"list": "shopping", "item": "doodh, anda, bread"})
    assert "doodh" in lists.list_remove({"list": "shopping", "item": "dur"})
    assert "doodh" not in lists.list_show({"list": "shopping"})


def test_bmi_sanity():
    import life_skills
    assert "ho hi nahi sakta" in life_skills.bmi({"weight": 20, "height": "2.4 m"}) or \
        "sahi nahi" in life_skills.bmi({"weight": 20, "height": "2.4 m"})
    assert "BMI 23.5" in life_skills.bmi({"query": "weight 70 kg height 5 feet 8 inch"})


def test_radio_toggle(monkeypatch):
    import pc_tools
    seen = []

    def runner(cmd, **kw):
        seen.append(cmd[-1])
        return types.SimpleNamespace(stdout="RESULT=Allowed\n", stderr="")
    assert pc_tools.radio_toggle({"radio": "bluetooth", "state": "on"}, runner=runner,
                                 system="Windows") == "Bluetooth on kar diya Boss."
    assert "'Bluetooth'" in seen[0] and "SetStateAsync('On')" in seen[0]
    no = lambda cmd, **kw: types.SimpleNamespace(stdout="NO_RADIO", stderr="")
    assert "nahi mila" in pc_tools.radio_toggle({"radio": "wifi", "state": "off"}, runner=no, system="Windows")
    assert "on karna hai ya off" in pc_tools.radio_toggle({"radio": "bluetooth"}, system="Windows")
    assert "Windows" in pc_tools.radio_toggle({"radio": "bluetooth", "state": "on"}, system="Linux")
    assert "radio_toggle" in policy.SAFE_TOOLS


def test_agent_summary_is_plain():
    import agent_loop
    ok = [{"tool": "open_app", "status": "success", "result": "Notepad khol diya"},
          {"tool": "type_text", "status": "success", "result": "Likh diya"}]
    assert agent_loop.spoken_summary(ok) == "Boss, kaam ho gaya. Likh diya"
    bad = ok[:1] + [{"tool": "click_text", "status": "failed", "reason": "OCR no match"}]
    msg = agent_loop.spoken_summary(bad)
    assert "click karna nahi ho paya" in msg and "OCR" not in msg and "click_text" not in msg


def test_voice_stop_message_only_on_real_stop(monkeypatch, capsys):
    import time as _t
    fake_suno = types.SimpleNamespace(listen_for_stop=lambda ev, timeout_sec=90: ev.wait(timeout_sec))
    monkeypatch.setitem(sys.modules, "suno", fake_suno)
    try:
        import main
    except Exception as e:                       # pragma: no cover - heavy deps missing
        pytest.skip("main import: %s" % e)
    stopped = []
    monkeypatch.setattr(main, "stop_speaking", lambda: stopped.append(1))
    monkeypatch.setattr(main, "speak", lambda t: _t.sleep(0.2))
    main.speak_with_interrupt("hello")
    _t.sleep(0.35)
    assert "[voice-stop]" not in capsys.readouterr().out and stopped == []

    def stop_soon(ev, timeout_sec=90):
        _t.sleep(0.05)
        ev.set()
    monkeypatch.setattr(fake_suno, "listen_for_stop", stop_soon)
    monkeypatch.setattr(main, "speak", lambda t: _t.sleep(0.5))
    main.speak_with_interrupt("hello")
    _t.sleep(0.2)
    assert "[voice-stop] detected!" in capsys.readouterr().out and stopped
