"""
NOVA Reminders - time-based yaad dilana.
"""
import os
import re
import json
import datetime
import threading
import time

DB_PATH = os.environ.get("NOVA_REMINDERS_PATH") or os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "reminders.json"
)
_lock = threading.Lock()
_reminders = []
_stop = False
# True when reminders.json exists but could not be read as a list. The next
# save first moves that file aside (reminders.json.corrupt-<time>) instead of
# overwriting the user's reminders with an empty list.
_load_failed = False
_bad_seen = set()          # malformed entries already reported (not written to the file)


def _load():
    global _reminders, _load_failed
    _load_failed = False
    if not os.path.exists(DB_PATH):
        _reminders = []
        return
    try:
        with open(DB_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, list):
            raise ValueError("reminders.json is not a list")
        _reminders = data
    except Exception as e:
        _reminders = []
        _load_failed = True
        print(f"[reminders] reminders.json padh nahi paaya ({type(e).__name__}); "
              f"file ko chhua nahi gaya, agle save se pehle backup banega")


def _save():
    """Atomic write (tmp + os.replace): a crash never leaves half a file."""
    global _load_failed
    tmp = "%s.tmp-%d" % (DB_PATH, os.getpid())
    try:
        if _load_failed and os.path.exists(DB_PATH):
            stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
            backup, n = "%s.corrupt-%s" % (DB_PATH, stamp), 1
            while os.path.exists(backup):              # never overwrite an older backup
                n += 1
                backup = "%s.corrupt-%s-%d" % (DB_PATH, stamp, n)
            os.replace(DB_PATH, backup)
            print(f"[reminders] purani unreadable file yahan rakhi: {os.path.basename(backup)}")
        _load_failed = False
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(_reminders, f, indent=2, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, DB_PATH)
        return True
    except Exception as e:
        print(f"[reminders] save fail: {type(e).__name__}: {e}")
        try:
            os.remove(tmp)
        except OSError:
            pass
        return False


def _due_time(r):
    """Naive local datetime of a stored reminder, or None for a malformed entry
    (kept, never fired). A timestamp with a UTC offset is converted to local
    time, so it can be compared with datetime.now()."""
    try:
        t = datetime.datetime.fromisoformat(r["when"])
        if t.tzinfo is not None:
            t = t.astimezone().replace(tzinfo=None)
        return t
    except Exception:
        return None


# ---------- TIME PARSING ----------
#
# Rules (README "Reminders" section has the user-facing version):
# * Every number in the text must belong to something understood (a duration,
#   a clock time, ISO date-time). Anything else -> None, so NOVA asks again
#   instead of silently guessing ("25 dec shaam 6 baje" is NOT "today 18:00").
# * Words are matched as whole words: "shaam"/"kaam"/"naam" are not "am",
#   "kalpana" is not "kal".
# * Period words fix AM/PM: subah/morning, dopahar/afternoon, shaam/evening,
#   raat/night (raat 12 = midnight, raat 1-4 = early morning).
# * am/pm needs an hour 1-12 ("13 pm" is refused).
# * "HH:MM" without baje/am/pm/period word is a 24-hour time ("5:30" = 05:30).
# * An hour 1-12 with only "baje"/"at" is ambiguous:
#     - today: the next of h AM / h PM that is still ahead ("5 baje" at 08:00 -> 17:00)
#     - on a later day (kal/parso): 7-11 -> AM, 12 -> noon, 1-6 -> PM.
# * kal/tomorrow = +1 day, parso = +2, aaj/today/tonight = today. A clock
#   time that has already passed rolls to tomorrow only when no day was named.

_WORD_RE = r"(?<![a-z0-9]){}(?![a-z0-9])"


def _has_word(t, words):
    return any(re.search(_WORD_RE.format(re.escape(w)), t) for w in words)


