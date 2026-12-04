"""Instant, offline routing for NOVA's most common short commands.

"volume 40 kar do", "time kya hai", "battery kitni hai", "25 into 4",
"agla gaana", "notepad kholo" ... are answered WITHOUT asking the LLM:
no network round-trip (replies in milliseconds) and they keep working when
Groq is down or the internet is gone.

Rules:
- The WHOLE sentence must match a pattern (after removing "nova", "boss",
  "please", "zara" ...). Anything longer or unclear returns None and goes to
  the LLM exactly as before - so this never hijacks a complex request.
- Only harmless tools are produced (no delete / send / call / shutdown).
  The caller still runs policy checks on the decision.
"""
import re

_LEAD = re.compile(r"^(?:(?:hey|hi|hello|ok|okay|arey|are|arre|oye)\s+)?(?:nova|boss)\b[\s,]*")
_TRAIL = re.compile(r"(?:[\s,]+(?:please|plz|pls|zara|jara|na|yaar|yar|boss|nova|ji|abhi|jaldi))+$")
_INNER_FILLER = re.compile(r"\b(?:zara|jara|please|plz|thoda|thodi|jaldi\s+se|ek\s+baar)\b")

_DO = r"(?:karo|kar\s*do|kardo|kar\s*dena|kar\s*de|krdo|kro|kar|set\s+karo|set\s+kar\s*do|set|rakho|rakh\s*do|pe\s+karo|par\s+karo|pe\s+kar\s*do|par\s+kar\s*do|pe\s+rakho|par\s+rakho)"
_VOL = r"(?:volume|awaaz|aawaz|awaz|aavaz|sound)"
_PCT = r"(\d{1,3})\s*(?:%|percent|pratishat|par\s*cent)?"


def _clean(text):
    t = str(text or "").lower().strip()
    t = re.sub(r"[?!।.,]+$", "", t).strip()
    t = _LEAD.sub("", t).strip()
    for _ in range(3):
        t2 = _TRAIL.sub("", t).strip()
        if t2 == t:
            break
        t = t2
    t = _INNER_FILLER.sub(" ", t)
    return re.sub(r"\s+", " ", t).strip()


def _tool(name, args=None):
    return {"mode": "tool", "tool": name, "args": args or {}, "fast": True}


# (compiled regex, builder(match) -> decision)
_RULES = []


def _rule(pattern):
    rx = re.compile(r"^(?:" + pattern + r")$")

    def deco(fn):
        _RULES.append((rx, fn))
        return fn
    return deco


# ---------------------------------------------------------------- time ----
@_rule(r"(?:abhi\s+)?(?:time|samay|tym|taim|waqt|wakt)\s+(?:kya|kitna|kitne)\s*(?:hua|ho\s+gaya|hai|h|hua\s+hai|ho\s+raha\s+hai)?"
       r"|kitne\s+baje\s+(?:hai|hain|h|hue|ho\s+gaye)?|kya\s+time\s+(?:hai|hua|ho\s+gaya)"
       r"|what\s+(?:is\s+the\s+)?time\s*(?:is\s+it)?|what's\s+the\s+time|time\s+batao|time\s+bolo|time")
def _time(m):
    return _tool("get_time")


@_rule(r"(?:aaj\s+)?(?:ki\s+)?(?:date|tarikh|tareekh|taarikh)\s*(?:kya|kitni|konsi|kaunsi)?\s*(?:hai|h)?"
       r"|aaj\s+(?:kya|kaunsa|konsa|kaun\s+sa|kon\s+sa)\s+(?:din|day|date|tarikh|vaar|var)\s*(?:hai|h)?"
       r"|aaj\s+(?:kaunsi|konsi|kya)\s+(?:date|tarikh|tareekh)\s*(?:hai|h)?"
       r"|what(?:'s|\s+is)\s+(?:the\s+)?(?:date|day)(?:\s+today)?|today'?s?\s+date|date\s+batao")
def _date(m):
    return _tool("get_date")


# -------------------------------------------------------------- volume ----
@_rule(_VOL + r"\s+(?:ko\s+)?" + _PCT + r"\s*" + _DO + r"?"
       r"|set\s+volume\s+(?:to\s+)?" + _PCT + r"|volume\s+to\s+" + _PCT)
def _set_volume(m):
    level = next(g for g in m.groups() if g)
    if int(level) > 100:
        return None
    return _tool("set_volume", {"level": int(level)})


