"""fast_router: short common commands are answered instantly without the LLM
(and without internet); everything else still goes to the LLM unchanged.
Also the offline Ollama fallback in think.py. All synthetic."""
import sys
import types

import pytest

import brain
import fast_router
import policy
import rt_brain
import think


@pytest.fixture(autouse=True)
def isolated_pending(monkeypatch):
    monkeypatch.setattr(policy, "_pending", {})
    monkeypatch.delenv("NOVA_FAST_ROUTER", raising=False)


@pytest.mark.parametrize("text, tool, args", [
    ("time kya hai", "get_time", {}),
    ("Nova, time kya hua?", "get_time", {}),
    ("kitne baje hai", "get_time", {}),
    ("aaj kya date hai", "get_date", {}),
    ("aaj kaunsa din hai", "get_date", {}),
    ("volume 40 kar do", "set_volume", {"level": 40}),
    ("awaaz 70 percent karo", "set_volume", {"level": 70}),
    ("volume full karo", "set_volume", {"level": 100}),
    ("volume badhao", "volume_up", {"steps": 3}),
    ("zara volume kam karo please", "volume_down", {"steps": 3}),
    ("mute karo", "volume_mute", {}),
    ("unmute karo", "volume_unmute", {}),
    ("agla gaana", "next_track", {}),
    ("next song chalao", "next_track", {}),
    ("pichla gaana", "prev_track", {}),
    ("gaana pause karo", "play_pause", {}),
    ("screenshot lo", "take_screenshot", {}),
    ("battery kitni hai", "system_info", {"what": "battery"}),
    ("ram usage", "system_info", {"what": "ram"}),
    ("brightness 70 karo", "set_brightness", {"level": 70}),
    ("brightness badhao", "set_brightness", {"change": "up"}),
    ("brightness kam karo", "set_brightness", {"change": "down"}),
    ("5 minute ka timer lagao", "set_timer", {"minutes": 5}),
    ("timer lagao 10 minute ka", "set_timer", {"minutes": 10}),
    ("set a timer for 30 seconds", "set_timer", {"seconds": 30}),
    ("bluetooth settings kholo", "open_settings", {"page": "bluetooth"}),
    ("notepad kholo", "open_app", {"app_name": "notepad"}),
    ("chrome kholo", "open_app", {"app_name": "chrome"}),
    ("youtube kholo", "open_app", {"app_name": "youtube"}),
    ("open calculator", "open_app", {"app_name": "calculator"}),
    ("25 into 4", "calculate", {"expression": "25 into 4"}),
    ("2000 ka 15 percent kitna hai?", "calculate", {"expression": "2000 ka 15 percent kitna hai"}),
    ("5 km to mile", "convert_units", {"query": "5 km to mile"}),
    ("sikka uchhalo", "coin_toss", {}),
    ("dice roll karo", "roll_dice", {}),
    ("stopwatch start karo", "stopwatch", {"action": "start"}),
    ("stopwatch kitni hui", "stopwatch", {"action": "status"}),
    ("internet chal raha hai", "network_status", {"what": "status"}),
    ("mera ip kya hai", "network_status", {"what": "ip"}),
    ("desktop dikhao", "window_action", {"action": "show_desktop"}),
    ("window maximize karo", "window_action", {"action": "maximize"}),
    ("window left side karo", "window_action", {"action": "snap_left"}),
    ("emoji panel kholo", "window_action", {"action": "emoji"}),
    ("dark mode on karo", "set_theme", {"mode": "dark"}),
    ("light mode karo", "set_theme", {"mode": "light"}),
    ("good morning nova", "daily_briefing", {}),
    ("aaj ka plan batao", "daily_briefing", {}),
    ("last download kholo", "open_latest_download", {}),
    ("shopping list batao", "list_show", {"list": "shopping"}),
    ("shopping list me doodh aur anda daalo", "list_add", {"list": "shopping", "item": "doodh aur anda"}),
    ("new york me kitne baje hain", "world_time", {"city": "new york"}),
    ("time in tokyo", "world_time", {"city": "tokyo"}),
    ("jaipur me time kya hai", "get_time", {}),
    ("100 dollar kitne rupaye", "convert_currency", {"query": "100 dollar kitne rupaye"}),
    ("dollar ka rate", "convert_currency", {"query": "dollar ka rate"}),
    ("100 pound to kg", "convert_units", {"query": "100 pound to kg"}),
    ("tum kya kya kar sakte ho", "help_features", {}),
    ("clipboard padho", "read_clipboard", {}),
    ("subah 6 baje ka alarm laga do", "set_reminder", {"text": "Alarm", "when": "subah 6 baje"}),
    ("roz subah 6 baje alarm lagao", "set_reminder", {"text": "Alarm", "when": "roz subah 6 baje"}),
    ("set alarm for 6 am", "set_reminder", {"text": "Alarm", "when": "6 am"}),
])
def test_routes(text, tool, args):
    d = fast_router.route(text)
    assert d is not None and d["tool"] == tool and d["args"] == args