_DAY_WORDS = (
    (2, ("day after tomorrow", "parso", "parson", "parsoon", "parsu")),
    (1, ("tomorrow", "kal", "kl")),
    (0, ("today", "aaj", "aj", "tonight")),
)
# 24h hours a period word can mean (start inclusive, end exclusive; night wraps).
_PERIODS = (
    ("morning", ("subah", "subha", "savere", "sawere", "savera", "morning"), (1, 12), 9),
    ("afternoon", ("dopahar", "dopehar", "dupahar", "dophar", "afternoon"), (11, 18), 14),
    ("evening", ("shaam", "sham", "evening"), (15, 23), 18),
    ("night", ("raat", "night", "tonight"), (19, 5), 21),
)
_UNITS = (
    (("seconds", "second", "secs", "sec"), 1),
    (("minutes", "minute", "mins", "min", "minat"), 60),
    (("hours", "hour", "hrs", "hr", "ghanton", "ghante", "ghanta"), 3600),
    (("days", "day", "din"), 86400),
)
_UNIT_ALT = "|".join(w for words, _ in _UNITS for w in words)
_FRACTIONS = {"aadha": 0.5, "aadhe": 0.5, "adha": 0.5, "half an": 0.5, "half": 0.5,
              "dedh": 1.5, "derh": 1.5, "dhai": 2.5, "dhaai": 2.5, "dhaee": 2.5}
_FRACTION_ALT = "|".join(sorted((re.escape(w) for w in _FRACTIONS), key=len, reverse=True))
_REL_TRIGGERS = ("in", "baad", "mein", "me", "main", "later", "after", "from now")
# Date words this parser does NOT understand. If one is present the text is
# refused (NOVA asks again) instead of being dropped: "monday at 5" must never
# become "today 17:00". Ambiguous short forms (sun = "listen", may, sat, wed,
# mar) are left out on purpose.
_UNSUPPORTED_DATE_WORDS = (
    "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
    "mon", "tue", "tues", "thu", "thur", "thurs", "fri",
    "somvar", "somwar", "mangalvar", "mangalwar", "budhvar", "budhwar", "guruvar", "guruwar",
    "brihaspativar", "shukravar", "shukrawar", "shanivar", "shaniwar", "ravivar", "raviwar",
    "itvaar", "itwar", "etwar",
    "january", "february", "march", "april", "june", "july", "august", "september",
    "october", "november", "december",
    "jan", "feb", "apr", "jun", "jul", "aug", "sep", "sept", "oct", "nov", "dec",
    "next", "agle", "agla", "agli", "week", "weekend", "hafte", "hafta", "month", "mahine",
    "mahina", "year", "saal", "tarikh", "tareekh", "date",
)


# Weekdays (English + Hindi). "monday 5 baje" = the coming Monday; said ON a
# Monday it means today if that time is still ahead, else next Monday.
# "agle/next/coming monday" = the next Monday after today (never today).
_WEEKDAYS = (
    (0, ("monday", "somvar", "somwar")),
    (1, ("tuesday", "mangalvar", "mangalwar")),
    (2, ("wednesday", "budhvar", "budhwar")),
    (3, ("thursday", "guruvar", "guruwar", "brihaspativar", "veervar", "virvar")),
    (4, ("friday", "shukravar", "shukrawar")),
    (5, ("saturday", "shanivar", "shaniwar")),
    (6, ("sunday", "ravivar", "raviwar", "itvaar", "itwar", "etwar")),
)
_STRICT_NEXT = ("next", "agle", "agla", "agli", "coming", "aane wale", "aane wala", "aane wali")
_WEEKDAY_RE = re.compile(
    r"(?<![a-z0-9])(?:(%s|this)\s+)?(%s)(?:\s+ko)?(?![a-z0-9])" % (
        "|".join(re.escape(w) for w in _STRICT_NEXT),
        "|".join(re.escape(w) for _, words in _WEEKDAYS for w in words)))


def _weekday(t, now):
    """(offset_days or None, text without the weekday, today_ok, error)."""
    hits = list(_WEEKDAY_RE.finditer(t))
    if not hits:
        return None, t, False, False
    days = {next(d for d, words in _WEEKDAYS if m.group(2) in words) for m in hits}
    if len(days) > 1 or len(hits) > 1:
        return None, t, False, True              # "monday ya tuesday", repeated day
    m = hits[0]
    day = days.pop()
    strict = m.group(1) in _STRICT_NEXT
    offset = (day - now.weekday()) % 7
    today_ok = offset == 0 and not strict
    if offset == 0 and strict:
        offset = 7
    rest = re.sub(r"\s+", " ", t[:m.start()] + " " + t[m.end():]).strip()
    return offset, rest, today_ok, False


def _in_range(hour, rng):
    lo, hi = rng
    return lo <= hour < hi if lo < hi else (hour >= lo or hour < hi)


