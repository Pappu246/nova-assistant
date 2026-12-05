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
    # "pc lock karo. haan" / "ok, notepad kholo": inner sentence marks are not
    # part of the command (decimals "2.5" and "5,000" stay).
    t = re.sub(r"(?<!\d)[.,](?!\d)|[?!।]", " ", t)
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


# ------------------------------------------------------- everyday extras --
@_rule(r"(?:ek\s+)?(?:coin|sikka|sikkaa)\s+(?:toss|uchhalo|uchalo|uchaalo|flip)\s*" + _DO + r"?|toss\s*" + _DO + r"?|flip\s+a\s+coin|heads\s+or\s+tails")
def _coin(m):
    return _tool("coin_toss")


@_rule(r"(?:ek\s+)?(?:dice|pasa|paasa|die)\s+(?:roll|phenko|fenko|ghumao|chalao)\s*" + _DO + r"?|roll\s+(?:a\s+|the\s+)?dice")
def _dice(m):
    return _tool("roll_dice")


@_rule(r"stopwatch\s+(start|shuru|chalu|stop|band|ruko|roko|pause|reset|status|kitni\s+hui|kitna\s+hua)\s*" + _DO + r"?|(start|stop|reset)\s+(?:the\s+)?stopwatch")
def _stopwatch(m):
    word = next(g for g in m.groups() if g)
    action = {"shuru": "start", "chalu": "start", "band": "stop", "ruko": "stop", "roko": "stop",
              "pause": "stop"}.get(word, word)
    if action.startswith("kitn"):
        action = "status"
    return _tool("stopwatch", {"action": action})


@_rule(r"(?:internet|net|wifi|wi-fi)\s+(?:chal\s+raha\s+hai|chal\s+rha\s+hai|kaam\s+kar\s+raha\s+hai|hai|on\s+hai|check\s+" + _DO + r"|status|speed)(?:\s+(?:kya|ya\s+nahi))?"
       r"|(?:kya\s+)?internet\s+(?:chal\s+raha|connected)\s*(?:hai)?|am\s+i\s+online")
def _net(m):
    return _tool("network_status", {"what": "status"})


@_rule(r"(?:mera\s+)?ip\s*(?:address)?\s+(?:kya\s+hai|batao|kya\s+h)|what(?:'s|\s+is)\s+my\s+ip")
def _ip(m):
    return _tool("network_status", {"what": "ip"})


@_rule(r"(?:desktop\s+(?:dikhao|dikha\s*do|pe\s+jao)|show\s+desktop|sab\s+(?:windows?\s+)?minimize\s+" + _DO
       + r"|saari\s+windows?\s+minimize\s+" + _DO + r"|minimize\s+all)")
def _desktop(m):
    return _tool("window_action", {"action": "show_desktop"})


@_rule(r"(?:window\s+)?(minimize|maximize|maximise)\s+" + _DO + r"|window\s+(minimize|maximize|maximise)"
       r"|window\s+(left|right|baayen|daayen|baye|daye)\s+(?:side\s+)?" + _DO + r"|(?:window\s+)?switch\s+" + _DO
       + r"|(?:dusri|doosri|agli)\s+window(?:\s+(?:pe\s+jao|kholo|dikhao))?|emoji\s+(?:panel\s+)?(?:kholo|dikhao)"
       r"|clipboard\s+history\s+(?:kholo|dikhao)|snip(?:ping)?\s+(?:tool\s+)?(?:kholo|lo)")
def _window(m):
    text = m.group(0)
    if "emoji" in text:
        return _tool("window_action", {"action": "emoji"})
    if "clipboard" in text:
        return _tool("window_action", {"action": "clipboard_history"})
    if "snip" in text:
        return _tool("window_action", {"action": "snip"})
    if "switch" in text or "window" in text and re.search(r"dusri|doosri|agli", text):
        return _tool("window_action", {"action": "switch"})
    if re.search(r"maxim", text):
        return _tool("window_action", {"action": "maximize"})
    if "minim" in text:
        return _tool("window_action", {"action": "minimize"})
    if re.search(r"left|baay|baye", text):
        return _tool("window_action", {"action": "snap_left"})
    return _tool("window_action", {"action": "snap_right"})


