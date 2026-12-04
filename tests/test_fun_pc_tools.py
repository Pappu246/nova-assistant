import os
import random
import time

import pytest

import fun_skills
import pc_tools


# ------------------------------------------------------------------ fun ---

def test_jokes_do_not_repeat_until_all_used():
    rng = random.Random(1)
    seen = [fun_skills.tell_joke(rng=rng) for _ in fun_skills.JOKES]
    assert len(set(seen)) == len(fun_skills.JOKES)
    assert fun_skills.tell_joke(rng=rng)                 # bag refills


def test_quote_and_fact():
    assert fun_skills.motivational_quote() in fun_skills.QUOTES
    assert fun_skills.fun_fact().startswith("Fun fact: ")


def test_riddle_guess_and_reveal():
    rng = random.Random(3)
    q = fun_skills.riddle(rng=rng)
    assert q.startswith("Paheli: ") and fun_skills.riddle_pending()
    _, ans, keys = fun_skills._riddle["current"]
    assert "ek baar aur" in fun_skills.riddle_answer({"guess": "zzz"})
    assert fun_skills.riddle_answer({"guess": "mera jawab " + keys[0]}).startswith("Sahi jawab")
    assert not fun_skills.riddle_pending()
    fun_skills.riddle(rng=rng)
    assert fun_skills.riddle_answer({"guess": "jawab batao"}).startswith("Jawab hai: ")
    assert "poochi hi nahi" in fun_skills.riddle_answer({})


def test_riddle_pending_expires(monkeypatch):
    fun_skills.riddle()
    monkeypatch.setitem(fun_skills._riddle, "asked", time.monotonic() - 200)
    assert fun_skills.riddle_pending() and not fun_skills.riddle_pending(max_age=90)


def test_pahada():
    assert fun_skills.multiplication_table({"number": 7}).startswith("7 ka pahada: 7 ekam 7, 7 dooni 14, 7 tiya 21")
    assert fun_skills.multiplication_table({"number": 7}).endswith("7 dahaam 70.")
    assert "Kiska" in fun_skills.multiplication_table({"number": "x"})
    assert "1000" in fun_skills.multiplication_table({"number": 0})


# ------------------------------------------------------- top_processes ---

def test_top_processes_groups_apps():
    rows = [("chrome.exe", 900 * 2**20, 10.0), ("chrome.exe", 700 * 2**20, 30.0),
            ("Code.exe", 500 * 2**20, 4.0), ("System Idle Process", 0, 700.0), ("python.exe", 100 * 2**20, 0.0)]
    out = pc_tools.top_processes({"by": "both"}, rows=rows, mem_percent=91, cpu_count=4)
    assert out.startswith("Sabse zyada RAM: Chrome 1.6 GB, VS Code 500 MB, Python (NOVA) 100 MB. Kul RAM use 91%.")
    assert "Sabse zyada CPU: Chrome 10%, VS Code 1%." in out
    assert "RAM kaafi bhari" in out
    assert "Idle" not in out


def test_top_processes_idle_cpu():
    out = pc_tools.top_processes({"by": "cpu"}, rows=[("a.exe", 1, 0.1)], mem_percent=40, cpu_count=8)
    assert out == "CPU abhi free hai."


# ----------------------------------------------------------- clean_temp ---

def _make(path, age_hours, now, size=10):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(b"x" * size)
    t = now - age_hours * 3600
    os.utime(path, (t, t))


def test_clean_temp_deletes_only_old_files(tmp_path):
    temp = tmp_path / "Temp"
    now = time.time()
    _make(str(temp / "old.tmp"), 48, now, 2 * 2**20)
    _make(str(temp / "sub" / "old2.log"), 30, now)
    _make(str(temp / "new.tmp"), 1, now)
    os.utime(str(temp / "sub"), (now - 40 * 3600, now - 40 * 3600))
    out = pc_tools.clean_temp({}, folder=str(temp), now=now)
    assert out.startswith("Temp saaf: 2 files hatayi, 2 MB jagah khali hui.")
    assert (temp / "new.tmp").exists() and not (temp / "old.tmp").exists()
    assert pc_tools.clean_temp({}, folder=str(temp), now=now) == "Temp folder pehle se saaf hai (purani files nahi mili)."


@pytest.mark.parametrize("folder", ["/", os.path.expanduser("~"), os.path.abspath(os.sep)])
def test_clean_temp_refuses_unsafe_folders(folder):
    assert "safe nahi" in pc_tools.clean_temp({}, folder=folder)


def test_clean_temp_refuses_non_temp_named_folder(tmp_path):
    docs = tmp_path / "Documents"
    docs.mkdir()
    (docs / "x.txt").write_text("keep")
    assert "safe nahi" in pc_tools.clean_temp({}, folder=str(docs), now=time.time() + 10 ** 6)
    assert (docs / "x.txt").exists()


def test_clean_temp_skips_symlinks(tmp_path):
    temp = tmp_path / "tmp"
    temp.mkdir()
    outside = tmp_path / "precious.txt"
    outside.write_text("keep")
    try:
        os.symlink(str(outside), str(temp / "link.txt"))
    except (OSError, NotImplementedError):
        pytest.skip("no symlinks")
    pc_tools.clean_temp({}, folder=str(temp), now=time.time() + 10 ** 6)
    assert outside.read_text() == "keep"


def test_clean_temp_requires_confirmation():
    import policy
    assert policy.classify("clean_temp", {}) == "ask"
    assert "Temp" in policy.make_confirmation_message("clean_temp", {})


