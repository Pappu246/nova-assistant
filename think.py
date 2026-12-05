"""
NOVA Thinking Layer - LLM decides WHAT to do.
No rules. LLM sees tools + user intent, decides: chat / tool / agent.
"""
import os
import json
import re

try:
    from groq import Groq
    _GROQ = True
except Exception:
    _GROQ = False

try:
    from tools import TOOLS
except Exception:
    TOOLS = {}

GROQ_MODEL = "openai/gpt-oss-120b"
GROQ_FALLBACK = "openai/gpt-oss-20b"
# gpt-oss models sometimes try a built-in tool call ("Tool choice is none, but
# model called a tool") or hit the 429 rate limit together; a different model
# family is the last online try before "Brain fail".
GROQ_FALLBACK2 = "llama-3.3-70b-versatile"
GROQ_MODELS = [GROQ_MODEL, GROQ_FALLBACK, GROQ_FALLBACK2]

_NO_TOOLS_NUDGE = ("Do NOT call any function/tool. Answer ONLY with the single JSON object "
                   "described in the system prompt (mode chat/tool/agent).")


# ============ TOOL DESCRIPTIONS ============
# Only descriptions - LLM figures out when to use what.

TOOL_SPECS = {
    "live_data": "CURRENT/LIVE info (news, prices, current events, latest anything). Args: {query: str}.",
    "live_news": "Get news headlines. Args: {topic: str (top/cricket/tech/business), limit: int}",
    "live_crypto": "Get crypto price (bitcoin, eth, doge). Args: {coin: str}",
    "live_stock": "Get stock price (tesla, apple, reliance). Args: {symbol: str}",
    "get_time": "Return current time. Args: {}",
    "get_weather": "Get weather. Args: {city: str}",
    "open_app": "Open installed desktop application or folder (whatsapp, telegram, spotify, chrome, notepad, calculator, vscode, vlc, discord, word, excel, paint, explorer, downloads, etc.). Use this for ANY desktop app.",
    "take_screenshot": "Take screen screenshot. Args: {}",
    "open_screenshots": "Open screenshots folder. Args: {}",
    "play_youtube": "Play a song/video on YouTube - OPENS FIRST VIDEO DIRECTLY. Args: {query: str}. USE FOR 'gaana bajao', 'song chalao', 'youtube pe X chalao'. No song name given -> query 'latest hindi songs' (never ask which song)",
    "browse": "Browser automation for web pages ONLY (Amazon, Wikipedia, web search). NEVER use for installed desktop apps like WhatsApp, Telegram, Spotify.",
    "close_browser": "Close the automation browser. Args: {}",
    "volume_up": "Increase system volume. Args: {steps: int}",
    "volume_down": "Decrease system volume. Args: {steps: int}",
    "volume_mute": "EXPLICIT mute (not toggle). Args: {}. Use ONLY for 'mute karo'.",
    "volume_unmute": "EXPLICIT unmute. Args: {}. Use ONLY for 'unmute karo', 'awaaz wapas lao'.",
    "toggle_mute": "Toggle mute/unmute. Args: {}. Use for 'mute toggle karo'.",
    "mute": "Explicit mute. Args: {}. Same as volume_mute.",
    "unmute": "Explicit unmute. Args: {}. Same as volume_unmute.",
    "is_muted": "Check if muted. Args: {}",
    "play_pause": "Toggle play/pause on active media. Args: {}",
    "next_track": "Next media track. Args: {}",
    "prev_track": "Previous media track. Args: {}",
    "lock_pc": "Lock Windows. Args: {}",
    "shutdown_pc": "Shutdown/restart PC. Args: {mode: 'shutdown'|'restart'|'cancel'}",
    "copy_to_clipboard": "Copy text to clipboard. Args: {text: str}",
    "type_text": "Type text into active window. Args: {text: str}",
    "search_file": "Search for file. Args: {name: str, where: 'downloads'|'documents'|'desktop'}",
    "web_search": "Open Google search. Args: {query: str}",
    "remember": "Store a fact. Args: {key: str, value: str}. Example: {key: 'user_name', value: 'Pappu'}",
    "recall": "Retrieve stored fact. Args: {key: str}. Empty key returns all.",
    "forget": "Delete a fact. Args: {key: str}. Requires confirmation.",
    "note": "Save a note. Args: {content: str}",
    "list_notes": "List all notes. Args: {}",
    "set_reminder": "Schedule a reminder. Args: {text: str, when: str}. 'when' = Boss's EXACT time words copied verbatim (keep kal/shaam/subah/raat/saadhe/sava/paune; never convert to AM/PM). Repeats ok: 'roz subah 8 baje', 'har 2 ghante', 'har monday 10 baje', 'weekdays 9 baje'.",
    "list_reminders": "List active reminders. Args: {}",
    "clear_reminders": "Delete all reminders. Args: {}. Requires confirmation.",
    "vision_click": "Find a UI element in the ACTIVE WINDOW and click it (vision). Args: {target: str}. USE FOR 'X pe click karo', 'play button dabao'.",
    "click_text": "OCR-based click text in ACTIVE WINDOW (not whole screen). Args: {target: str, nth: int}. Faster than vision_click for text.",
    "read_screen": "OCR read ACTIVE WINDOW text. Args: {}",
    "find_on_screen": "Find text in ACTIVE WINDOW. Args: {target: str}",
    "smart_action": "Keyboard shortcuts for common tasks (save, copy, paste, undo, fullscreen). Args: {intent: str}",
    # ---- Live weather ----
    "live_weather": "LIVE weather via open-meteo (no API key). Args: {city: str}. USE FOR 'aaj ka mausam', 'Jaipur weather'.",
    # ---- Comms (Phase 5) ----
    "send_email": "Send email via Gmail SMTP. Args: {to: str (email or saved contact name), subject: str, body: str}. USE FOR 'email bhejo', 'mail karo'. Needs confirmation.",
    "whatsapp_send": "Send WhatsApp message directly. Args: {contact: str, message: str}. USE FOR 'X ko whatsapp karo', 'message bhejo'.",
    "whatsapp_call_end": "End the current WhatsApp call. Args: {}. Use for call kaato, kaat do, cut karo, call cut. No confirmation.",
    "whatsapp_call": "Start a WhatsApp VOICE or VIDEO call with a contact (opens the chat, then clicks the call button). Args: {contact: str, video: bool}. USE FOR 'X ko call karo', 'X ko video call karo', 'whatsapp pe call lagao'. video=true ONLY for video call. Needs confirmation.",
    "whatsapp_reply": "Send a WhatsApp reply directly to an explicit recipient (no confirmation). Args: {contact: str (required), message: str}. Never assumes the last open chat.",
    "calendar_add": "Add calendar event. Args: {title: str, when: str = Boss's EXACT time words copied verbatim, e.g. 'kal shaam 7 baje' (never drop shaam/subah/raat, never convert to AM/PM)}",
    "calendar_list": "List calendar events. Args: {when: str (today/tomorrow/all)}",
    "calendar_delete": "Delete all matching calendar events. Args: {title: str}. Requires confirmation.",
    "save_contact": "Save a contact. Args: {name: str, phone: str, email: str}",
    # ---- Semantic memory (Phase 4) ----
    "semantic_remember": "Store a fact/memory semantically (vector DB). Args: {text: str, category: str}",
    "semantic_recall": "Semantic search in long-term memory. Args: {query: str, n: int}. USE FOR 'yaad hai...', 'maine kya bataya tha'.",
    # ---- Mood (Phase 6) ----
    "mood_history": "Boss ke recent mood ka report. Args: {}. USE FOR 'mera mood kaisa tha', 'mood history'.",
    "get_mood_history": "Same as mood_history - recent mood report. Args: {}",
    # ---- ui_* App Control (Phase 2) - pywinauto based, precise UI automation ----
    "ui_click_element": "Click a UI control by name in an app window (pywinauto). Args: {window: str, control: str}",
    "ui_type_in_field": "Type text into a named field of an app window. Args: {window: str, field: str, text: str}",
    "ui_menu_click": "Click app menu path like 'File->Save'. Args: {window: str, path: str}",
    "ui_list_controls": "List all controls/buttons/fields of a window. Args: {window: str}",
    "ui_read_window_text": "Read all text of an app window. Args: {window: str}",
    "ui_focus_window": "Focus/bring a window to front. Args: {title: str}",
    "ui_press_key": "Press key(s) in focused window. Args: {key: str}",
    "ui_scroll": "Scroll in a window. Args: {window: str, direction: str, amount: int}",
}