_PC = r"(?:pc|computer|laptop|system|kampyutar)"
_RADIO = r"(bluetooth|blutooth|bluetuth|wifi|wi\s*fi)"


@_rule(_RADIO + r"\s+(?:ko\s+)?(on|chalu|start|enable|off|band|bandh|stop|disable)\s*" + _DO + r"?"
       r"|(?:turn|switch)\s+(on|off)\s+(?:the\s+)?" + _RADIO
       + r"|" + _RADIO + r"\s+(?:ko\s+)?(?:turn|switch)\s+(on|off)")
def _radio(m):
    g = [x for x in m.groups() if x]
    radio = next(x for x in g if re.match(r"blu|wi", x))
    state = next(x for x in g if x != radio)
    return _tool("radio_toggle", {"radio": "wifi" if radio.startswith("wi") else "bluetooth",
                                  "state": "on" if state in ("on", "chalu", "start", "enable") else "off"})


@_rule(_PC + r"\s+(?:ko\s+)?(?:lock|log|lok)\s+(?:karo|kar\s*do|kardo|kar)(?:\s+(?:haan|han|ha))?"
       r"|(?:screen|windows)\s+lock\s+(?:karo|kar\s*do|kardo)|lock\s+(?:the\s+)?(?:pc|computer|screen)")
def _lock(m):
    return _tool("lock_pc")          # asks once (policy)


@_rule(_PC + r"\s+(?:ko\s+)?(?:sleep|slip|sula|so\s+ja)\s*(?:mode\s+)?(?:me\s+|pe\s+)?(?:karo|kar\s*do|kardo|daalo|daal\s*do|dalo|do|jao|ja)?"
       r"(?:\s+(?:haan|han|ha))?|put\s+(?:the\s+)?(?:pc|computer)\s+to\s+sleep")
def _sleep_pc(m):
    return _tool("sleep_pc")         # asks once (policy)


@_rule(r"(dark|light|night|day)\s+(?:mode|theme)\s*(?:on\s+)?" + _DO + r"?|(dark|light)\s+mode\s+(?:chalu|on|laga\s*do|lagao)")
def _theme(m):
    word = next(g for g in m.groups() if g)
    return _tool("set_theme", {"mode": "dark" if word in ("dark", "night") else "light"})


@_rule(r"good\s+morning|gud\s+morning|suprabhat|aaj\s+ka\s+(?:plan|schedule|briefing)(?:\s+(?:batao|kya\s+hai))?"
       r"|(?:daily\s+|morning\s+)?briefing\s*(?:do|dena|de\s*do|sunao)?|din\s+ka\s+plan\s+batao")
def _briefing(m):
    return _tool("daily_briefing")


@_rule(r"(?:last|latest|aakhri|akhri|naya|nayi|recent)\s+(?:download|downloaded\s+file|download\s+ki\s+hui\s+file)\s*(?:wali\s+file\s+)?" + _OPEN_DO)
def _latest_download(m):
    return _tool("open_latest_download")


_LISTNAME = r"(shopping|shoping|grocery|kirana|saman|samaan|todo|to-do|to\s+do|kaam)"


@_rule(r"(?:meri\s+)?" + _LISTNAME + r"\s+list\s*(?:me|mein)?\s*(?:kya\s+(?:kya\s+)?hai|batao|dikhao|sunao|padho|bolo)?")
def _list_show(m):
    return _tool("list_show", {"list": m.group(1)})


@_rule(_LISTNAME + r"\s+list\s+(?:me|mein|par|pe)\s+(.{1,80}?)\s+(?:daalo|daal\s*do|dalo|add\s+" + _DO
       + r"|add|likho|likh\s*do|jodo|jod\s*do)")
def _list_add(m):
    return _tool("list_add", {"list": m.group(1), "item": m.group(2)})