# ------------------------------------------------------- voice settings ---

def test_voice_speed_and_voice_persist():
    assert pc_tools.edge_rate("+5%") == "+5%"
    assert pc_tools.set_voice_speed({"speed": "dheere"}) == "Theek hai Boss, ab main aaram se bolunga."
    assert pc_tools.edge_rate("+5%") == "-15%"
    pc_tools.set_voice_speed({"speed": "normal"})
    assert pc_tools.edge_rate("+5%") == "+5%"
    assert "Speed kaunsi" in pc_tools.set_voice_speed({"speed": "warp"})
    pc_tools.set_voice({"voice": "ladki"})
    assert pc_tools.edge_voice("hi-IN-MadhurNeural") == "hi-IN-SwaraNeural"
    pc_tools.set_voice({"voice": "male"})
    assert pc_tools.edge_voice("x") == "hi-IN-MadhurNeural"


def test_bad_settings_file_falls_back(tmp_path):
    with open(pc_tools.SETTINGS_PATH, "w") as f:
        f.write('{"edge_rate": "; rm -rf", "edge_voice": "evil"}')
    assert pc_tools.edge_rate("+5%") == "+5%"
    assert pc_tools.edge_voice("v") == "v"


def test_tts_modules_read_voice_settings():
    import pathlib
    root = pathlib.Path(pc_tools.__file__).parent
    for name in ("bolo.py", "rt_speak.py"):
        src = (root / name).read_text(encoding="utf-8")
        assert "pc_tools.edge_rate(" in src and "pc_tools.edge_voice(" in src


# ------------------------------------------------- repeat / standby / wiring ---

def test_repeat_and_standby_helpers():
    import fast_router as f
    for t in ("dobara bolo", "phir se bolo", "kya kaha", "repeat karo", "say that again"):
        assert f.wants_repeat(t), t
    for t in ("phir se gaana bajao", "dobara", "kya kahani hai"):
        assert not f.wants_repeat(t), t
    hist = [{"role": "user", "content": "time"}, {"role": "assistant", "content": "10 baje hain"},
            {"role": "user", "content": "x"}]
    assert f.last_reply(hist) == "10 baje hain" and f.last_reply([]) is None
    assert f.wants_standby("so jao") and f.wants_standby("good night nova")
    assert not f.wants_standby("pc ko sleep karo") and not f.wants_standby("laptop sleep mode me dalo")


def test_brain_repeats_last_reply_without_llm(monkeypatch):
    import brain
    monkeypatch.setattr(brain, "think", lambda *a, **k: pytest.fail("LLM called"))
    hist = [{"role": "assistant", "content": "Kal baarish hogi."}]
    assert brain.ask_nova("dobara bolo", history=hist) == "Kal baarish hogi."
    assert "kuch bola hi nahi" in brain.ask_nova("kya kaha", history=[])


def test_rt_brain_repeats_last_reply():
    import rt_brain
    out = list(rt_brain.stream_reply("phir se bolo", [{"role": "assistant", "content": "Haan Boss"}]))
    assert out[-1] == ("done", "Haan Boss")


def test_main_loops_use_standby_helper():
    import pathlib
    root = pathlib.Path(pc_tools.__file__).parent
    for name in ("main.py", "rt_main.py"):
        assert "fast_router.wants_standby(" in (root / name).read_text(encoding="utf-8")


def test_all_new_tools_registered_with_specs_and_policy():
    import policy
    import think
    import tools
    new = ["date_calc", "finance_calc", "bmi", "focus_mode", "add_expense", "expense_report", "undo_expense",
           "log_habit", "habit_report", "set_habit_goal", "save_birthday", "list_birthdays", "forget_birthday",
           "tell_joke", "motivational_quote", "fun_fact", "riddle", "riddle_answer", "multiplication_table",
           "top_processes", "clean_temp", "set_voice_speed", "set_voice"]
    for n in new:
        assert n in tools.TOOLS and n in think.TOOL_SPECS, n
        assert policy.classify(n, {}) == ("ask" if n == "clean_temp" else "safe"), n


def test_user_folder_prefers_onedrive_when_local_missing(tmp_path, monkeypatch):
    import tools
    od = tmp_path / "OneDrive"
    (od / "Desktop").mkdir(parents=True)
    monkeypatch.setattr(tools, "_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("OneDrive", str(od))
    assert tools._user_folder("Desktop") == str(od / "Desktop")
    (tmp_path / "home" / "Desktop").mkdir(parents=True)
    assert tools._user_folder("Desktop") == str(tmp_path / "home" / "Desktop")


def test_clean_temp_never_enters_linked_folders(tmp_path, monkeypatch):
    temp = tmp_path / "Temp"
    temp.mkdir()
    outside = tmp_path / "Photos"
    outside.mkdir()
    old = time.time() - 10 * 86400
    (outside / "family.jpg").write_text("keep")
    os.utime(str(outside / "family.jpg"), (old, old))
    (temp / "junction").mkdir()
    # Simulate a Windows junction: a real folder that _is_link reports as a link
    monkeypatch.setattr(pc_tools, "_is_link", lambda p: os.path.basename(p) == "junction")
    (temp / "junction" / "inside.txt").write_text("keep too")
    os.utime(str(temp / "junction" / "inside.txt"), (old, old))
    pc_tools.clean_temp({}, folder=str(temp))
    assert (temp / "junction" / "inside.txt").exists()
    assert (outside / "family.jpg").exists()