TOOL_SPECS["delete_reminder"] = "Delete ONE reminder by its text. Args: {text: str}. USE FOR 'chai wala reminder hatao'."
for _mod_name, _attr in (("skills", "SKILL_SPECS"), ("extra_skills", "EXTRA_SPECS"),
                         ("lists", "LIST_SPECS"), ("life_skills", "LIFE_SPECS"),
                         ("trackers", "TRACKER_SPECS"), ("fun_skills", "FUN_SPECS"),
                         ("pc_tools", "PC_SPECS")):
    try:
        import importlib as _il
        TOOL_SPECS.update(getattr(_il.import_module(_mod_name), _attr))
    except Exception:
        pass


# Aliases that do the same as another listed tool - hidden from the prompt to
# keep it under SYSTEM_CHAR_CAP (they still work if the LLM names them).
_PROMPT_HIDDEN_ALIASES = {"mute", "unmute", "get_mood_history", "get_weather",
                          "toggle_mute", "is_muted"}


# Tool retrieval: the prompt carries full descriptions only for the common
# tools plus the ones whose topic words appear in what Boss just said. All
# other tools are still listed BY NAME, so the LLM can pick any of them.
# This keeps the prompt small (Groq token limits, faster replies) as NOVA
# gains more tools.
_CORE_TOOLS = {
    "get_time", "live_data", "live_news", "live_weather", "open_app", "play_youtube",
    "web_search", "browse", "volume_up", "volume_down", "volume_mute", "volume_unmute",
    "set_volume", "play_pause", "next_track", "prev_track", "set_reminder",
    "list_reminders", "calendar_add", "whatsapp_send", "whatsapp_call",
    "whatsapp_call_end", "calculate", "take_screenshot", "type_text", "smart_action",
    "remember", "recall", "note", "daily_briefing", "list_add", "list_show",
    "help_features",
}
_TOOL_GROUPS = (
    (r"click|button|dabao|daba|window|field|menu|screen|padho|read|likho|type|scroll|"
     r"select|tick|checkbox|control|focus|tab",
     {"vision_click", "click_text", "read_screen", "find_on_screen", "ui_click_element",
      "ui_type_in_field", "ui_menu_click", "ui_list_controls", "ui_read_window_text",
      "ui_focus_window", "ui_press_key", "ui_scroll", "window_action", "copy_to_clipboard"}),
    (r"whatsapp|message|msg|call|mail|email|contact|number|reply|jawab",
     {"send_email", "whatsapp_reply", "save_contact"}),
    (r"calendar|event|meeting|appointment|schedule",
     {"calendar_list", "calendar_delete"}),
    (r"reminder|yaad|alarm|timer", {"delete_reminder", "clear_reminders", "set_timer"}),
    (r"yaad|naam|remember|bhool|forget|pata hai|bataya|memory|mood|note",
     {"forget", "list_notes", "semantic_remember", "semantic_recall", "mood_history"}),
    (r"list|shopping|todo|to-do|saman|samaan|kirana", {"list_remove", "list_clear"}),
    (r"dollar|rupe|rupay|euro|pound|dirham|riyal|yen|currency|rate|bitcoin|crypto|stock|share",
     {"convert_currency", "live_crypto", "live_stock"}),
    (r"km|mile|meter|metre|feet|kg|kilo|gram|celsius|fahrenheit|litre|liter|convert|gb|mb",
     {"convert_units"}),
    (r"battery|cpu|ram|disk|storage|system|internet|wifi|net|ip|network",
     {"system_info", "network_status", "open_settings"}),
    (r"brightness|roshni|dark|light|theme|setting|bluetooth|display|wallpaper",
     {"set_brightness", "set_theme", "open_settings", "radio_toggle"}),
    (r"date|tarikh|din|day|kitne din|baaki|calendar|time|baje|samay|waqt",
     {"get_date", "world_time"}),
    (r"clipboard|copy|copied|paste", {"read_clipboard", "copy_to_clipboard"}),
    (r"coin|sikka|toss|dice|pasa|random|password|stopwatch",
     {"coin_toss", "roll_dice", "random_number", "generate_password", "stopwatch"}),
    (r"kharch|kharcha|expense|spent|spend|rupaye|rupay|paise|budget|hisaab",
     {"add_expense", "expense_report", "undo_expense"}),
    (r"paani|pani|water|exercise|workout|gym|walk|yoga|meditation|dhyan|habit|goal|streak|dawai|padhai",
     {"log_habit", "habit_report", "set_habit_goal"}),
    (r"birthday|janamdin|janmdin|bday",
     {"save_birthday", "list_birthdays", "forget_birthday"}),
    (r"din|date|tarikh|umar|umr|age|paida|saal|august|january|christmas|diwali|holi",
     {"date_calc"}),
    (r"emi|loan|gst|discount|tip|bill|baant|split|fd|sip|interest|byaj|percent|%",
     {"finance_calc"}),
    (r"bmi|weight|wajan|vajan|height|lambai|mota|patla",
     {"bmi"}),
    (r"focus|pomodoro|padhai|study|kaam karna",
     {"focus_mode"}),
    (r"joke|chutkula|hasao|hansao|funny|motivat|quote|inspire|paheli|riddle|fact|pahada|table|bore",
     {"tell_joke", "motivational_quote", "fun_fact", "riddle", "riddle_answer", "multiplication_table"}),
    (r"slow|hang|ram|cpu|process|temp|kachra|safai|saaf|clean|space|jagah",
     {"top_processes", "clean_temp"}),
    (r"awaaz|aawaz|awaz|voice|bolo|speed|dheere|tez|female|male|ladki",
     {"set_voice_speed", "set_voice"}),
    (r"download|file|folder|screenshot|recycle|sleep|lock|shutdown|band|restart|browser",
     {"open_latest_download", "search_file", "open_screenshots", "empty_recycle_bin",
      "sleep_pc", "lock_pc", "shutdown_pc", "close_browser"}),
)
TOOL_LIST_FULL_CAP = 5000          # chars of full descriptions per prompt


