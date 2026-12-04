"""Checks between the LLM's decision and the tool that runs it.

1. Reminder / calendar time comes from BOSS'S OWN WORDS, never from the LLM's
   rewrite. The LLM used to change "kal shaam 7 baje" into "kal 7 baje" (event
   saved at 07:00 AM) or invent "5:30 PM" for "saadhe 5 baje". Now the time is
   parsed from Boss's sentence with the same parser the tool uses; when that
   is not possible NOVA asks again instead of trusting the LLM's time.

2. "koi gaana bajao" without a song name plays something instead of asking
   "kaunsa gaana?" (Boss's decision: safe kaam pe sawaal mat poochho).

Everything here is deterministic and offline (no LLM call).
"""
import re

# ---------------------------------------------------------------- time ----

REMINDER_RETRY = ("Boss, samay pakka samajh nahi aaya, isliye reminder nahi lagaya. "
                  "Aise bolo: 'shaam 7 baje yaad dilana dawai', '10 minute baad', "
                  "'kal subah 9 baje'.")
CALENDAR_RETRY = ("Boss, samay pakka samajh nahi aaya, isliye calendar me nahi daala. "
                  "Aise bolo: 'kal shaam 7 baje meeting calendar mein daalo', "
                  "'25 dec subah 10 baje doctor'.")


def _reminder_parser():
    import reminders
    return reminders.parse_reminder_time        # also "roz 8 baje", "har 2 ghante"


def _calendar_parser():
    import comms_agent
    return comms_agent._parse_when


# tool -> (argument holding the label, parser loader, retry message)
_TIME_TOOLS = {
    "set_reminder": ("text", _reminder_parser, REMINDER_RETRY),
    "calendar_add": ("title", _calendar_parser, CALENDAR_RETRY),
}


def _safe_parse(parse, text):
    try:
        return parse(text)
    except Exception:
        return None


def _without(text, phrase):
    """`text` with `phrase` (case-insensitive, whole words) removed."""
    phrase = re.sub(r"\s+", " ", str(phrase or "")).strip()
    if not phrase:
        return text
    pattern = r"(?<!\w)" + r"\s+".join(re.escape(w) for w in phrase.split()) + r"(?!\w)"
    return re.sub(r"\s+", " ", re.sub(pattern, " ", text, flags=re.IGNORECASE)).strip()


def user_time_phrase(tool_name, args, user_message):
    """Boss's own words that the tool's parser reads as one clear time, or None.

    The whole sentence is tried first ("kal shaam 7 baje meeting calendar mein
    daalo"). If it holds other numbers (a label such as "2 tablet lena"), the
    label the LLM extracted is removed and the rest - still only Boss's words -
    is tried. The parser itself refuses ambiguous text (two times, weekdays,
    "13 pm"), so this never guesses.
    """
    spec = _TIME_TOOLS.get(tool_name)
    message = re.sub(r"\s+", " ", str(user_message or "")).strip()
    if spec is None or not message:
        return None
    label_key, loader, _retry = spec
    try:
        parse = loader()
    except Exception:
        return None
    if _safe_parse(parse, message) is not None:
        return message
    label = args.get(label_key) if isinstance(args, dict) else None
    if isinstance(label, str) and label.strip():
        rest = _without(message, label)
        if rest and rest != message and _safe_parse(parse, rest) is not None:
            return rest
        # Only the label's number-carrying words (e.g. "2" in "2 tablet").
        rest = message
        for word in label.split():
            if any(ch.isdigit() for ch in word):
                rest = _without(rest, word)
        if rest and rest != message and _safe_parse(parse, rest) is not None:
            return rest
    return None


def fix_time_args(tool_name, args, user_message):
    """(args, None) with "when" taken from Boss's words, or (args, retry_reply).

    Only set_reminder and calendar_add are changed; other tools pass through.
    """
    spec = _TIME_TOOLS.get(tool_name)
    if spec is None:
        return args, None
    phrase = user_time_phrase(tool_name, args, user_message)
    if phrase is None:
        return args, spec[2]
    fixed = dict(args) if isinstance(args, dict) else {}
    fixed["when"] = phrase
    # calendar_add also reads "time"/"date" when "when" is empty; keep one source.
    for key in ("time", "date"):
        fixed.pop(key, None)
    return fixed, None