@pytest.mark.parametrize("text", [
    "kal 9 baje yaad dilana 2 tablet lena", "pinkesh ko call karo",
    "youtube pe kesariya chalao", "koi gaana bajao", "meeting delete karo",
    "pc band karo", "shutdown", "mera naam kya hai", "java kya hai",
    "volume 400 kar do", "brightness 300 karo", "whatsapp pe message bhejo hello",
    "5 minute baad chai yaad dilana", "file kholo", "report.docx kholo",
    "time pass karna hai", "kya time pe meeting hai", "play despacito",
    "2 log aayenge", "ruko", "haan", "nahi", "", "notepad kholo aur hello likho",
    "C:\\x.exe kholo", "lock karo", "0 minute ka timer",
    "kal ka plan", "list", "minimize", "atlantis me time kya hai", "recycle bin khali karo",
    "pc sleep karo", "shopping list khali karo", "window band karo",
    "alarm laga do", "monday ya friday alarm laga do",
])
def test_everything_else_goes_to_llm(text):
    assert fast_router.route(text) is None


def test_fast_router_never_returns_confirmation_tools():
    import itertools
    samples = ["shutdown karo", "lock pc", "email bhejo", "reminders delete karo",
               "calendar clear karo", "bhool jao", "call karo"]
    for s in samples:
        d = fast_router.route(s)
        assert d is None or d["tool"] not in policy.ASK_TOOLS


def _brain_with(monkeypatch, tools):
    llm = []
    monkeypatch.setattr(brain, "TOOLS", tools)
    monkeypatch.setattr(brain, "think", lambda *a, **k: llm.append(a) or {
        "mode": "chat", "reply": "llm"})
    return llm


def test_brain_uses_fast_route_without_llm(monkeypatch):
    calls = []
    llm = _brain_with(monkeypatch, {"set_volume": lambda a: calls.append(a) or "Volume 40% kar diya Boss."})
    assert brain.ask_nova("volume 40 kar do") == "Volume 40% kar diya Boss."
    assert calls == [{"level": 40}] and llm == []


def test_brain_falls_back_to_llm_when_tool_missing(monkeypatch):
    llm = _brain_with(monkeypatch, {})
    assert brain.ask_nova("volume 40 kar do") == "llm" and len(llm) == 1


def test_fast_router_can_be_disabled(monkeypatch):
    calls = []
    llm = _brain_with(monkeypatch, {"get_time": lambda a: calls.append(a) or "t"})
    monkeypatch.setenv("NOVA_FAST_ROUTER", "0")
    assert brain.ask_nova("time kya hai") == "llm" and calls == []


def test_fast_route_respects_pending_confirmation(monkeypatch):
    """A refusal with a pending action still cancels; it is not routed."""
    calls = []
    _brain_with(monkeypatch, {"shutdown_pc": lambda a: calls.append(a) or "x",
                              "get_time": lambda a: "t"})
    policy.set_pending("shutdown_pc", {"mode": "shutdown"})
    assert "cancel" in brain.ask_nova("nahi")
    assert calls == []


def test_rt_brain_fast_route_works_offline(monkeypatch):
    calls = []
    monkeypatch.setattr(rt_brain, "TOOLS", {"get_time": lambda a: calls.append(a) or "Abhi time hai 10:00 AM"})
    monkeypatch.setattr(rt_brain, "_GROQ", False)          # no internet / no Groq
    monkeypatch.setattr(rt_brain, "_save_mem", lambda *a: None)
    out = list(rt_brain.stream_reply("time kya hai"))
    assert out[-1] == ("done", "Abhi time hai 10:00 AM") and calls == [{}]


def test_rt_brain_non_fast_still_needs_llm(monkeypatch):
    monkeypatch.setattr(rt_brain, "_GROQ", False)
    out = list(rt_brain.stream_reply("java kya hai"))
    assert out == [("error", "Groq not available")]