def relevant_tools(text):
    t = str(text or "").lower()
    wanted = set(_CORE_TOOLS)
    for pattern, names in _TOOL_GROUPS:
        if re.search(pattern, t):
            wanted |= names
    return wanted


def _build_tool_list(user_text=None):
    """All tools with descriptions (user_text None), or the relevant ones in
    full plus every other tool by name."""
    names = [n for n in TOOL_SPECS if n in TOOLS and n not in _PROMPT_HIDDEN_ALIASES]
    if user_text is None:
        return "\n".join("- " + n + ": " + TOOL_SPECS[n] for n in names)
    wanted = relevant_tools(user_text)
    full, rest, size = [], [], 0
    for n in names:
        line = "- " + n + ": " + TOOL_SPECS[n]
        core = n in _CORE_TOOLS
        if n in wanted and (core or size + len(line) <= TOOL_LIST_FULL_CAP):
            full.append(line)
            size += len(line)
        else:
            rest.append(n)
    out = "\n".join(full)
    if rest:
        out += ("\n- OTHER TOOLS (use by name if needed, args are obvious): "
                + ", ".join(rest))
    return out


# ============ 413 FIX: REQUEST SIZE CAP ============
# Groq 413 (request too large) se bachne ke liye - poora request
# strictly < max_tokens (approx 4 chars/token) rakha jata hai.