def _normalize(text):
    try:
        import hinglish                  # "5 bhaje", "har paanch minute", "रोज सुबा आट baje"
        text = hinglish.normalize(text)
    except Exception:
        pass
    t = " " + str(text).lower().strip() + " "
    t = re.sub(r"(?<![a-z])a\.\s?m\.?", " am ", t)
    t = re.sub(r"(?<![a-z])p\.\s?m\.?", " pm ", t)
    t = re.sub(r"o'\s?clock|o\s+clock|o\u2019clock", " oclock ", t)
    t = re.sub(r"(\d)(am|pm|baje|bje)(?![a-z])", r"\1 \2", t)
    t = re.sub(r"(?<![0-9:.])12\s+noon(?![a-z])", " 12 pm ", t)
    t = re.sub(r"(?<![0-9:.])12\s+midnight(?![a-z])", " 12 am ", t)
    return re.sub(r"\s+", " ", t).strip()


def _day_offset(t):
    """(offset or None, conflict)."""
    found = set()
    for off, words in _DAY_WORDS:
        for w in words:
            pat = _WORD_RE.format(re.escape(w))
            if re.search(pat, t):
                found.add(off)
                t = re.sub(pat, " ", t)        # "day after tomorrow" is not also "tomorrow"
    if len(found) > 1:
        return None, True
    return (found.pop() if found else None), False


def _period(t):
    """(name, range, default_hour) or None; 'error' when two periods conflict."""
    found = [(name, rng, default) for name, words, rng, default in _PERIODS if _has_word(t, words)]
    if "noon" in t.split() or _has_word(t, ("midday",)):
        found.append(("noon", (12, 13), 12))
    if _has_word(t, ("midnight", "aadhi raat")):
        found = [p for p in found if p[0] != "night"] + [("midnight", (0, 1), 0)]
    names = {p[0] for p in found}
    if len(names) > 1:
        return "error"
    return found[0] if found else None


def _relative(t, now):
    """Durations like '10 minute baad', 'in 2 hours 30 minutes', 'aadha ghanta baad'."""
    if not _has_word(t, _REL_TRIGGERS):
        return None
    total = 0.0
    rest = t
    pat = re.compile(r"(?<![a-z0-9:.])(\d+|%s)\s*(%s)(?![a-z])" % (_FRACTION_ALT, _UNIT_ALT))
    matched = False
    for m in pat.finditer(t):
        qty = m.group(1)
        num = float(qty) if qty.isdigit() else _FRACTIONS[qty]
        unit = next(sec for words, sec in _UNITS if m.group(2) in words)
        total += num * unit
        matched = True
        rest = rest.replace(m.group(0), " ", 1)
    if not matched or re.search(r"\d", rest) or total <= 0:
        return None
    if total > 366 * 86400:
        return None
    return now + datetime.timedelta(seconds=total)


_CLOCK_PATTERNS = (
    # saadhe 5 baje = 5:30, sawa 5 = 5:15, paune 5 = 4:45
    ("frac", re.compile(r"(?<![a-z0-9])(saadhe|sadhe|sade|saade|sawa|sava|paune|pone)\s+(\d{1,2})"
                        r"(?:\s*(baje|bje|am|pm|oclock))?(?![a-z0-9])")),
    # dedh baje = 1:30, dhai baje = 2:30
    ("word", re.compile(r"(?<![a-z0-9])(dedh|derh|dhai|dhaai)\s+(baje|bje)(?![a-z0-9])")),
    ("clock", re.compile(r"(?<![a-z0-9:.])(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm|baje|bje|oclock)(?![a-z0-9])")),
    ("colon", re.compile(r"(?<![a-z0-9:.])(\d{1,2})[:.](\d{2})(?![a-z0-9:.])")),
    ("bare", re.compile(r"(?<![a-z0-9:.])(?:at|subah|subha|savere|sawere|morning|dopahar|dopehar|"
                        r"dupahar|afternoon|shaam|sham|evening|raat|night|tonight)\s+"
                        r"(\d{1,2})(?![a-z0-9:.])(?!\s*(?:%s)(?![a-z]))" % _UNIT_ALT)),
)