@_rule(r"(?:tum|aap|nova|tu)?\s*(?:kya\s+kya|kya)\s+(?:kar\s+sakte\s+ho|kar\s+sakti\s+ho|kar\s+sakta\s+hai|kar\s+sakte\s+hain|kar\s+lete\s+ho)"
       r"|[a-z]{1,5}\s+kya\s+kya\s+(?:kar\s+sakte\s+ho|kar\s+sakti\s+ho|kar\s+sakta\s+hai|kar\s+sakte\s+hain|kar\s+lete\s+ho)"
       r"|(?:tumhare|aapke|tere)\s+(?:features|kaam)\s*(?:kya\s+(?:kya\s+)?hain|batao)?"
       r"|help|madad|what\s+can\s+you\s+do|(?:apne\s+)?features\s+(?:batao|dikhao)|commands\s+batao")
def _help(m):
    return _tool("help_features")


@_rule(r"clipboard\s+(?:me\s+kya\s+hai\s+)?(?:padho|padh\s*do|padh|pad|pado|padhke\s+sunao|sunao|batao|bolo|me\s+kya\s+hai|read\s+" + _DO + r"|read|dikhao)"
       r"|(?:read|padho)\s+(?:the\s+)?clipboard"
       r"|copy\s+kiya\s+hua\s+(?:padho|sunao)")
def _clip(m):
    return _tool("read_clipboard")


_ALARM_DO = r"(?:laga\s*do|lagao|lagado|laga|set\s+karo|set\s+kar\s*do|set|rakho|rakh\s*do)"


@_rule(r"(.{2,40}?)\s+(?:ka|ki|ke|pe|par|for)?\s*alarm\s+" + _ALARM_DO
       + r"|alarm\s+" + _ALARM_DO + r"\s+(.{2,40}?)(?:\s+(?:ka|ki|ke|pe|par))?|set\s+(?:an\s+)?alarm\s+(?:for\s+|at\s+)?(.{2,40})")
def _alarm(m):
    when = next(g for g in m.groups() if g).strip()
    try:
        import reminders
        if reminders.parse_reminder_time(when) is None:
            return None                          # unclear time -> LLM asks
    except Exception:
        return None
    return _tool("set_reminder", {"text": "Alarm", "when": when})


# ------------------------------------------------- fun / life / trackers ---
_TELL = r"(?:sunao|suna\s*do|sunaao|batao|bata\s*do|bolo|maaro|maro|do)"


@_rule(r"(?:ek\s+|koi\s+)?(?:joke|jokes|chutkula|chutkule|chutkala|jok|joog|jook|jog)\s*" + _TELL + r"?|(?:mujhe\s+)?(?:hasao|hansao)"
       r"|kuch\s+funny\s+(?:sunao|bolo)|tell\s+(?:me\s+)?a\s+joke")
def _joke(m):
    return _tool("tell_joke")


@_rule(r"(?:mujhe\s+)?motivate\s+(?:karo|kar\s*do|kijiye)|motivation\s+(?:do|chahiye|sunao)"
       r"|(?:ek\s+|koi\s+)?(?:motivational\s+)?(?:quote|suvichar|thought)\s*" + _TELL + r"?"
       r"|aaj\s+ka\s+(?:suvichar|quote|thought)|thought\s+of\s+the\s+day")
def _quote(m):
    return _tool("motivational_quote")


@_rule(r"(?:ek\s+|koi\s+)?(?:fun\s+|interesting\s+|rochak\s+)?fact\s*" + _TELL + r"?|(?:ek\s+|koi\s+)?rochak\s+baat\s+" + _TELL)
def _fact(m):
    return _tool("fun_fact")


@_rule(r"(?:ek\s+|koi\s+)?(?:paheli|paheliyan|riddle|puzzle)\s*(?:pucho|poocho|puchho|puchiye|sunao|batao|bolo|do)?")
def _riddle(m):
    return _tool("riddle")


@_rule(r"(?:paheli\s+ka\s+)?(?:jawab|answer|uttar)\s*(?:batao|bata\s*do|kya\s+hai|bolo|do)|pata\s+nahi|nahi\s+pata"
       r"|haar\s+(?:gaya|gayi|maan\s+li)|give\s+up")
def _riddle_ans(m):
    try:
        import fun_skills
        if not fun_skills.riddle_pending():
            return None
    except Exception:
        return None
    return _tool("riddle_answer")


