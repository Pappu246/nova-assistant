"""
NOVA Policy - sirf DANGEROUS actions pe confirmation.
Baaki sab auto-execute.
"""
import re
import time
import threading
import unicodedata

SAFE = "safe"
ASK = "ask"
BLOCK = "block"


# ---- SAFE: sab normal kaam (auto-execute) ----
SAFE_TOOLS = {
    "get_time", "get_weather",
    # skills.py - offline, nothing deleted or sent
    "calculate", "convert_units", "set_volume", "system_info", "set_brightness",
    "get_date", "set_timer", "open_settings",
    # extra_skills.py / lists.py - harmless everyday actions
    "world_time", "convert_currency", "coin_toss", "roll_dice", "random_number",
    "generate_password", "stopwatch", "network_status", "window_action", "set_theme",
    "daily_briefing", "open_latest_download", "list_add", "list_show", "list_remove",
    "delete_reminder", "read_clipboard", "help_features",
    "date_calc", "finance_calc", "bmi", "focus_mode",
    "add_expense", "expense_report", "undo_expense", "log_habit", "habit_report",
    "set_habit_goal", "save_birthday", "list_birthdays", "forget_birthday",
    "tell_joke", "motivational_quote", "fun_fact", "riddle", "riddle_answer",
    "multiplication_table", "top_processes", "set_voice_speed", "set_voice", "radio_toggle",
    "open_screenshots", "close_browser",
    "take_screenshot", "play_youtube", "play_spotify", "browse",
    "volume_up", "volume_down", "volume_mute", "volume_unmute", "toggle_mute",
    "mute", "unmute", "is_muted",
    "play_pause", "next_track", "prev_track",
    "copy_to_clipboard",
    "search_file", "web_search",
    "remember", "recall", "note", "list_notes",
    "set_reminder", "list_reminders",
    "vision_click", "smart_action",
    "click_text", "double_click_text", "right_click_text", "read_screen", "find_on_screen",
    "read_screen_full", "find_fullscreen",
    "close_app", "focus_window", "list_windows", "press_key",
    "youtube_search", "google_search", "open_url", "screenshot",
    "live_data", "live_news", "live_crypto", "live_stock", "live_weather",
    # WhatsApp message/reply: user decision - ek hi command pe DIRECT send, koi
    # confirmation nahi. Safety comms_agent me hai: explicit recipient, exact
    # chat-header verify ke baad hi Enter, aur "bhej diya" sirf verified send pe.
    "whatsapp_send", "whatsapp_reply",
    "whatsapp_call_end",  # SAFE: spoken confirmation would leak into the call
    "calendar_add", "calendar_list", "save_contact",
    # Semantic memory + mood
    "semantic_remember", "semantic_recall",
    "mood_history", "get_mood_history",
}

# ---- ui_* tools (Phase 2 App Control) - sab SAFE ----
_UI_TOOL_BASE = [
    "list_windows", "get_active_window", "focus_window", "list_controls",
    "find_element", "click_element", "double_click_element", "right_click_element",
    "type_in_field", "set_text", "get_text", "get_window_text",
    "press_key", "hotkey", "menu_click", "select_dropdown",
    "check_checkbox", "get_checkbox_state", "scroll", "drag_drop",
    "wait_for_window", "wait_for_element", "close_window",
    "minimize_window", "maximize_window", "get_element_info",
    "highlight_element", "screenshot_window",
    "read_window_text", "click_text", "read_screen", "find_text", "focus_app",
]
SAFE_TOOLS.update("ui_" + n for n in _UI_TOOL_BASE)

# ---- ASK: needs confirmation ----
# Boss's decision (Dec 2026): normal kaam bina puchhe. Confirmation SIRF un
# kaamon par jo wapas nahi hote ya kisi aur tak pahunchte hain.
ASK_TOOLS = {
    "lock_pc",
    "shutdown_pc",
    "send_email",   # email bhejne se pehle confirm karo
    "whatsapp_call",  # CALL FIX (NOVA): galti se call na lage - pehle confirm
    "calendar_delete", "clear_reminders", "forget",
    "list_clear", "sleep_pc", "empty_recycle_bin", "clean_temp",
    # Drag & drop can move files between folders/apps.
    "ui_drag_drop",
}