# --------------------------------------------------------------- music ----

DEFAULT_SONG_QUERY = "latest hindi songs"

_MUSIC_NOUNS = {"gaana", "gana", "gaane", "gane", "gaano", "song", "songs",
                "music", "geet", "gaanaa"}
_MUSIC_VERBS = {"bajao", "baja", "bajado", "bajaao", "bajana", "chalao", "chala",
                "chalado", "chalana", "sunao", "suna", "sunado", "play", "laga",
                "lagao", "lagado", "youtube"}
# "gaana band karo", "gaana mat bajao", "song stop" -> never start music.
_MUSIC_NEGATIONS = {"band", "mat", "nahi", "na", "stop", "ruko", "pause", "bandh",
                    "chup", "cancel", "hatao", "next", "agla", "pichla", "previous"}
_QUERY_FILLERS = _MUSIC_NOUNS | _MUSIC_VERBS | {
    "pe", "par", "per", "mein", "me", "koi", "bhi", "ek", "acha", "accha",
    "achha", "achchha", "sa", "si", "wala", "wali", "wale", "karo", "kar", "do",
    "de", "dena", "please", "plz", "mujhe", "mere", "liye", "nova", "boss",
    "zara", "thoda", "abhi", "ko", "ka", "ki", "ke", "the", "a", "an", "any",
    "some", "on", "yt", "hai", "ho", "jao", "ab", "toh", "to", "random",
}


def _words(text):
    return re.findall(r"[a-z0-9']+", str(text or "").lower())


def music_request(user_message):
    """Song query for a clear "play music" request, else None.

    "youtube koi gaana bajao" -> DEFAULT_SONG_QUERY; "kesariya gaana bajao" ->
    "kesariya". Requests to stop/skip music, or text without a music word plus
    a play word, return None.
    """
    words = _words(user_message)
    if not words:
        return None
    wset = set(words)
    if not (wset & _MUSIC_NOUNS) or not (wset & _MUSIC_VERBS):
        return None
    if wset & _MUSIC_NEGATIONS:
        return None
    rest = [w for w in words if w not in _QUERY_FILLERS]
    return " ".join(rest)[:80] if rest else DEFAULT_SONG_QUERY


def apply(decision, user_message):
    """Return the decision to execute (possibly corrected). Never raises.

    - chat answer to a clear music request (e.g. "kaunsa gaana?") -> play it;
    - play_youtube without a usable query for a music request -> default songs;
    - set_reminder / calendar_add -> time from Boss's own words, or ask again.
    """
    try:
        if not isinstance(decision, dict):
            return decision
        mode = decision.get("mode")
        if mode == "chat":
            query = music_request(user_message)
            if query:
                return {"mode": "tool", "tool": "play_youtube", "args": {"query": query}}
            return decision
        if mode != "tool":
            return decision
        tool = decision.get("tool")
        args = decision.get("args") or {}
        if tool == "play_youtube":
            query = args.get("query") if isinstance(args, dict) else None
            usable = isinstance(query, str) and bool(_words(query))
            wanted = music_request(user_message)
            if not usable and wanted:
                fixed = dict(args) if isinstance(args, dict) else {}
                fixed["query"] = wanted
                return dict(decision, args=fixed)
            return decision
        if tool in _TIME_TOOLS:
            fixed, retry = fix_time_args(tool, args, user_message)
            if retry:
                return {"mode": "chat", "reply": retry}
            return dict(decision, args=fixed)
        return decision
    except Exception as exc:  # a guard bug must not crash NOVA ...
        print("[intent_guard] " + type(exc).__name__)
        if isinstance(decision, dict) and decision.get("tool") in _TIME_TOOLS:
            # ... but must not let an unchecked LLM time through either.
            return {"mode": "chat", "reply": _TIME_TOOLS[decision["tool"]][2]}
        return decision