@_rule(r"(\d{1,4})\s+(?:ka|ki)\s+(?:pahada|pahaada|pahara|table)\s*" + _TELL + r"?|table\s+of\s+(\d{1,4})")
def _table(m):
    return _tool("multiplication_table", {"number": int(next(g for g in m.groups() if g))})


@_rule(r"(?:aakhri|akhri|last|pichla|galat)\s+(?:kharcha|kharch|expense|entry)\s+(?:hatao|hata\s*do|delete\s+" + _DO
       + r"|cancel\s+" + _DO + r"|undo\s+" + _DO + r"|remove\s+" + _DO + r")")
def _undo_exp(m):
    return _tool("undo_expense")


@_rule(r"(?:maine\s+|mene\s+)?(?:abhi\s+)?(?:(\d{1,2})\s+)?(?:glass\s+)?(?:paani|pani|water)\s+"
       r"(?:pi\s+liya|piya|pi\s+li|pee\s+liya|pi\s+liya\s+hai|piya\s+hai|pi\s+lia)")
def _water(m):
    return _tool("log_habit", {"habit": "paani", "count": int(m.group(1) or 1)})


@_rule(r"(?:maine\s+|mene\s+)?(?:aaj\s+)?(?:ki\s+)?(exercise|workout|gym|yoga|walk|meditation|dhyan|padhai|kasrat)\s+"
       r"(?:kar\s+li|kar\s+liya|kar\s+li\s+hai|ho\s+gayi|ho\s+gaya|ho\s+gai|kiya|ki|done|complete)"
       r"|(?:maine\s+)?(dawai|dawa|medicine)\s+(?:le\s+li|kha\s+li|le\s+liya|kha\s+liya)")
def _habit_done(m):
    return _tool("log_habit", {"habit": next(g for g in m.groups() if g)})


@_rule(r"(?:aaj\s+)?kitna\s+(paani|pani|water)\s+(?:piya|pi\s+liya|hua|ho\s+gaya)(?:\s+(?:hai|maine))?"
       r"|(?:mera\s+|meri\s+)?(?:habits?|aadat)\s+(?:report|progress)?\s*(?:batao|dikhao)?|aaj\s+(?:ki|ka)\s+progress(?:\s+batao)?")
def _habit_rep(m):
    return _tool("habit_report", {"habit": m.group(1) or ""})


@_rule(r"roz\s+(\d{1,2})\s+glass\s+(?:paani|pani|water)\s+(?:ka|pine\s+ka|peene\s+ka)\s+goal(?:\s+" + _DO + r")?")
def _goal(m):
    return _tool("set_habit_goal", {"habit": "paani", "goal": int(m.group(1))})


@_rule(r"(.{2,25}?)\s+(?:ka|ki)\s+(?:birthday|janamdin|janmdin|bday)\s+(.{3,25}?)\s+(?:ko\s+)?(?:hai|h|hota\s+hai|aata\s+hai|padta\s+hai)"
       r"|(mera|meri|my)\s+(?:birthday|janamdin|janmdin|bday)\s+(.{3,25}?)\s+(?:ko\s+)?(?:hai|h|hota\s+hai|aata\s+hai|padta\s+hai)")
def _bday_save(m):
    name, when = (m.group(1) or m.group(3)).strip(), (m.group(2) or m.group(4)).strip()
    if re.search(r"\b(?:kab|kis|kaunse|konse|kya)\b", when + " " + name):
        return None
    if name in ("mera", "meri", "my"):
        name = "Boss"
    try:
        import datetime as _dt
        import life_skills
        found = life_skills.find_dates(when, _dt.date.today())
    except Exception:
        return None
    if not found or found[0][4] == "aaj":
        return None
    return _tool("save_birthday", {"name": name, "date": when})


@_rule(r"(.{2,25}?)\s+(?:ka|ki)\s+(?:birthday|janamdin|janmdin|bday)\s+kab\s+(?:hai|h|aata\s+hai|padta\s+hai)"
       r"|(?:aaj\s+)?kiska\s+(?:birthday|janamdin)\s+(?:hai|aane\s+wala\s+hai)|(?:agle|upcoming|aane\s+wale|sab|saare)\s+birthdays?(?:\s+batao)?"
       r"|birthday\s+list(?:\s+batao)?")