# ---- SAFE unless the arguments look risky (see _risky_args) ----
# Opening an app, typing and clicking are normal desktop work and run directly.
# They still ask once when the arguments point at something irreversible:
# an app given as a file path/URI, typed text that presses Enter, a button
# such as "Delete"/"Pay"/"Submit", or a destructive key combination.
CONDITIONAL_TOOLS = {
    "open_app", "type_text",
    "ui_type_in_field", "ui_set_text", "ui_press_key", "ui_hotkey",
    "ui_click_element", "ui_double_click_element", "ui_right_click_element",
    "ui_menu_click", "ui_select_dropdown", "ui_check_checkbox",
}

# open_app: a plain name ("notepad", "vs code", "steam") runs directly. A path,
# file name, URI or drive letter ("C:\\x\\y.exe", "setup.bat", "file:...")
# could start any file on the PC, so it asks first.
_OPEN_APP_RISKY = re.compile(r"[\\/:.%~]")
_OPEN_APP_MAX_LEN = 40

# Typed text containing a newline/tab presses Enter/Tab -> can submit a form or
# run a command in a terminal.
_SUBMIT_CHARS = re.compile(r"[\r\n\t]")

# Buttons/menu items/values whose click cannot be undone or reaches someone.
_RISKY_UI_WORDS = (
    "delete", "remove", "uninstall", "format", "erase", "wipe", "discard",
    "reset", "send", "submit", "pay", "payment", "purchase", "buy", "order",
    "checkout", "place order", "transfer", "confirm", "publish", "post",
    "sign out", "signout", "log out", "logout", "shutdown", "shut down",
    "restart", "empty recycle bin", "permanently",
    "hata", "hatao", "mita", "mitao", "bhejo", "kharido",
    "डिलीट", "हटाओ", "मिटाओ", "भेजो", "खरीदो",
)
_RISKY_UI_RE = re.compile(
    r"(?<![\w\u0900-\u097F])(" + "|".join(re.escape(w) for w in _RISKY_UI_WORDS)
    + r")(?![\w\u0900-\u097F])", re.IGNORECASE)

# Key presses that close/delete/lock without asking the app first.
_RISKY_KEYS = (
    "delete", "del", "shift+delete", "shift+del", "alt+f4", "ctrl+shift+delete",
    "ctrl+alt+delete", "ctrl+alt+del", "win+l",
)
# For key presses the window title is only where to act, not what happens.
_LOCATION_KEYS = {"window", "title", "app", "app_name"}

# ---- BLOCK patterns (hard block) ----
BLOCK_PATTERNS = [
    "rm -rf", "format c:", "del /f /s /q c:", "wipe", "delete_all",
]

_pending = {}
_lock = threading.Lock()

# STALE PENDING FIX (NOVA): purani confirmation zinda reh jati thi -
# NOVA "whatsapp kholna hai?" poochta, Boss "priyanshu ko call karo. haan."
# bolta, aur 'haan' match hoke PURANA open_app chal jata tha (call gayab).
# Ab pending 3 min me expire ho jati hai.
PENDING_TTL_SEC = 180


def _arg_strings(args, skip=()):
    if not isinstance(args, dict):
        return [str(args)] if args else []
    return [str(v) for k, v in args.items()
            if k not in skip and isinstance(v, (str, int, float))]


def _normal_key(text):
    return re.sub(r"\s*\+\s*", "+", str(text).strip().lower())


def _risky_args(tool_name, args):
    """True when a CONDITIONAL tool's arguments point at an irreversible action."""
    if args is not None and not isinstance(args, dict):
        return True
    args = args or {}
    if tool_name == "open_app":
        name = args.get("app_name", "")
        if not isinstance(name, str):
            return True
        name = name.strip()
        return bool(name) and (len(name) > _OPEN_APP_MAX_LEN
                               or bool(_OPEN_APP_RISKY.search(name)))
    if tool_name in ("type_text", "ui_type_in_field", "ui_set_text"):
        return any(_SUBMIT_CHARS.search(v) for v in _arg_strings(args))
    if tool_name in ("ui_press_key", "ui_hotkey"):
        values = _arg_strings(args, skip=_LOCATION_KEYS)
        keys = [_normal_key(v) for v in values]
        if isinstance(args.get("keys"), (list, tuple)):
            keys.append("+".join(_normal_key(k) for k in args["keys"]))
        return any(k in _RISKY_KEYS or k.endswith("+delete") or k.endswith("+del")
                   for k in keys)
    # Clicks, menus, dropdowns, checkboxes: look at what is being clicked/set
    # AND at the window title ("OK" inside a "Delete files" dialog deletes).
    return any(_RISKY_UI_RE.search(v) for v in _arg_strings(args))