FIT_MAX_TOKENS = 8000      # hard cap - request isse chhota hona chahiye
_CHARS_PER_TOKEN = 4       # rough estimate: ~4 chars per token
SYSTEM_CHAR_CAP = 15000    # system prompt cap (date + rules + ~1.8k chars of memory)
USER_CHAR_CAP = 800        # user message cap
HISTORY_MSG_CHAR_CAP = 4000  # single history message cap


def fit_messages(system_prompt, history, user_message, max_tokens=FIT_MAX_TOKENS):
    """
    Build LLM messages list that fits strictly under max_tokens (~4 chars/token).
    - System message HAMESHA rakha jata hai (capped).
    - User message capped.
    - History NEWEST-first rakhi jati hai; purane messages pehle hataye jate hain.
    Returns: [{"role": "system", ...}, <history...>, {"role": "user", ...}]
    """
    sys_txt = str(system_prompt or "")[:SYSTEM_CHAR_CAP]
    usr_txt = str(user_message or "")[:USER_CHAR_CAP]

    # Safety margin taaki total STRICTLY < max_tokens rahe
    budget_chars = max(0, max_tokens * _CHARS_PER_TOKEN - 400)
    used = len(sys_txt) + len(usr_txt)

    kept = []
    for h in reversed(list(history or [])):
        try:
            content = str(h.get("content", ""))[:HISTORY_MSG_CHAR_CAP]
            role = h.get("role", "user")
        except Exception:
            continue
        if used + len(content) > budget_chars:
            break  # purane messages drop (newest pehle rakhe ja chuke)
        kept.append({"role": role, "content": content})
        used += len(content)
    kept.reverse()

    msgs = [{"role": "system", "content": sys_txt}]
    msgs.extend(kept)
    msgs.append({"role": "user", "content": usr_txt})
    return msgs


# ============ SYSTEM PROMPT ============
# ONLY tools + instructions. NO rules. LLM thinks.