def _find_clock(t):
    """-> (hour, minute, kind, suffix, rest) | None | 'error'.

    kind: '24h' (exact), '12h' (needs AM/PM from suffix/period/heuristic).
    """
    hits = []
    taken = []
    for name, pat in _CLOCK_PATTERNS:
        for m in pat.finditer(t):
            span = m.span()
            if any(a < span[1] and span[0] < b for a, b in taken):
                continue
            taken.append(span)
            hits.append((name, m))
    if not hits:
        return None
    if len(hits) > 1:
        return "error"
    name, m = hits[0]
    rest = t[:m.start()] + " " + t[m.end():]
    if name == "frac":
        word, h, suffix = m.group(1), int(m.group(2)), m.group(3)
        if not 1 <= h <= 12:
            return "error"
        if word in ("paune", "pone"):
            h, mn = (h - 1) or 12, 45
        elif word in ("sawa", "sava"):
            mn = 15
        else:
            mn = 30
        if suffix in ("am", "pm"):
            return (h % 12) + (12 if suffix == "pm" else 0), mn, "24h", suffix, rest
        return h, mn, "12h", suffix, rest
    if name == "word":
        h, mn = (1, 30) if m.group(1) in ("dedh", "derh") else (2, 30)
        return h, mn, "12h", m.group(2), rest
    if name == "bare":
        # keep the period word in `rest` so it is still seen as a period
        lead = m.group(0)[:m.start(1) - m.start()]
        rest = t[:m.start()] + " " + lead + " " + t[m.end():]
        hs = m.group(1)
        h = int(hs)
        if h > 23:
            return "error"
        if h == 0 or h > 12 or (len(hs) == 2 and hs.startswith("0")):
            return h, 0, "24h", None, rest              # "at 17", "at 0", "at 07"
        return h, 0, "12h", None, rest
    hs, ms = m.group(1), m.group(2)
    h, mn = int(hs), int(ms) if ms else 0
    suffix = m.group(3) if name == "clock" else None
    if mn > 59:
        return "error"
    if suffix in ("am", "pm"):
        if not 1 <= h <= 12:
            return "error"
        return (h % 12) + (12 if suffix == "pm" else 0), mn, "24h", suffix, rest
    if h > 23:
        return "error"
    if h == 0 or h > 12 or (len(hs) == 2 and hs.startswith("0")):
        return h, mn, "24h", suffix, rest
    if name == "colon":
        return h, mn, "24h-colon", suffix, rest        # 24h unless a period word says otherwise
    return h, mn, "12h", suffix, rest


def _iso(t, now):
    m = re.fullmatch(r"(\d{4}-\d{2}-\d{2})[ t](\d{1,2}:\d{2})(?::\d{2})?", t)
    if not m:
        return None, False
    try:
        dt = datetime.datetime.fromisoformat("%sT%s" % (m.group(1), m.group(2).zfill(5)))
    except ValueError:
        return None, True
    return (dt if dt > now else None), True


def parse_clock_on_day(text):
    """Clock part only, for a day that is NOT today (calendar dates like '25 dec').

    Returns (hour, minute, next_day) or None. next_day is True for 'raat 2 baje'
    style times (early morning after that day's night).
    """
    t = _normalize(text)
    if re.fullmatch(r"\d{1,2}", t):
        t += " baje"
    return _resolve_on_day(t)


def _resolve_on_day(t):
    if _has_word(t, _UNSUPPORTED_DATE_WORDS):
        return None
    offset, conflict = _day_offset(t)
    if conflict or offset is not None:
        return None                     # "25 dec kal 6 baje" contradicts itself
    period = _period(t)
    if period == "error":
        return None
    clock = _find_clock(t)
    if clock == "error":
        return None
    if clock is None:
        if period is None or re.search(r"\d", t):
            return None
        return period[2], 0, False
    h, mn, kind, _suffix, rest = clock
    if re.search(r"\d", rest):
        return None
    hour = _pick_hour(h, kind, period, None)
    if hour is None:
        return None
    return hour, mn, bool(period and period[0] in ("night", "midnight") and hour < 5)


def _pick_hour(h, kind, period, now_and_day, minute=0):
    """Resolve a parsed hour to 0-23 (None = contradiction).

    now_and_day: (now, base_date) when the time is for today with no day word
    (ambiguous hours use the next occurrence), else None (daytime heuristic).
    """
    if kind in ("24h", "24h-colon") and (kind == "24h" or period is None):
        if period is not None and not _in_range(h, period[1]):
            return None
        return h
    candidates = [h % 12, h % 12 + 12]
    if period is not None:
        ok = [c for c in candidates if _in_range(c, period[1])]
        return ok[0] if len(ok) == 1 else None
    if now_and_day is not None:
        now, base = now_and_day
        ahead = sorted(c for c in candidates
                       if datetime.datetime(base.year, base.month, base.day, c, minute) > now)
        return ahead[0] if ahead else None
    # a later day, no AM/PM given: daytime reading
    if h == 12:
        return 12
    return h + 12 if h <= 6 else h