# ---- Agent plans: typing that could send or run something ----
# Agent mode has no approval channel, so a plan that a single-step check would
# let through can still be dangerous as a whole: "open WhatsApp, type, Enter"
# sends a message to whatever chat is open (comms_agent's verified
# whatsapp_send is bypassed), and "open cmd, type, Enter" runs a command.
_PLAN_TYPING_TOOLS = {"type_text", "ui_type_in_field", "ui_set_text"}
_PLAN_KEY_TOOLS = {"press_key", "ui_press_key", "ui_hotkey", "hotkey", "smart_action"}
_PLAN_TARGET_TOOLS = {"open_app", "focus_window", "ui_focus_window", "focus_app",
                      "ui_focus_app", "ui_wait_for_window"}
_PLAN_SUBMIT_KEYS = re.compile(r"(?<![a-z])(enter|return|send|submit)(?![a-z])", re.IGNORECASE)
_PLAN_SENSITIVE_TARGETS = re.compile(
    r"(?<![a-z])(whatsapp|telegram|signal|discord|slack|teams|skype|zoom|gmail|"
    r"outlook|mail|instagram|messenger|facebook|twitter|linkedin|cmd|command prompt|"
    r"powershell|pwsh|terminal|wt|bash|wsl|run)(?![a-z])", re.IGNORECASE)

PLAN_CONFIRM_MESSAGE = (
    "Boss, agent mode mein type karke Enter dabana, ya WhatsApp/email/terminal "
    "jaisi app mein type karna bina confirmation nahi karta (galat chat ya "
    "command chal sakti hai). Seedha bolo, jaise 'Rahul ko whatsapp pe message "
    "karo hello'.")


def plan_requires_confirmation(plan):
    """True when an agent plan types AND then submits, or types into a
    messaging app / terminal. Single steps are checked by classify()."""
    steps = [s for s in (plan or []) if isinstance(s, dict)]
    if not any(str(s.get("tool", "")).strip().lower() in _PLAN_TYPING_TOOLS for s in steps):
        return False
    for s in steps:
        tool = str(s.get("tool", "")).strip().lower()
        args = s.get("args")
        values = " ".join(_arg_strings(args)) if args else ""
        if args is not None and not isinstance(args, dict):
            values = str(args)
        if isinstance(args, dict) and isinstance(args.get("keys"), (list, tuple)):
            values += " " + " ".join(str(k) for k in args["keys"])
        if tool in _PLAN_TYPING_TOOLS and _SUBMIT_CHARS.search(values):
            return True
        if tool in _PLAN_KEY_TOOLS and _PLAN_SUBMIT_KEYS.search(values):
            return True
        if (tool in _PLAN_TARGET_TOOLS or tool.startswith("ui_")) and \
                _PLAN_SENSITIVE_TARGETS.search(values):
            return True
    return False


def classify(tool_name, args=None):
    tool_name = (tool_name or "").strip().lower()

    if args:
        args_str = str(args).lower()
        for p in BLOCK_PATTERNS:
            if p in args_str:
                return BLOCK

    if tool_name in ASK_TOOLS:
        return ASK
    if tool_name in CONDITIONAL_TOOLS:
        return ASK if _risky_args(tool_name, args) else SAFE
    if tool_name in SAFE_TOOLS:
        return SAFE
    # Unknown tools, including unknown ui_* names, require confirmation.
    return ASK


def requires_confirmation(tool_name, args=None):
    return classify(tool_name, args) == ASK


def is_blocked(tool_name, args=None):
    return classify(tool_name, args) == BLOCK