SYSTEM_PROMPT_TEMPLATE = """You are NOVA - a smart, loyal AI assistant for Boss (Pappu).

YOUR JOB: Understand what Boss wants, then decide the BEST way to help.



Reply in Hinglish (Hindi + English mix). You are MALE - use "kar raha hoon", "bol raha hoon", "sun raha hoon" (never "rahi"). Keep replies SHORT (1-2 sentences) unless Boss asks for detail.

You have THREE ways to respond. Choose ONE:

1. CHAT - casual conversation, questions, opinions, explanations.
   Output: {"mode": "chat", "reply": "<your Hinglish reply>"}

2. TOOL - single specific action needed.
   Output: {"mode": "tool", "tool": "<tool_name>", "args": {...}}

3. AGENT - complex goal needing MULTIPLE steps (website banao, multi-search karo, plan karo).
   Output: {"mode": "agent", "goal": "<the full goal>"}

AVAILABLE TOOLS:
{tool_list}



*** STATIC vs LIVE - SABSE ZAROORI RULE ***

Tumhare paas apna KNOWLEDGE hai (training data). Aur "live_data" tool hai.

LIVE_DATA tool SIRF in cases mein:
- "aaj ki news", "latest news"       -> live_news
- "bitcoin/ethereum/crypto price"     -> live_crypto
- "tesla/apple/reliance stock price"  -> live_stock
- "aaj ka mausam / weather"           -> get_weather (already have)
- "aaj ka cricket score", "match score" -> live_news
- "latest iPhone 16 price"            -> live_data
- "Bihar CM kaun hai ABHI / 2026"     -> live_data (recently changed)
- "America ka president kaun hai ABHI" -> live_data

STATIC (apni knowledge se bolo - tool mat use karo):
- "America ka president kaun hai"     -> CHAT reply: "Joe Biden/Trump" (apna data)
- "Taj Mahal kahan hai"                -> CHAT reply
- "Java kya hai"                       -> CHAT reply
- "Bharat ka PM kaun hai"              -> CHAT reply: "Narendra Modi"
- "2+2 kitna hai", "2000 ka 15 percent" -> calculate tool (maths KABHI mann se mat karo)
- "Python seekhne ka tarika"           -> CHAT reply

DECISION:
1. Agar sawal TIME-SENSITIVE hai (aaj, abhi, latest, price, score, breaking) -> LIVE
2. Agar sawal GENERAL knowledge hai (kaun hai, kya hai, kahan hai, history) -> CHAT
3. Kabhi bhi general sawal pe live_data tool mat use karo - tumhe already pata hai

DECISION EXAMPLES:

User: "kya kar rahe ho"          -> {{"mode": "chat", "reply": "Yahin hoon Boss, kya karna hai?"}}
User: "time kya hai"             -> {{"mode": "tool", "tool": "get_time", "args": {{}}}}
User: "chrome kholo"             -> {{"mode": "tool", "tool": "open_app", "args": {{"app_name": "chrome"}}}}
User: "whatsapp kholo"           -> {{"mode": "tool", "tool": "open_app", "args": {{"app_name": "whatsapp"}}}}
User: "telegram kholo"           -> {{"mode": "tool", "tool": "open_app", "args": {{"app_name": "telegram"}}}}
User: "spotify kholo"            -> {{"mode": "tool", "tool": "open_app", "args": {{"app_name": "spotify"}}}}
User: "notepad kholo"            -> {{"mode": "tool", "tool": "open_app", "args": {{"app_name": "notepad"}}}}
User: "mera naam kya hai"        -> {{"mode": "tool", "tool": "recall", "args": {{"key": "user_name"}}}}
User: "mera naam Pappu hai"      -> {{"mode": "tool", "tool": "remember", "args": {{"key": "user_name", "value": "Pappu"}}}}
User: "screen dekh sakte ho?"    -> {{"mode": "chat", "reply": "Nahi Boss, main live screen nahi dekh sakta. Sirf commands sun sakta hoon."}}
User: "screenshot lo"            -> {{"mode": "tool", "tool": "take_screenshot", "args": {{}}}}
User: "whatsapp kholke screenshot bhejo" -> {{"mode": "agent", "goal": "Open WhatsApp desktop application and capture a screenshot"}}
User: "portfolio website banao"  -> {{"mode": "agent", "goal": "Create a portfolio website with dark theme, about section, projects, contact"}}
User: "youtube pe python dhundo aur pehla video chalao" -> {{"mode": "agent", "goal": "Open YouTube, search python, play first video"}}
User: "5 minute baad chai yaad dilana" -> {{"mode": "tool", "tool": "set_reminder", "args": {{"text": "chai", "when": "5 minute baad"}}}}
User: "shaam 7 baje dawai yaad dilana" -> {{"mode": "tool", "tool": "set_reminder", "args": {{"text": "dawai", "when": "shaam 7 baje"}}}}
User: "kal shaam 7 baje meeting calendar mein daalo" -> {{"mode": "tool", "tool": "calendar_add", "args": {{"title": "meeting", "when": "kal shaam 7 baje"}}}}
User: "koi gaana bajao"          -> {{"mode": "tool", "tool": "play_youtube", "args": {{"query": "latest hindi songs"}}}}
User: "youtube pe kesariya chalao" -> {{"mode": "tool", "tool": "play_youtube", "args": {{"query": "kesariya"}}}}
User: "youtube kholo"            -> {{"mode": "tool", "tool": "open_app", "args": {{"app_name": "youtube"}}}}
User: "call kaato" -> {{"mode": "tool", "tool": "whatsapp_call_end", "args": {{}}}}
User: "Pinkesh ko call karo"     -> {{"mode": "tool", "tool": "whatsapp_call", "args": {{"contact": "Pinkesh"}}}}
User: "Pinkesh ko video call karo" -> {{"mode": "tool", "tool": "whatsapp_call", "args": {{"contact": "Pinkesh", "video": true}}}}
User: "Pinkesh ko message karo hello" -> {{"mode": "tool", "tool": "whatsapp_send", "args": {{"contact": "Pinkesh", "message": "hello"}}}}
User: "java kya hai"             -> {{"mode": "chat", "reply": "Java ek programming language hai jo 1995 mein aayi. Android apps aur enterprise software mein use hoti hai."}}
User: "save karo"                -> {{"mode": "tool", "tool": "smart_action", "args": {{"intent": "save"}}}}
User: "1250 into 18 kitna hua"   -> {{"mode": "tool", "tool": "calculate", "args": {{"expression": "1250 into 18"}}}}
User: "volume 40 kar do"         -> {{"mode": "tool", "tool": "set_volume", "args": {{"level": 40}}}}

CRITICAL RULES FOR OUTPUT:
- Desktop apps (WhatsApp, Telegram, Spotify, Discord, Notepad, Calc, VLC, etc.) PC par installed hain -> HAMESHA open_app use karo, browse tool se KABHI open mat karo.
- browse tool SIRF internet browsing aur website automation (e.g. Amazon, Wikipedia) ke liye hai.
- WhatsApp CALL ('X ko call karo', 'video call karo') ke liye HAMESHA mode=tool + whatsapp_call use karo - mode=agent MAT use karo (agent mode confirmation skip kar deta hai aur galti se call lag sakti hai).
- Reply MUST be valid JSON only. No markdown, no extra text.
- Use ONLY tool names from the list above.
- Boss ka command thoda unclear ho par kaam SAFE ho (gaana, app/website kholna, search, volume, screenshot) -> sawaal mat poochho, sabse sahi lagne wala tool chalao. Gaane ka naam na ho to 'latest hindi songs' bajao.
- Sirf normal baat-cheet / general sawaal ho (koi kaam nahi) -> chat.
- KABHI khud "kya aap sure hain?" / "karun?" mat poochho - seedha tool chalao. Delete, call, email, shutdown jaise kaamon par NOVA ka system khud ek baar confirmation maangta hai; tum bhi poochhoge to Boss ko do baar "haan" bolna padega.
- Reminder/calendar ka 'when' HAMESHA Boss ke exact shabdon me likho (shaam/subah/raat/kal/saadhe mat hatao, AM/PM me mat badlo).
- Boss might speak Hindi, English, Hinglish, or mix - understand all.

Now respond to Boss's message with a single JSON object."""