def _bday_list(m):
    name = (m.group(1) or "").strip()
    if name in ("mera", "meri", "my"):
        name = "Boss"
    return _tool("list_birthdays", {"name": name})


@_rule(r"(?:mera|meri|my)\s+(?:birthday|janamdin|janmdin|bday)\s+kab\s+(?:hai|h|aata\s+hai|padta\s+hai)")
def _my_bday(m):
    return _tool("list_birthdays", {"name": "Boss"})


_FOCUS_ON = r"(?:on|start|shuru|chalu)?\s*(?:karo|kar\s*do|kardo|kar)?"


@_rule(r"focus\s+(?:mode|session)\s*" + _FOCUS_ON + r"(?:\s+(\d{1,3})\s*(?:minute|min|mins|minat)\s*(?:ka|ke\s+liye)?)?"
       r"|(\d{1,3})\s*(?:minute|min|mins|minat)\s+(?:ka\s+)?focus\s*(?:mode|session)?\s*" + _FOCUS_ON
       + r"|pomodoro\s*(?:start|shuru|chalu)?\s*(?:karo|kar\s*do)?|padhai\s+mode\s*" + _FOCUS_ON)
def _focus_on(m):
    mins = next((g for g in m.groups() if g), None)
    args = {"action": "start"}
    if mins:
        args["minutes"] = int(mins)
    return _tool("focus_mode", args)


@_rule(r"(?:focus|pomodoro|padhai)\s*(?:mode|session|timer)?\s+(?:ko\s+)?(?:band|bandh|off|stop|khatam|khtm|cancel|rok|roko|rok\s+do|hatao|end)\s*" + _DO + r"?"
       r"|(?:band|bandh|stop|khatam)\s+(?:karo\s+)?(?:focus|pomodoro)\s*(?:mode|session)?")
def _focus_off(m):
    return _tool("focus_mode", {"action": "stop"})


@_rule(r"focus\s*(?:mode|session)?\s+(?:me\s+)?(?:kitna\s+time|kitna|kitni\s+der|kitne\s+minute|status)\s*(?:baaki|bacha|bache|hai)?(?:\s+hai)?")
def _focus_status(m):
    return _tool("focus_mode", {"action": "status"})


EYE_TEXT = "Aankhon ko aaram - 20 second door kisi cheez ko dekho"


@_rule(r"eye\s*care\s*(?:mode|reminder)?\s*(on|chalu|start|shuru|off|band|bandh|stop|khatam)?\s*" + _DO + r"?"
       r"|(aankhon)\s+(?:ka|ki)\s+(?:khayal|dhyan)\s+(?:rakhna|rakho)")
def _eye(m):
    if (m.group(1) or "") in ("off", "band", "bandh", "stop", "khatam"):
        return _tool("delete_reminder", {"text": "Aankhon ko aaram"})
    return _tool("set_reminder", {"text": EYE_TEXT, "when": "har 20 minute"})


@_rule(r"(?:mujhe\s+)?(?:paani|pani|water)\s+(?:peene\s+|pine\s+)?(?:ki|ka)\s+(?:yaad|reminder)\s+"
       r"(?:dilate\s+rehna|dilate\s+raho|dilana|dilao|dila\s*do|do|lagao|laga\s*do)")
def _water_rem(m):
    return _tool("set_reminder", {"text": "Paani peene ka time", "when": "har ghante"})


@_rule(r"(?:mera\s+)?(?:pc|laptop|computer|system)\s+(?:itna\s+)?(?:slow|hang|dheema|dheere|atak)\s+(?:kyun|kyu|kyon)\s+"
       r"(?:hai|chal\s+raha\s+hai|ho\s+raha\s+hai|ho\s+gaya|hota\s+hai)"
       r"|(?:kaunsa|konsa|kaun\s+sa|kon\s+sa)\s+(?:app|program|process|software)\s+(?:sabse\s+)?(?:zyada|jyada)\s+(ram|cpu|memory)\s+"
       r"(?:le|kha|use\s+kar)\s+raha\s+hai|(?:top|heavy)\s+(?:apps|processes|process)\s*(?:batao|dikhao)?")