def _parse_time(when_text, now=None):
    """Natural text se datetime nikalo. Return datetime or None (None = poochho)."""
    now = now or datetime.datetime.now()
    t = _normalize(when_text or "")
    if not t:
        return None

    iso, was_iso = _iso(t, now)
    if was_iso:
        return iso
    wd_offset, t, wd_today_ok, wd_error = _weekday(t, now)
    if wd_error or _has_word(t, _UNSUPPORTED_DATE_WORDS):
        return None

    offset, conflict = _day_offset(t)
    if conflict:
        return None
    if wd_offset is not None:
        if offset is not None:
            return None                          # "kal monday": two days
        if wd_today_ok:
            # Said on that weekday: today if the time is still ahead ...
            return (_finish(t, now, 0) or _finish(t, now, 7))
        return _finish(t, now, wd_offset)
    return _finish(t, now, offset)


def _finish(t, now, offset):
    """Resolve the clock/period/relative part of `t` on day `offset` (None = no day named)."""
    period = _period(t)
    if period == "error":
        return None
    clock = _find_clock(t)
    if clock == "error":
        return None

    if clock is None:
        rel = _relative(t, now)
        if rel is not None:
            return rel if offset is None and period is None else None
        if re.search(r"\d", t):
            return None
        if period is None:
            if offset is not None and offset >= 1:
                return (now + datetime.timedelta(days=offset)).replace(
                    hour=9, minute=0, second=0, microsecond=0)
            return None
        h, mn, kind = period[2], 0, "24h"
        rest = t
    else:
        h, mn, kind, _suffix, rest = clock
        if re.search(r"\d", rest):
            return None

    base = (now + datetime.timedelta(days=offset or 0)).date()
    use_next = offset is None or offset == 0
    hour = _pick_hour(h, kind, period, (now, base) if use_next and kind == "12h" else None, mn)
    if hour is None:
        if offset is None and kind == "12h" and period is None:
            # nothing ahead today -> tomorrow, earliest reading
            base = base + datetime.timedelta(days=1)
            hour = h % 12
        else:
            return None
    night_wrap = bool(period and period[0] in ("night", "midnight") and hour < 5)
    if night_wrap and offset is not None:
        base = base + datetime.timedelta(days=1)     # "kal raat 2 baje" = after tomorrow's night
    target = datetime.datetime(base.year, base.month, base.day, hour, mn)
    if target <= now:
        if offset is not None:
            return None                              # "aaj 5 am" at noon: already gone
        target += datetime.timedelta(days=1)
    return target


# ---------- REPEATING REMINDERS ----------
# "roz subah 8 baje dawai", "har 2 ghante paani", "har monday 10 baje standup",
# "weekdays 9 baje". Stored as {"repeat": {...}}; after each announcement the
# same entry moves to its next time instead of being marked done.

_MIN_INTERVAL = 5 * 60            # "har 1 minute" would spam - refused
_MAX_INTERVAL = 24 * 3600
_DAILY_RE = re.compile(r"(?<![a-z0-9])(?:roz|rozana|rozaana|roj|daily|everyday|every\s+day|"
                       r"har\s+din|har\s+roz|pratidin|each\s+day)(?![a-z0-9])(?:\s+(?:ko|se))?")
_DAILY_PERIOD_RE = re.compile(r"(?<![a-z0-9])(?:har|every|each)\s+(?=(?:subah|subha|savere|morning|"
                              r"dopahar|afternoon|shaam|sham|evening|raat|night)(?![a-z0-9]))")
_WEEKDAYS_RE = re.compile(r"(?<![a-z0-9])(?:weekdays|har\s+weekday|every\s+weekday|"
                          r"kaam\s+wale\s+din|working\s+days|monday\s+se\s+friday(?:\s+tak)?)(?![a-z0-9])")