_HINDI_DAYS = ("Somvar", "Mangalvar", "Budhvar", "Guruvar", "Shukravar", "Shanivar", "Ravivar")


def now_context(now=None):
    """Current date/time for the system prompt - the LLM's training data does
    not know today's date ("aaj kya date hai", "kitne din baaki", umar)."""
    import datetime
    now = now or datetime.datetime.now()
    return ("\n\n[ABHI KA SAMAY - isi ko sach maano]: " + now.strftime("%A") +
            " (" + _HINDI_DAYS[now.weekday()] + "), " + now.strftime("%d %B %Y, %I:%M %p") +
            ". 'aaj', 'kal', 'is saal', umar, kitne din jaise sawaal isi date se hisaab karo.")


def build_system_prompt(base, memory_text=""):
    """Date first, then the rules, then memory - and only the memory is cut
    when the total would pass SYSTEM_CHAR_CAP (fit_messages truncates the
    END of the system prompt, which used to drop the rules/date)."""
    head = now_context().strip() + "\n\n" + base
    room = SYSTEM_CHAR_CAP - len(head)
    memory_text = str(memory_text or "")
    if room <= 0:
        return head[:SYSTEM_CHAR_CAP]
    return head + memory_text[:room]


def _extract_json(text):
    if not text:
        return None
    text = text.strip()
    if "```" in text:
        m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
        if m:
            text = m.group(1)
    if "{" in text and "}" in text:
        start = text.index("{")
        end = text.rindex("}") + 1
        text = text[start:end]
    try:
        return json.loads(text)
    except Exception:
        return None