def _top(m):
    by = (m.group(1) or "both").replace("memory", "ram")
    return _tool("top_processes", {"by": by})


@_rule(r"(?:temp|temporary)\s+(?:files?\s+)?(?:saaf|clean|delete|khali)\s*" + _DO + r"?"
       r"|(?:pc|computer|laptop)\s+(?:ki\s+)?(?:safai|saaf\s+safai)\s*" + _DO + r"?|(?:kachra|junk)\s+(?:files?\s+)?(?:saaf|clean)\s*" + _DO + r"?")
def _clean_temp(m):
    return _tool("clean_temp")


@_rule(r"(?:dheere|dhire|aaram\s+se|slow)\s+(?:bolo|bola\s+karo|boliye|bolna)|(tez|fast)\s+(?:bolo|bola\s+karo|boliye|bolna)"
       r"|(normal|pehle\s+jaisa|pehle\s+jaise)\s+(?:speed\s+(?:me\s+)?)?(?:bolo|bola\s+karo|speed)"
       r"|(?:voice|awaaz|aawaz|awaz|bolne\s+ki)\s+speed\s+(slow|normal|fast|kam|zyada|tez)\s*" + _DO + r"?")
def _speed(m):
    g = next((x for x in m.groups() if x), "slow")
    speed = {"tez": "fast", "fast": "fast", "zyada": "fast", "kam": "slow", "slow": "slow"}.get(g, "normal")
    return _tool("set_voice_speed", {"speed": speed})


@_rule(r"(female|ladki|male|ladke|ladka)\s+(?:ki\s+|wali\s+|vali\s+)?(?:voice|awaaz|aawaz|awaz)\s*(?:me\s+bolo|lagao|laga\s*do|" + _DO + r")?"
       r"|(?:voice|awaaz)\s+(female|male)\s*" + _DO + r"?")
def _voice(m):
    g = next(x for x in m.groups() if x)
    return _tool("set_voice", {"voice": "female" if g in ("female", "ladki") else "male"})


def _expense(text):
    if not re.search(r"\b(?:kharch\w*|spent|spend|expense|expenses)\b", text):
        return None
    try:
        import trackers
        import life_skills
    except Exception:
        return None
    if re.search(r"\b(?:kitna|kitne|kitni|report|batao|total|dikhao|hisaab|summary)\b", text) or not re.search(r"\d", text):
        if re.search(r"\b(?:aaj|kal|hafte|hafta|week|mahine|mahina|month|saal|year|ab\s+tak|total|kitna|kitne|kharcha)\b", text):
            return _tool("expense_report", {"period": trackers._period_of(text)})
        return None
    if re.search(r"\b(?:karne|karna|karun|karu|karoon|chahiye|kaise|kya|kyun|kyon|should|plan|budget)\b", text):
        return None                              # a question/plan, not a spend that happened
    if life_skills.parse_amount(text):
        return _tool("add_expense", {"query": text})
    return None


def _finance(text):
    if not re.search(r"\d", text):
        return None
    if re.search(r"\b(?:emi|gst|discount|sip|fd)\b|simple\s+interest|chhoot|\bloan\b", text):
        return _tool("finance_calc", {"query": text})
    people = r"\d{1,3}\s*(?:log|logo|logon|people|persons?|dost|doston|jan|friends)\b"
    if re.search(r"baant|\bbaato\b|\bbato\b|\bsplit\b|divide|hissa", text) and re.search(people, text):
        return _tool("finance_calc", {"query": text})
    if re.search(r"\btip\b", text) and re.search(r"%|percent|\bbill\b|rupaye|\brs\b", text):
        return _tool("finance_calc", {"query": text})
    return None


def _bmi(text):
    if re.search(r"\bbmi\b", text) and re.search(r"\d", text):
        return _tool("bmi", {"query": text})
    return None


_DATE_Q = re.compile(r"kitne\s+din|kitna\s+din|din\s+(?:baaki|bache|baki|reh\s+gaye)|kab\s+(?:hai|aayega|aata\s+hai)"
                     r"|kaun\s*sa\s+din|konsa\s+din|kaunsa\s+din|kis\s+din|\b\d{1,4}\s*(?:din|hafte|mahine|saal)\s+(?:baad|pehle)\b"
                     r"|\bumar\b|\bumr\b|\bage\b|ho\s+gaye")