@_rule(_VOL + r"\s+(?:badhao|badha\s*do|badhado|badha|tez\s+" + _DO + r"|tez|up|increase|zyada\s+" + _DO
       + r"|upar\s+" + _DO + r"|full\s+" + _DO + r"|aur\s+badhao|high\s+" + _DO + r")"
       r"|volume\s+up|increase\s+(?:the\s+)?volume|turn\s+up\s+(?:the\s+)?volume")
def _vol_up(m):
    if "full" in m.group(0):
        return _tool("set_volume", {"level": 100})
    return _tool("volume_up", {"steps": 3})


@_rule(_VOL + r"\s+(?:kam\s+" + _DO + r"|kam|ghatao|ghata\s*do|down|decrease|dheere\s+" + _DO
       + r"|dheemi\s+" + _DO + r"|dheema\s+" + _DO + r"|neeche\s+" + _DO + r"|low\s+" + _DO + r")"
       r"|volume\s+down|decrease\s+(?:the\s+)?volume|turn\s+down\s+(?:the\s+)?volume")
def _vol_down(m):
    return _tool("volume_down", {"steps": 3})


@_rule(r"mute\s*" + _DO + r"?|(?:awaaz|aawaz|awaz|sound)\s+band\s+" + _DO + r"|sound\s+off|mute\s+it")
def _mute(m):
    return _tool("volume_mute")


@_rule(r"unmute\s*" + _DO + r"?|(?:awaaz|aawaz|awaz)\s+(?:wapas\s+(?:lao|chalu\s+" + _DO + r")|chalu\s+" + _DO
       + r"|on\s+" + _DO + r")|sound\s+on")
def _unmute(m):
    return _tool("volume_unmute")


# --------------------------------------------------------------- media ----
_SONG = r"(?:song|gaana|gana|gaane|gane|track|video|music)"


@_rule(r"(?:next|agla|agli|aage\s+wala)\s+" + _SONG + r"(?:\s+(?:chalao|lagao|bajao|play\s+karo))?"
       r"|next\s+" + _DO + r"|skip\s*" + _DO + r"?|" + _SONG + r"\s+(?:next|skip|badlo|change)\s*" + _DO + r"?")
def _next(m):
    return _tool("next_track")


@_rule(r"(?:previous|prev|pichla|pichhla|peeche\s+wala|pehle\s+wala)\s+" + _SONG
       + r"(?:\s+(?:chalao|lagao|bajao|play\s+karo))?|previous\s+" + _DO)
def _prev(m):
    return _tool("prev_track")


@_rule(r"(?:" + _SONG + r"\s+)?(?:pause|resume)\s*" + _DO + r"?|" + _SONG
       + r"\s+(?:roko|rok\s+do|ruko)|play\s+" + _DO + r"|" + _SONG + r"\s+(?:wapas\s+)?chalu\s+" + _DO)
def _play_pause(m):
    return _tool("play_pause")


# ---------------------------------------------------------- screenshot ----
@_rule(r"(?:ek\s+)?(?:screenshot|screen\s*shot|ss)\s*(?:lo|le\s*lo|lelo|le|lena|kheencho|khicho|khinch\s+lo|take|" + _DO + r")?"
       r"|take\s+(?:a\s+)?screenshot")
def _screenshot(m):
    return _tool("take_screenshot")


# ---------------------------------------------------------- system info ---
@_rule(r"(?:laptop\s+(?:ki|ka)\s+|pc\s+(?:ki|ka)\s+)?(?:battery|charging|charge)\s*(?:kitni|kitna|kitne|status|level|percentage|percent|kya)?"
       r"\s*(?:hai|h|he|bachi|bachi\s+hai|baki\s+hai|baaki\s+hai)?|battery\s+check\s+" + _DO + r"|how\s+much\s+battery(?:\s+is\s+left)?")
def _battery(m):
    return _tool("system_info", {"what": "battery"})


@_rule(r"(cpu|ram|memory|disk|storage)\s+(?:usage|kitni|kitna|status|check|use|kitni\s+use\s+ho\s+rahi|kitna\s+bhara)"
       r"(?:\s+(?:hai|h|ho\s+rahi\s+hai|ho\s+raha\s+hai))?|system\s+(?:info|status|report)(?:\s+batao)?")
def _sysinfo(m):
    what = (m.group(1) or "all") if m.lastindex else "all"
    what = {"memory": "ram", "storage": "disk"}.get(what, what)
    return _tool("system_info", {"what": what})


# ----------------------------------------------------------- brightness ---
@_rule(r"(?:brightness|roshni|screen\s+brightness)\s+(?:ko\s+)?" + _PCT + r"\s*" + _DO + r"?")
def _brightness_set(m):
    level = int(m.group(1))
    return None if level > 100 else _tool("set_brightness", {"level": level})