_INTERVAL_RE = re.compile(r"(?<![a-z0-9])(?:har|every|each)\s+(?:(\d+|aadhe|adhe|aadha|dedh|derh|dhai|half\s+an)\s+)?"
                          r"(minute|minutes|mins|min|ghante|ghanta|ghanton|hour|hours|hr|hrs)(?![a-z0-9])"
                          r"|(?<![a-z0-9])(hourly)(?![a-z0-9])")
_WEEKLY_RE = None                 # built lazily from _WEEKDAYS (defined above)
_REPEAT_LABELS = {"daily": "roz", "weekdays": "har kaam wale din (Mon-Fri)"}


def _weekly_re():
    global _WEEKLY_RE
    if _WEEKLY_RE is None:
        names = "|".join(re.escape(w) for _, words in _WEEKDAYS for w in words)
        _WEEKLY_RE = re.compile(r"(?<![a-z0-9])(?:har|every|each)\s+(?=(?:%s)(?![a-z0-9]))" % names)
    return _WEEKLY_RE


def parse_repeat(text):
    """(repeat dict or None, text without the repeat words, error)."""
    t = _normalize(text or "")
    found = []
    m = _INTERVAL_RE.search(t)
    if m:
        if m.group(3):
            qty, unit = "1", "hour"
        else:
            qty, unit = m.group(1) or "1", m.group(2)
        num = float(qty) if qty.isdigit() else _FRACTIONS.get(qty, {"adhe": 0.5}.get(qty, 0))
        secs = num * (3600 if unit.startswith(("ghant", "hour", "hr")) else 60)
        found.append(({"kind": "interval", "seconds": int(secs)}, m))
    for rx, kind in ((_WEEKDAYS_RE, "weekdays"), (_DAILY_RE, "daily"),
                     (_DAILY_PERIOD_RE, "daily"), (_weekly_re(), "weekly")):
        m2 = rx.search(t)
        if m2:
            found.append(({"kind": kind}, m2))
    if not found:
        return None, t, False
    kinds = {f[0]["kind"] for f in found}
    if len(kinds) > 1:
        return None, t, True             # "roz har 2 ghante" - unclear
    rep, m = found[0]
    if rep["kind"] == "interval" and not (_MIN_INTERVAL <= rep["seconds"] <= _MAX_INTERVAL):
        return None, t, True
    rest = t
    for _r, mm in sorted(found, key=lambda f: f[1].start(), reverse=True):
        rest = rest[:mm.start()] + " " + rest[mm.end():]
    return rep, re.sub(r"\s+", " ", rest).strip(), False


def _step(rep, t):
    """Next occurrence after datetime t for one repeat rule."""
    kind = rep.get("kind")
    if kind == "interval":
        return t + datetime.timedelta(seconds=int(rep["seconds"]))
    if kind == "weekly":
        return t + datetime.timedelta(days=7)
    if kind == "weekdays":
        t = t + datetime.timedelta(days=1)
        while t.weekday() >= 5:
            t = t + datetime.timedelta(days=1)
        return t
    return t + datetime.timedelta(days=1)          # daily


def _valid_repeat(rep):
    if not isinstance(rep, dict):
        return False
    kind = rep.get("kind")
    if kind == "interval":
        try:
            return _MIN_INTERVAL <= int(rep.get("seconds")) <= _MAX_INTERVAL
        except (TypeError, ValueError):
            return False
    return kind in ("daily", "weekly", "weekdays")