def make_confirmation_message(tool_name, args):
    # Build friendly message that includes args details for test expectations
    if tool_name == "open_app":
        app = ""
        try:
            app = str(args.get("app_name", "")).strip() if isinstance(args, dict) else str(args)
        except Exception:
            app = str(args)
        return (app + " kholna hai?" if app else "App kholna hai?")
    if tool_name == "whatsapp_call":
        # CALL FIX (NOVA): call ka apna friendly confirm message
        contact, video = "", False
        try:
            a = args if isinstance(args, dict) else {}
            contact = str(a.get("contact") or a.get("name") or a.get("to") or "").strip()
            v = a.get("video", a.get("video_call", False))
            video = v if isinstance(v, bool) else str(v).strip().lower() in (
                "1", "true", "yes", "haan", "ha", "video")
        except Exception:
            pass
        kind = "video call" if video else "voice call"
        if contact:
            return f"{contact} ko WhatsApp {kind} lagana hai?"
        return f"WhatsApp {kind} lagana hai?"
    if tool_name == "type_text":
        txt = ""
        try:
            txt = str(args.get("text", "")).strip()[:30] if isinstance(args, dict) else ""
        except Exception:
            pass
        return (f"'{txt}' type karna hai?" if txt else "Type karna hai?")
    if tool_name == "calendar_delete":
        data = args if isinstance(args, dict) else {}
        title = str(data.get("title") or data.get("text") or "").strip()
        return f"'{title}' se match karne wale saare calendar events delete karne hain?"
    if tool_name == "clear_reminders":
        return "Saare reminders delete karne hain?"
    friendly = {
        "lock_pc": "PC lock karna hai?",
        "sleep_pc": "PC sleep me daalna hai?",
        "clean_temp": "Temp folder ki 1 din se purani files delete karni hain? (jagah khali hogi)",
        "empty_recycle_bin": "Recycle Bin khali karna hai? (files hamesha ke liye delete hongi)",
        "list_clear": "'" + str((args or {}).get("list", "todo") if isinstance(args, dict) else "todo")
                      + "' list poori khali karni hai?",
        "shutdown_pc": ("restart karna hai?" if "restart" in str(args).lower()
                        else "shutdown karna hai? (PC band hoga)"),
    }
    if tool_name in friendly:
        return friendly[tool_name]
    # Generic: include args if present so tests see details
    if args:
        return f"{tool_name} {args} chalana hai?"
    return friendly.get(tool_name, tool_name + " chalana hai?")


def set_pending(tool_name, args):
    with _lock:
        _pending["tool"] = tool_name
        _pending["args"] = args
        _pending["ts"] = time.time()


def get_pending():
    """Pending confirmation - PENDING_TTL_SEC se purani ho to expire + clear."""
    with _lock:
        if not _pending:
            return None
        ts = _pending.get("ts")
        if ts is not None:
            try:
                age = time.time() - float(ts)
            except Exception:
                age = 0.0
            if age > PENDING_TTL_SEC:
                _pending.clear()
                return None
        return dict(_pending)


def clear_pending():
    with _lock:
        _pending.clear()


def _clean_yesno_text(text):
    """Punctuation hatao taaki 'haan!', 'yes.', 'okey?' bhi match ho."""
    text = unicodedata.normalize("NFC", (text or "").lower().strip())
    # Retain combining marks used in Hindi rather than splitting words such as
    # "नहीं" into fragments. Punctuation still becomes a word separator.
    text = "".join(
        c if c == "_" or c.isalnum() or c.isspace()
        or unicodedata.category(c).startswith("M") else " "
        for c in text
    )
    return " ".join(text.split())


# STALE PENDING FIX (NOVA): "haan" akela confirmation hai, par
# "priyanshu ko call karo. haan." ek NAYA command hai - usme purani pending
# execute nahi honi chahiye. Isliye command wale patterns alag pehchano.
_CMD_PATTERNS = (
    "call kaato", "call kaat do", "kaato", "kaat do", "cut karo", "call cut",
    "call karo", "call lagao", "call kar do", "video call", "voice call",
    "phone karo", "kholo", "khol do", "open karo", "chala do",
    "message karo", "message bhejo", "bhejo", "send karo",
    "bajao", "chalao", "play karo",
    "search karo", "google karo", "dikhao", "banao",
    "band karo", "close karo", "type karo",
    "lagao", "laga do",
    "remind karo", "yaad dila",
)


def looks_like_command(text):
    """Text me koi action pattern hai? (cleaned/lowercase text pe match)"""
    t = _clean_yesno_text(text)
    if not t:
        return False
    return any(p in t for p in _CMD_PATTERNS)


def is_confirmation(text, pending=None):
    """Accept only an explicit, unambiguous approval, never a new command.

    `is_yes` is intentionally permissive for other callers; it must not be used
    as an authorization decision when unrelated words or a cancellation occur.
    """
    normalized = _clean_yesno_text(text)
    if not normalized or is_no(normalized) or looks_like_command(normalized):
        return False
    return normalized in _CONFIRM_WORDS