@_rule(r"(?:brightness|roshni|screen\s+brightness)\s+(badhao|badha\s*do|tez\s+" + _DO + r"|zyada\s+" + _DO
       + r"|up|increase|kam\s+" + _DO + r"|kam|ghatao|down|decrease|dheemi\s+" + _DO + r"|full\s+" + _DO + r")")
def _brightness_change(m):
    word = m.group(1)
    if word.startswith("full"):
        return _tool("set_brightness", {"level": 100})
    up = word.startswith(("badha", "tez", "zyada", "up", "increase"))
    return _tool("set_brightness", {"change": "up" if up else "down"})


# ---------------------------------------------------------------- timer ---
_TUNIT = {"second": "seconds", "seconds": "seconds", "sec": "seconds", "secs": "seconds", "second": "seconds",
          "minute": "minutes", "minutes": "minutes", "min": "minutes", "mins": "minutes", "minat": "minutes",
          "ghanta": "hours", "ghante": "hours", "hour": "hours", "hours": "hours", "hr": "hours"}
_TUNIT_ALT = "|".join(sorted(_TUNIT, key=len, reverse=True))
_TIMER_DO = r"(?:lagao|laga\s*do|lagado|set\s+karo|set\s+kar\s*do|set|start\s+karo|start|chalu\s+karo|chalao|laga)"


@_rule(r"(\d{1,3})\s*(" + _TUNIT_ALT + r")\s+(?:ka|ki|ke|for)?\s*(?:a\s+)?timer(?:\s+" + _TIMER_DO + r")?"
       r"|timer\s+" + _TIMER_DO + r"\s+(\d{1,3})\s*(" + _TUNIT_ALT + r")\s*(?:ka|ki|ke)?"
       r"|set\s+(?:a\s+)?timer\s+(?:for\s+)?(\d{1,3})\s*(" + _TUNIT_ALT + r")")
def _timer(m):
    g = [x for x in m.groups() if x]
    qty, unit = int(g[0]), _TUNIT[g[1]]
    if qty <= 0:
        return None
    return _tool("set_timer", {unit: qty})


# ------------------------------------------------------------- settings ---
def _settings_alt():
    try:
        import skills
        return "|".join(re.escape(k) for k in sorted(skills.SETTINGS_PAGES, key=len, reverse=True))
    except Exception:
        return "wifi|bluetooth|display|sound"


@_rule(r"(" + _settings_alt() + r")\s+(?:ki\s+|ka\s+|ke\s+)?settings?\s+(?:kholo|khol\s*do|open\s*" + _DO + r"?|open|dikhao)"
       r"|open\s+(" + _settings_alt() + r")\s+settings?")
def _settings(m):
    page = next(g for g in m.groups() if g)
    return _tool("open_settings", {"page": page})


# ------------------------------------------------------------- open app ---
_OPEN_DO = r"(?:kholo|khol\s*do|kholdo|khol|open\s+karo|open\s+kar\s*do|open|chalu\s+karo|start\s+karo|launch\s+karo|launch)"


def _known_app_names():
    try:
        import tools
        names = set(tools.APP_ALIASES) | set(tools.WEBSITES) | set(getattr(tools, "FOLDERS", {}))
    except Exception:
        return set()
    return {n.lower() for n in names if isinstance(n, str) and n and len(n) <= 25}


@_rule(r"([a-z0-9][a-z0-9 .+]{0,24}?)\s+" + _OPEN_DO + r"|open\s+([a-z0-9][a-z0-9 .+]{0,24})")
def _open_app(m):
    name = next(g for g in m.groups() if g).strip()
    name = re.sub(r"^(?:mera|meri|mere|my|the)\s+", "", name)
    name = re.sub(r"\s+(?:app|application|folder)$", "", name).strip()
    if name in ("settings", "setting"):
        return _tool("open_settings", {"page": ""})
    if name not in _known_app_names():
        return None                       # unknown name -> let the LLM decide
    return _tool("open_app", {"app_name": name})


# ---------------------------------------------------------- maths/units ---
def _maths(text):
    try:
        import skills
    except Exception:
        return None
    conv = skills.parse_conversion(text)
    if conv is not None:
        return _tool("convert_units", {"query": text})
    if skills.math_expression(text) is not None:
        return _tool("calculate", {"expression": text})
    return None


def route(text):
    """Decision dict for a short, unambiguous command, else None."""
    t = _clean(text)
    if not t or len(t) > 60:
        return None
    for rx, build in _RULES:
        m = rx.match(t)
        if m:
            try:
                decision = build(m)
            except Exception:
                decision = None
            if decision:
                return decision
    if len(t) <= 50:
        return _maths(t)
    return None