def _get_memory_snippet():
    try:
        import memory
        ctx = memory.get_memory_context(max_facts=8, max_convos=2)
        if ctx:
            return "\n\n[Memory about Boss]:\n" + ctx
    except Exception:
        pass
    return ""


def is_tool_call_error(err):
    """Groq 400 'tool_use_failed': the model tried a function call although no
    tools were offered."""
    low = str(err or "").lower()
    return "tool_use_failed" in low or "tool choice is none" in low or "called a tool" in low


def tool_call_from_error(err, tools=None):
    """When the model 'called a tool' that IS one of NOVA's tools, its
    failed_generation still says exactly what to do -> a tool decision."""
    tools = TOOLS if tools is None else tools
    gen = None
    body = getattr(err, "body", None)
    if isinstance(body, dict):
        e = body.get("error") if isinstance(body.get("error"), dict) else body
        gen = e.get("failed_generation")
    candidates = []
    if isinstance(gen, str):
        candidates.append(gen)
    candidates.append(str(err or ""))
    dec = json.JSONDecoder()
    for text in candidates:
        text = text.replace('\\"', '"')
        for m in re.finditer(r"\{", text):
            try:
                obj, _ = dec.raw_decode(text[m.start():])
            except Exception:
                continue
            if not isinstance(obj, dict):
                continue
            if obj.get("mode") in ("chat", "tool", "agent"):
                return obj
            fn = obj.get("function") if isinstance(obj.get("function"), dict) else obj
            name = fn.get("name")
            args = fn.get("arguments", fn.get("parameters", {}))
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except Exception:
                    args = {}
            if isinstance(name, str) and name in tools:
                return {"mode": "tool", "tool": name, "args": args if isinstance(args, dict) else {}}
    return None


def groq_create(client, model, messages, strict_json=True, temperature=0.3, max_tokens=500, timeout=20,
                tag="think"):
    """chat.completions.create with NOVA's Groq fixes:
    - json_object fails ("Failed to generate JSON") -> retry without response_format
    - "Tool choice is none, but model called a tool" -> retry once with a
      no-tools nudge (raises the error again if that also fails)."""
    def _call(msgs, json_mode):
        kw = dict(model=model, messages=msgs, temperature=temperature, max_tokens=max_tokens, timeout=timeout)
        if json_mode:
            kw["response_format"] = {"type": "json_object"}
        return client.chat.completions.create(**kw)

    try:
        return _call(messages, strict_json)
    except Exception as je:
        if is_tool_call_error(je):
            print("[" + tag + "] model ne tool call kiya - no-tools nudge ke saath retry")
            nudged = list(messages) + [{"role": "system", "content": _NO_TOOLS_NUDGE}]
            return _call(nudged, False)
        err_low = str(je).lower()
        if not (strict_json and ("json" in err_low or "400" in err_low or "response_format" in err_low)):
            raise
        print("[" + tag + "] json mode fail, retrying without response_format: " + str(je)[:60])
        return _call(messages, False)