# ------------------------------------------------- offline Ollama fallback --

class FakeOllama:
    def __init__(self, content=None, fail=False):
        self.content, self.fail, self.calls = content, fail, []

    def Client(self, timeout=None):
        outer = self

        class C:
            def chat(self, **kw):
                outer.calls.append(kw)
                if outer.fail:
                    raise ConnectionError("refused")
                return {"message": {"content": outer.content}}
        return C()


def test_ollama_used_when_groq_key_missing(monkeypatch):
    fake = FakeOllama('{"mode": "chat", "reply": "offline jawab"}')
    monkeypatch.setitem(sys.modules, "ollama", fake)
    monkeypatch.setenv("NOVA_OLLAMA_MODEL", "llama3.2:3b")
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    assert think.think("java kya hai") == {"mode": "chat", "reply": "offline jawab"}
    assert fake.calls[0]["model"] == "llama3.2:3b"


def test_ollama_unknown_tool_becomes_chat(monkeypatch):
    fake = FakeOllama('{"mode": "tool", "tool": "rm_rf", "args": {}}')
    monkeypatch.setitem(sys.modules, "ollama", fake)
    monkeypatch.setenv("NOVA_OLLAMA_MODEL", "m")
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    assert think.think("x")["mode"] == "chat"


def test_no_ollama_model_keeps_old_error(monkeypatch):
    monkeypatch.delenv("NOVA_OLLAMA_MODEL", raising=False)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.setattr(think, "_GROQ", True)
    assert think.think("x") == {"mode": "error", "reply": "GROQ_API_KEY missing"}


def test_ollama_not_running_keeps_old_error(monkeypatch):
    monkeypatch.setitem(sys.modules, "ollama", FakeOllama(fail=True))
    monkeypatch.setenv("NOVA_OLLAMA_MODEL", "m")
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.setattr(think, "_GROQ", True)
    assert think.think("x")["mode"] == "error"


def test_llm_prompt_carries_current_date(monkeypatch):
    fake = FakeOllama('{"mode": "chat", "reply": "ok"}')
    monkeypatch.setitem(sys.modules, "ollama", fake)
    monkeypatch.setenv("NOVA_OLLAMA_MODEL", "m")
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    think.think("aaj kitni date hai")
    system = fake.calls[0]["messages"][0]["content"]
    assert "ABHI KA SAMAY" in system


def test_rt_prompt_carries_current_date(monkeypatch):
    seen = []

    class FakeGroq:
        def __init__(self, api_key=None):
            self.chat = types.SimpleNamespace(completions=self)

        def create(self, **kw):
            seen.append(kw["messages"])
            msg = types.SimpleNamespace(content='{"mode": "chat", "reply": "ok"}')
            return types.SimpleNamespace(choices=[types.SimpleNamespace(message=msg)])

    monkeypatch.setattr(rt_brain, "_GROQ", True)
    monkeypatch.setattr(rt_brain, "Groq", FakeGroq, raising=False)
    monkeypatch.setattr(rt_brain, "_save_mem", lambda *a: None)
    monkeypatch.setenv("GROQ_API_KEY", "synthetic")
    out = list(rt_brain.stream_reply("java kya hai"))
    assert out[-1] == ("done", "ok")
    system = seen[0][0]["content"]
    assert system.startswith("[ABHI KA SAMAY") and len(system) <= think.SYSTEM_CHAR_CAP


def test_system_prompt_rules_are_never_truncated():
    """fit_messages cuts the END of the system prompt; the rules must fit with
    room left for memory, and memory is what gets cut."""
    worst = ("click the button in window type scroll battery dollar km brightness date "
             "coin download list reminder calendar yaad whatsapp email theme")
    base = think.SYSTEM_PROMPT_TEMPLATE.replace("{tool_list}", think._build_tool_list(worst))
    assert len(base) + 1000 < think.SYSTEM_CHAR_CAP
    full = think.build_system_prompt(base, "\n\n[Memory about Boss]:\n" + "m" * 50000)
    assert len(full) <= think.SYSTEM_CHAR_CAP
    assert full.startswith("[ABHI KA SAMAY") and "Now respond to Boss's message" in full
    msgs = think.fit_messages(full, [], "hi")
    assert "Now respond to Boss's message" in msgs[0]["content"]