def _date_q(text):
    if not _DATE_Q.search(text):
        return None
    try:
        import datetime as _dt
        import life_skills
        found = [f for f in life_skills.find_dates(text, _dt.date.today()) if f[4] != "aaj"]
    except Exception:
        return None
    offset = life_skills._OFFSET_RE.search(text)
    if found or offset or (life_skills._AGE_Q.search(text) and re.search(r"\b(?:19|20)\d{2}\b", text)):
        return _tool("date_calc", {"query": text})
    return None


def _riddle_guess(text):
    try:
        import fun_skills
        if fun_skills.riddle_pending(max_age=90) and len(text.split()) <= 4:
            return _tool("riddle_answer", {"guess": text})
    except Exception:
        pass
    return None


# ------------------------------------------------- currency / world time ---
def _currency(text):
    try:
        import extra_skills
    except Exception:
        return None
    if extra_skills.parse_currency(text) is not None:
        return _tool("convert_currency", {"query": text})
    return None


_WT_RE = re.compile(r"^(.{2,30}?)\s+(?:me|mein|main|ka|ki|mai)\s+(?:abhi\s+)?(?:kya\s+)?(?:time|samay|waqt|kitne\s+baje)"
                    r"(?:\s+(?:kya|kitna|ho\s+raha))?(?:\s+(?:hai|hua|h|hain))?$"
                    r"|^(?:what(?:'s|\s+is)\s+the\s+)?time\s+in\s+(.{2,30})$")


def _world_time(text):
    m = _WT_RE.match(text)
    if not m:
        return None
    try:
        import extra_skills
    except Exception:
        return None
    place = (m.group(1) or m.group(2) or "").strip()
    city = extra_skills.find_city(place)
    if city is None:
        return None
    if extra_skills._CITY_TZ[city] == "Asia/Kolkata":
        return _tool("get_time")                 # Indian city = local time
    return _tool("world_time", {"city": place})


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


_REPEAT_RE = re.compile(
    r"^(?:(?:phir|fir|dobara|ek\s+baar\s+aur|firse|phirse|phir\s+se|fir\s+se)\s+(?:se\s+)?(?:bolo|bolna|batao|sunao|kaho|bol\s*do)"
    r"|repeat\s*(?:karo|kar\s*do|kardo|that|please)?|(?:kya|kyaa)\s+(?:kaha|bola|bole|boli)(?:\s+(?:tumne|aapne))?"
    r"|samajh\s+nahi\s+aaya\s+(?:phir|fir|dobara)\s+(?:se\s+)?(?:bolo|batao)|say\s+(?:that\s+)?again|sorry\s+kya\s+kaha)$")


def wants_repeat(text):
    """'dobara bolo', 'kya kaha', 'repeat karo' -> say the last reply again."""
    return bool(_REPEAT_RE.match(_clean(text)))


def last_reply(history):
    for m in reversed(history or []):
        if isinstance(m, dict) and m.get("role") == "assistant" and str(m.get("content") or "").strip():
            return str(m["content"]).strip()
    return None


_STANDBY_WORDS = ("so jao", "soja", "soo jao", "su jao", "sujao", "gojao", "so jaa", "sleep",
                  "standby", "band ho ja", "chup ho ja", "shant ho ja", "good night")
_DEVICE = re.compile(r"\b(?:pc|laptop|computer|system|screen|monitor|display|windows)\b")


def wants_standby(text):
    """'so jao' / 'good night' put NOVA on standby - but 'PC ko sleep karo'
    is a command for the computer (sleep_pc), not for NOVA."""
    low = re.sub(r"\s+", " ", re.sub(r"[^a-z ]", " ", str(text or "").lower())).strip()
    if not any(w in low for w in _STANDBY_WORDS):
        return False
    return not _DEVICE.search(low)


# ------------------------------------------------- loop control words ---
_STOP_WORDS = {"stop", "ruko", "ruk", "chup", "bas", "shant", "shh", "quiet", "enough", "khamosh"}
_STOP_FILLER = {"karo", "kar", "do", "jao", "ja", "ho", "it", "yaar", "bhai", "ab", "abhi", "please",
                "na", "speaking", "bolna", "bolo", "mat", "hai", "hojao", "jaao"}