def next_due(rep, t, now):
    """First occurrence of the rule strictly after `now` (missed ones skipped)."""
    if rep.get("kind") == "interval" and t <= now:
        step = int(rep["seconds"])
        missed = int((now - t).total_seconds() // step) + 1
        return t + datetime.timedelta(seconds=step * missed)
    while t <= now:
        t = _step(rep, t)
    return t


def parse_reminder(when_text, now=None):
    """(first datetime, repeat dict or None); (None, None) = ask again."""
    now = now or datetime.datetime.now()
    rep, rest, err = parse_repeat(when_text)
    if err:
        return None, None
    if rep is None:
        return _parse_time(when_text, now), None
    if rep["kind"] == "interval":
        # Only filler words may remain ("paani peene ki yaad dilana"); a clock
        # ("har ghante 9 baje se") is not understood yet -> ask again.
        if re.search(r"\d", rest) or _period(rest) not in (None,) or _day_offset(rest)[0] is not None:
            return None, None
        return now + datetime.timedelta(seconds=rep["seconds"]), rep
    first = None
    if rep["kind"] in ("daily", "weekdays"):
        # "roz 9 baje" is a habit: later-day rules (7-11 AM, 12 noon, 1-6 PM),
        # not "the next 9 o'clock" - otherwise at 10 AM it would mean 9 PM daily.
        clock = _resolve_on_day(_normalize(rest))
        if clock is not None:
            hh, mn, next_day = clock
            # ("roz raat 2 baje" = 02:00 every day, so next_day needs no shift)
            first = now.replace(hour=hh, minute=mn, second=0, microsecond=0)
            while first <= now:
                first = first + datetime.timedelta(days=1)
    if first is None:
        first = _parse_time(rest, now)
    if first is None:
        return None, None
    if rep["kind"] == "weekdays":
        while first.weekday() >= 5:
            first = first + datetime.timedelta(days=1)
    if rep["kind"] == "weekly" and _WEEKDAY_RE.search(rest) is None:
        return None, None
    return first, rep


def parse_reminder_time(when_text, now=None):
    """Like _parse_time but also understands repeating phrases."""
    return parse_reminder(when_text, now)[0]


def _repeat_label(rep, first):
    if not rep:
        return ""
    kind = rep.get("kind")
    if kind == "interval":
        secs = int(rep["seconds"])
        if secs % 3600 == 0:
            n = secs // 3600
            return "har ghante" if n == 1 else f"har {n} ghante"
        return f"har {secs // 60} minute"
    if kind == "weekly":
        return "har " + first.strftime("%A")
    return _REPEAT_LABELS.get(kind, "roz")


def add_reminder(text, when_text):
    """Reminder add karo. Parse fail ho to clarification maango."""
    target, repeat = parse_reminder(when_text)

    if not target:
        return ("Boss, samay samajh nahi aaya. Aise bolo: "
                "'5 baje', '10 minute baad', 'kal subah 9 baje', "
                "'roz subah 8 baje', 'har 2 ghante'. Dobara try karo.")

    entry = {
        "text": text,
        "when": target.isoformat(),
        "created": datetime.datetime.now().isoformat(),
        "done": False,
    }
    if repeat:
        entry["repeat"] = repeat
    with _lock:
        _reminders.append(entry)
        saved = _save()

    time_str = target.strftime("%I:%M %p")
    date_str = target.strftime("%d %b")
    if repeat:
        label = _repeat_label(repeat, target)
        if repeat["kind"] == "interval":
            msg = f"Theek hai Boss, {label} yaad dilaunga: {text} (pehli baar {time_str})"
        else:
            msg = f"Theek hai Boss, {label} {time_str} pe yaad dilaunga: {text} (pehli baar {date_str})"
    else:
        msg = f"Theek hai Boss, {date_str} ko {time_str} pe yaad dilaunga: {text}"
    if not saved:
        msg += " (file save nahi hui - NOVA band hone par yeh reminder kho jaayega)"
    return msg


def _words_of(text):
    return [w for w in re.findall(r"[a-z0-9\u0900-\u097f]+", str(text or "").lower())
            if w not in ("wala", "wali", "wale", "reminder", "reminders", "ka", "ki", "ke",
                         "hatao", "hata", "do", "delete", "karo", "band", "cancel", "remove")]


def delete_reminder(query):
    """Delete the ONE pending reminder matching `query` (all its words).
    Several matches -> nothing deleted, NOVA lists them and asks which."""
    words = _words_of(query)
    if not words:
        return "Kaunsa reminder hatana hai? Uska naam bolo, jaise 'chai wala reminder hatao'."
    with _lock:
        pending = [r for r in _reminders if isinstance(r, dict) and not r.get("done")]
        matches = [r for r in pending
                   if all(w in _words_of(r.get("text", "")) or w in str(r.get("text", "")).lower()
                          for w in words)]
        if len(matches) == 1:
            r = matches[0]
            _reminders[:] = [x for x in _reminders if x is not r]
            saved = _save()
            msg = f"'{r.get('text', '')}' wala reminder hata diya Boss."
            return msg if saved else msg + " (file save nahi hui)"
    if not matches:
        return f"'{' '.join(words)}' se koi reminder nahi mila."
    names = ", ".join("'" + str(r.get("text", "")) + "'" for r in matches[:5])
    return f"Boss, {len(matches)} reminders milte hain: {names}. Thoda saaf bolo kaunsa hatana hai."


def list_reminders():
    with _lock:
        pending = [r for r in _reminders if isinstance(r, dict) and not r.get("done")]
    if not pending:
        return "Koi reminder nahi hai."
    out = ["Tumhare reminders:"]
    for r in sorted(pending, key=lambda x: _due_time(x) or datetime.datetime.max):
        t = _due_time(r)
        when = t.strftime('%d %b %I:%M %p') if t else "samay kharab"
        rep = r.get("repeat")
        tag = f" ({_repeat_label(rep, t)})" if t and _valid_repeat(rep) else ""
        out.append(f"  {when} - {r.get('text', '')}{tag}")
    return "\n".join(out)


def clear_reminders():
    global _reminders
    with _lock:
        count = len([r for r in _reminders if isinstance(r, dict) and not r.get("done")])
        _reminders = []
        _save()
    return f"{count} reminders saaf kar diye."


def _collect_due(now):
    """Due, not-yet-done reminder entries (the stored dicts), oldest first.

    A malformed entry (bad/missing `when`, missing/empty `text`) is skipped and
    reported once instead of stopping every other reminder from firing.
    Nothing is marked done here - see _fire_due().
    """
    due = []
    with _lock:
        for r in _reminders:
            if not isinstance(r, dict) or r.get("done"):
                continue
            t = _due_time(r)
            text = r.get("text")
            if t is None or not isinstance(text, str) or not text.strip():
                key = repr(sorted(r.items(), key=lambda kv: str(kv[0])))
                if key not in _bad_seen:
                    _bad_seen.add(key)
                    print(f"[reminder] kharab entry skip: {str(text or '')[:40]!r}")
                continue
            if now >= t:
                due.append((t, r))
    return [r for _t, r in sorted(due, key=lambda x: x[0])]


def _fire_due(on_fire, now):
    """Announce each due reminder, then mark THAT one done and save.

    on_fire() speaks and runs OUTSIDE the lock, so adding/listing reminders
    never waits for speech. Completion is persisted per reminder after its
    announcement: if NOVA exits halfway through several due reminders, the
    ones not yet announced are still pending on the next start (a crash during
    an announcement can repeat that one; it can never silently drop it).
    """
    fired = []
    for r in _collect_due(now):
        with _lock:
            # cleared/deleted (or already done) while an earlier one was speaking
            if r.get("done") or not any(x is r for x in _reminders):
                continue
        text = r["text"]
        print(f"[reminder] Fire: {text}")
        try:
            on_fire(text)
        except Exception as e:
            print(f"[reminder] fire fail: {e}")
        with _lock:
            rep = r.get("repeat")
            t = _due_time(r)
            if _valid_repeat(rep) and t is not None:
                # repeating: same entry moves to its next time (missed ones skipped)
                r["when"] = next_due(rep, t, now).isoformat()
            else:
                r["done"] = True
            _save()
        fired.append(text)
    return fired


def _check_loop(on_fire):
    """Background loop - check karo reminders."""
    global _stop
    while not _stop:
        try:
            _fire_due(on_fire, datetime.datetime.now())
        except Exception as e:
            print(f"[reminder] loop fail: {e}")
        time.sleep(15)


def start_watcher(on_fire):
    _load()
    t = threading.Thread(target=_check_loop, args=(on_fire,), daemon=True)
    t.start()
    print("[reminders] Watcher started")


def stop_watcher():
    global _stop
    _stop = True


# ---------- TOOL WRAPPERS ----------
def tool_set_reminder(args):
    text = args.get("text", "").strip()
    when = args.get("when", "").strip()
    if not text:
        return "Kya yaad dilana hai?"
    if not when:
        return "Kab yaad dilana hai? Jaise '5 baje' ya '10 minute baad'"
    return add_reminder(text, when)


def tool_delete_reminder(args):
    a = args if isinstance(args, dict) else {"text": str(args or "")}
    return delete_reminder(a.get("text") or a.get("query") or a.get("name") or "")


def tool_list_reminders(_args=None):
    return list_reminders()


def tool_clear_reminders(_args=None):
    return clear_reminders()


_load()

if __name__ == "__main__":
    # Test
    print(add_reminder("Chai peena", "in 1 minute"))
    print(add_reminder("Meeting", "5 baje"))
    print(list_reminders())