def test_prompt_fits_even_when_every_tool_topic_matches(monkeypatch):
    """Absolute worst case: every topic group matches at once. The full
    descriptions are capped, the rest are names - still room for memory."""
    monkeypatch.setattr(think, "relevant_tools", lambda text: set(think.TOOL_SPECS))
    tool_list = think._build_tool_list("anything")
    base = think.SYSTEM_PROMPT_TEMPLATE.replace("{tool_list}", tool_list)
    assert len(base) + 1500 < think.SYSTEM_CHAR_CAP
    for name in ("finance_calc", "add_expense", "tell_joke", "clean_temp", "date_calc"):
        assert name in tool_list                      # every tool still reachable by name


@pytest.mark.parametrize("text,tool,args", [
    ("ek joke sunao", "tell_joke", {}),
    ("motivate karo", "motivational_quote", {}),
    ("koi fact batao", "fun_fact", {}),
    ("paheli pucho", "riddle", {}),
    ("7 ka pahada", "multiplication_table", {"number": 7}),
    ("200 rupaye chai pe kharch kiye", "add_expense", {"query": "200 rupaye chai pe kharch kiye"}),
    ("aaj kitna kharcha hua", "expense_report", {"period": "today"}),
    ("is mahine ka kharcha batao", "expense_report", {"period": "month"}),
    ("aakhri kharcha hatao", "undo_expense", {}),
    ("maine 2 glass paani piya", "log_habit", {"habit": "paani", "count": 2}),
    ("maine exercise kar li", "log_habit", {"habit": "exercise"}),
    ("aaj kitna paani piya", "habit_report", {"habit": "paani"}),
    ("roz 10 glass paani ka goal set karo", "set_habit_goal", {"habit": "paani", "goal": 10}),
    ("rahul ka birthday 5 march hai", "save_birthday", {"name": "rahul", "date": "5 march"}),
    ("mera birthday 12 june hai", "save_birthday", {"name": "Boss", "date": "12 june"}),
    ("rahul ka birthday kab hai", "list_birthdays", {"name": "rahul"}),
    ("aaj kiska birthday hai", "list_birthdays", {"name": ""}),
    ("15 august me kitne din baaki hain", "date_calc", {"query": "15 august me kitne din baaki hain"}),
    ("10 din baad kya date hogi", "date_calc", {"query": "10 din baad kya date hogi"}),
    ("christmas kab hai", "date_calc", {"query": "christmas kab hai"}),
    ("10 lakh ka loan 9% pe 5 saal emi", "finance_calc", {"query": "10 lakh ka loan 9% pe 5 saal emi"}),
    ("1200 ka bill 4 logon me baanto", "finance_calc", {"query": "1200 ka bill 4 logon me baanto"}),
    ("mera weight 70 kg height 5 feet 8 inch bmi", "bmi", {"query": "mera weight 70 kg height 5 feet 8 inch bmi"}),
    ("focus mode on karo", "focus_mode", {"action": "start"}),
    ("25 minute ka focus mode", "focus_mode", {"action": "start", "minutes": 25}),
    ("focus mode band karo", "focus_mode", {"action": "stop"}),
    ("eye care mode on karo", "set_reminder", {"text": fast_router.EYE_TEXT, "when": "har 20 minute"}),
    ("eye care off karo", "delete_reminder", {"text": "Aankhon ko aaram"}),
    ("pc slow kyun hai", "top_processes", {"by": "both"}),
    ("temp files saaf karo", "clean_temp", {}),
    ("dheere bolo", "set_voice_speed", {"speed": "slow"}),
    ("female voice karo", "set_voice", {"voice": "female"}),
])
def test_routes_new_features(text, tool, args):
    assert fast_router.route(text) == {"mode": "tool", "tool": tool, "args": args, "fast": True}


@pytest.mark.parametrize("text", [
    "diwali kab hai", "meri umar kitni hai", "pata nahi", "jawab batao", "mera bmi",
    "bill bharna hai", "rahul ka birthday kab tha pata hai", "anda",
    "mujhe 5000 kharch karne hain kya lu", "screen 2 hisse me split karo", "padhai ki 2 tip do",
])
def test_new_rules_leave_unclear_to_llm(text):
    assert fast_router.route(text) is None


def test_riddle_guess_routes_only_right_after_a_riddle():
    import fun_skills
    fun_skills.riddle()
    assert fast_router.route("jawab batao")["tool"] == "riddle_answer"
    assert fast_router.route("anda") == {"mode": "tool", "tool": "riddle_answer", "args": {"guess": "anda"}, "fast": True}
    fun_skills._riddle["current"] = None
    assert fast_router.route("anda") is None