def is_stop_command(text):
    """'stop', 'ruko', 'bas karo', 'chup ho jao' - a request to stop talking.

    Whole words in a SHORT utterance only: "stop watch start karo",
    "bus stand", "basket" or "ruko mat, gaana bajao" are real commands."""
    words = re.findall(r"[a-z]+", _clean(text))
    if not words or len(words) > 4:
        return False
    if not any(w in _STOP_WORDS for w in words):
        return False
    return all(w in _STOP_WORDS or w in _STOP_FILLER for w in words) and "mat" not in words


_BYE_RE = re.compile(r"^(?:ok\s+|okay\s+|accha\s+|theek\s+hai\s+)?(?:bye(?:\s+bye)?|goodbye|good\s+bye|tata|ta\s+ta|alvida"
                     r"|exit|quit|shutdown|band\s+ho\s+jao|nova\s+band\s+karo|exit\s+karo|program\s+band\s+karo)"
                     r"(?:\s+(?:nova|boss|bye|ji|dost))*$")


def is_bye(text):
    """'bye', 'alvida', 'exit' end NOVA - but 'PC shutdown karo' or
    'maybe' are not goodbyes."""
    t = re.sub(r"[^a-z ]", " ", str(text or "").lower())
    t = re.sub(r"\s+", " ", t).strip()
    t = re.sub(r"^(?:(?:hey|ok|okay)\s+)?nova\s+", "", t)
    return bool(_BYE_RE.match(t))


_WAKE_ONLY_RE = re.compile(r"^(?:(?:hey|hi|hello|haan|ha|arey|are|arre|oye|ok|suno|sun)\s*)*(?:nova|boss|jarvis)?\s*"
                           r"(?:uth\s+jao|utho|jago|jaag\s+jao|wapas\s+aao|wapas\s+aa\s+jao|aa\s+jao|suno|sun\s+rahe\s+ho|hello|hi|hey)?$")


def is_wake_only(text):
    """True when the words only wake NOVA up ("nova", "uth jao", "hello")
    and carry no command of their own."""
    t = re.sub(r"[^a-z ]", " ", str(text or "").lower())
    t = re.sub(r"\s+", " ", t).strip()
    return not t or bool(_WAKE_ONLY_RE.match(t))


# ------------------------------------------------------ compound command ---
_SPLIT_RE = re.compile(r"\s*,?\s*\b(?:aur\s+phir|aur\s+fir|or\s+phir|or\s+fir|uske\s+baad|iske\s+baad|and\s+then"
                       r"|phir|fir|then)\b(?!\s+se\b)\s*,?\s*")


def split_compound(text):
    """'dark mode karo phir light mode karo' -> ['dark mode karo', 'light mode karo'].
    [] when the text is a single command."""
    t = str(text or "").strip()
    if not _SPLIT_RE.search(t.lower()):
        return []
    parts = [p.strip(" ,.") for p in _SPLIT_RE.split(t.lower())]
    parts = [p for p in parts if p]
    if len(parts) < 2 or len(parts) > 4:
        return []
    return parts


def route_after(text, previous_tools):
    """route() for one part of a compound command; a riddle answer right after
    'paheli pucho' counts even though no riddle is pending yet."""
    d = route(text)
    if d is not None:
        return d
    if "riddle" in (previous_tools or ()):
        if re.match(r"^(?:(?:paheli\s+ka\s+)?(?:jawab|answer|uttar)\s*(?:bhi\s+)?(?:batao|bata\s*do|kya\s+hai|bolo|do|sunao))$",
                    _clean(text)):
            return _tool("riddle_answer")
    return None


def route(text):
    """Decision dict for a short, unambiguous command, else None."""
    try:
        import hinglish
        text = hinglish.normalize(text)
    except Exception:
        pass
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
    for extra in (_expense, _finance, _bmi, _date_q, _world_time, _currency, _riddle_guess):
        d = extra(t)
        if d:
            return d
    if len(t) <= 50:
        return _maths(t)
    return None