# Exactly these replies approve a pending action. Includes what Whisper writes
# for a spoken "haan" in Devanagari and (when it mistakes Hindi for Urdu) in
# Urdu script, so ONE spoken "haan" is enough.
_CONFIRM_WORDS = frozenset({
    "haan", "han", "ha", "haa", "haan ji", "haanji", "ha ji", "ji haan", "ji han",
    "ji", "yes", "yep", "yes please", "ok", "okay", "okey", "ok ji",
    "theek", "theek hai", "thik hai", "chalega", "sure", "bilkul",
    "kar do", "haan kar do", "kar do haan", "haan karo", "go ahead",
    "हाँ", "हां", "हा", "जी", "जी हाँ", "जी हां", "हाँ जी", "हां जी",
    "ठीक है", "हाँ कर दो", "हां कर दो", "कर दो", "ओके", "बिल्कुल",
    "ہاں", "ہاں جی", "جی", "جی ہاں",
})


# When the LLM itself asked "kya aap sure hain ...?" in chat mode and Boss
# answered "haan", the LLM then calls the tool and NOVA asked AGAIN (seen on
# Boss's PC: calendar delete needed two "haan"). The first "haan" already
# answered a question about exactly this action, so it counts - but only when
# that question names the action (and its target), never for a bare "haan"
# after an unrelated question.
_ACTION_WORDS = {
    "calendar_delete": ("delete", "hata", "hatao", "mita", "mitao", "remove", "nikal"),
    "clear_reminders": ("reminder", "reminders"),
    "forget": ("bhool", "bhula", "forget", "delete", "hata", "mita"),
    "send_email": ("email", "mail", "e-mail"),
    "whatsapp_call": ("call",),
    "shutdown_pc": ("shutdown", "shut down", "restart", "band", "bandh"),
    "lock_pc": ("lock",),
    "sleep_pc": ("sleep", "sula"),
    "empty_recycle_bin": ("recycle", "khali", "empty"),
    "list_clear": ("khali", "clear", "saaf", "empty", "delete"),
    "clean_temp": ("temp", "saaf", "clean", "delete"),
}
_ACTION_TARGET_KEYS = {
    "calendar_delete": ("title", "text"),
    "send_email": ("to",),
    "whatsapp_call": ("contact", "name", "to"),
}


def _last_assistant(history):
    for item in reversed(list(history or [])):
        if isinstance(item, dict) and item.get("role") == "assistant":
            return str(item.get("content") or "")
    return ""


def confirms_previous_question(user_message, tool_name, args, history):
    """True when `user_message` is a plain yes to NOVA's previous question and
    that question was about this same action (tool word + its target)."""
    words = _ACTION_WORDS.get(tool_name)
    if not words or not is_confirmation(user_message):
        return False
    question = _clean_yesno_text(_last_assistant(history))
    raw_question = _last_assistant(history).strip()
    if not question or not raw_question.endswith("?"):
        return False
    padded = " " + question + " "
    if not any((" " + _clean_yesno_text(w) + " ") in padded or
               re.search(r"(?<!\w)" + re.escape(w), question) for w in words):
        return False
    a = args if isinstance(args, dict) else {}
    for key in _ACTION_TARGET_KEYS.get(tool_name, ()):
        target = _clean_yesno_text(str(a.get(key) or ""))
        if target:
            return (" " + target + " ") in padded
    return tool_name not in _ACTION_TARGET_KEYS


def is_yes(text):
    text = _clean_yesno_text(text)
    if not text:
        return False
    words = set(text.split())
    exact_yes = {"haan", "han", "yes", "yep", "ok", "okay", "theek",
                 "ha", "haa", "chalega", "sure", "okey"}
    if words & exact_yes:
        return True
    phrases = ["kar do", "go ahead", "haan bolo", "haan kar", "theek hai"]
    return any(p in text for p in phrases)


def is_no(text):
    text = _clean_yesno_text(text)
    if not text:
        return False
    words = set(text.split())
    exact_no = {"nahi", "nah", "no", "nope", "cancel", "ruko", "chhodo",
                "mat", "never", "नहीं", "नही", "मत", "रुको", "ना", "naa",
                "نہیں", "نہی", "نا", "مت", "رکو"}
    if words & exact_no:
        return True
    phrases = ["mat karo", "band karo", "rehne do", "nahi chahiye",
               "do not", "don t"]
    return any(p in text for p in phrases)


if __name__ == "__main__":
    for t in ["open_app", "get_time", "chrome kholo",
              "shutdown_pc", "lock_pc", "vision_click",
              "browse", "type_text"]:
        print("  " + t.ljust(20) + " -> " + classify(t))