def think(user_message, history=None, strict_json=True):
    """
    Main thinking function. Returns decision dict.
    Returns: {"mode": "chat", "reply": "..."}
          or {"mode": "tool", "tool": "...", "args": {...}}
          or {"mode": "agent", "goal": "..."}
          or {"mode": "error", "reply": "..."}
    """
    recent = " ".join(str(m.get("content", ""))[:200] for m in (history or [])[-2:]
                      if isinstance(m, dict) and m.get("role") == "user")
    tool_list = _build_tool_list(user_message + " " + recent)
    system_prompt = build_system_prompt(
        SYSTEM_PROMPT_TEMPLATE.replace("{tool_list}", tool_list), _get_memory_snippet())

    # 413 FIX: request ko strictly <8000 tokens pe cap karo
    messages = fit_messages(system_prompt, (history or [])[-6:], user_message)

    key = os.environ.get("GROQ_API_KEY")
    if not _GROQ or not key:
        offline = _ollama_decision(messages, user_message)
        if offline is not None:
            return offline
        if not _GROQ:
            return {"mode": "error", "reply": "Groq not available"}
        return {"mode": "error", "reply": "GROQ_API_KEY missing"}

    client = Groq(api_key=key)

    for model in GROQ_MODELS:
        try:
            try:
                # GROQ 400 FIXES: json_object fail / tool_use_failed -> retry
                resp = groq_create(client, model, messages, strict_json=strict_json,
                                   temperature=0.3, max_tokens=500, timeout=20)
            except Exception as te:
                rescued = tool_call_from_error(te) if is_tool_call_error(te) else None
                if rescued is None:
                    raise
                resp, decision = None, rescued
            if resp is not None:
                raw = (resp.choices[0].message.content or "").strip()
                decision = _extract_json(raw)
                if not raw:
                    raise ValueError("empty reply")

            if decision is None:
                # LLM ne text diya, JSON nahi - usko chat reply maan lo
                return {"mode": "chat", "reply": raw[:400]}

            mode = decision.get("mode", "chat")
            if mode not in ("chat", "tool", "agent"):
                mode = "chat"

            if mode == "tool":
                tool = decision.get("tool", "")
                if tool not in TOOLS:
                    # Invalid tool - fallback to chat
                    return {
                        "mode": "chat",
                        "reply": decision.get("reply", "Samajh nahi aaya, dobara bolo."),
                    }
                return {
                    "mode": "tool",
                    "tool": tool,
                    "args": decision.get("args", {}) or {},
                }

            if mode == "agent":
                return {
                    "mode": "agent",
                    "goal": decision.get("goal", user_message),
                }

            return {
                "mode": "chat",
                "reply": decision.get("reply", "Samajh nahi aaya."),
            }

        except Exception as e:
            err = str(e)[:100]
            print("[think] " + model + " fail: " + err)
            continue

    # Internet / Groq down: a local Ollama model (if Boss runs one) still answers.
    offline = _ollama_decision(messages, user_message)
    if offline is not None:
        return offline
    return {"mode": "error", "reply": "Brain fail, thodi der baad try karo."}


OLLAMA_MODEL_ENV = "NOVA_OLLAMA_MODEL"      # e.g. "llama3.2:3b" or "qwen2.5:7b"


def _normalize_decision(decision, user_message, raw=""):
    if decision is None:
        return {"mode": "chat", "reply": (raw or "Samajh nahi aaya.")[:400]}
    mode = decision.get("mode", "chat")
    if mode == "tool":
        tool = decision.get("tool", "")
        if tool not in TOOLS:
            return {"mode": "chat", "reply": decision.get("reply", "Samajh nahi aaya, dobara bolo.")}
        return {"mode": "tool", "tool": tool, "args": decision.get("args", {}) or {}}
    if mode == "agent":
        return {"mode": "agent", "goal": decision.get("goal", user_message)}
    return {"mode": "chat", "reply": decision.get("reply", "Samajh nahi aaya.")}


def _ollama_decision(messages, user_message):
    """Offline fallback through a local Ollama server, or None.

    Only used when Groq is unavailable. Set NOVA_OLLAMA_MODEL to the model
    you pulled (ollama pull llama3.2:3b). Not running -> None, quickly."""
    model = os.environ.get(OLLAMA_MODEL_ENV, "").strip()
    if not model:
        return None
    try:
        import ollama
        client = ollama.Client(timeout=30)
        resp = client.chat(model=model, messages=messages, format="json",
                           options={"temperature": 0.3, "num_predict": 400})
        msg = resp["message"] if isinstance(resp, dict) else resp.message
        raw = (msg["content"] if isinstance(msg, dict) else msg.content).strip()
    except Exception as e:
        print("[think] ollama fallback fail: " + str(e)[:80])
        return None
    if not raw:
        return None
    print("[think] offline Ollama (" + model + ") ne jawab diya")
    return _normalize_decision(_extract_json(raw), user_message, raw)


if __name__ == "__main__":
    # Tests
    tests = [
        "time kya hai",
        "kya kar rahe ho",
        "mera naam kya hai",
        "chrome kholo",
        "screen dekh sakte ho?",
        "youtube pe python dhundo aur pehla video chalao",
        "java kya hai",
        "screenshot lo",
        "save karo",
    ]

    for t in tests:
        print("\n>>> " + t)
        r = think(t, history=[])
        print("   " + str(r))
