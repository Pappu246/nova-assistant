"""More NOVA skills - everyday assistant features.

world_time          "New York me kitne baje hain"
convert_currency    "100 dollar kitne rupaye" (live rate, cached; offline -> clear message)
coin_toss / roll_dice / random_number
generate_password   strong password, copied to the clipboard (never spoken)
stopwatch           start / stop / status / reset
network_status      internet chal raha hai? local + public IP
window_action       show desktop, minimize, maximize, snap left/right, switch window
set_theme           Windows dark / light mode (per user, reversible)
daily_briefing      "good morning" - date, weather, reminders, calendar, lists, news
open_latest_download  newest file in Downloads (programs are only SHOWN, never run)
sleep_pc            (asks once)
empty_recycle_bin   (asks once)

Every tool takes one dict and returns a Hinglish string.
"""
import datetime
import json
import os
import re
import secrets
import socket
import string
import subprocess
import sys
import threading
import time
import urllib.request

# =========================================================== world_time ===

_CITY_TZ = {
    "india": "Asia/Kolkata", "delhi": "Asia/Kolkata", "mumbai": "Asia/Kolkata",
    "jaipur": "Asia/Kolkata", "kolkata": "Asia/Kolkata", "bangalore": "Asia/Kolkata",
    "new york": "America/New_York", "newyork": "America/New_York", "america": "America/New_York",
    "usa": "America/New_York", "us": "America/New_York", "washington": "America/New_York",
    "los angeles": "America/Los_Angeles", "california": "America/Los_Angeles",
    "san francisco": "America/Los_Angeles", "seattle": "America/Los_Angeles",
    "chicago": "America/Chicago", "texas": "America/Chicago", "toronto": "America/Toronto",
    "canada": "America/Toronto", "vancouver": "America/Vancouver", "mexico": "America/Mexico_City",
    "brazil": "America/Sao_Paulo", "sao paulo": "America/Sao_Paulo",
    "london": "Europe/London", "uk": "Europe/London", "england": "Europe/London",
    "paris": "Europe/Paris", "france": "Europe/Paris", "berlin": "Europe/Berlin",
    "germany": "Europe/Berlin", "rome": "Europe/Rome", "italy": "Europe/Rome",
    "madrid": "Europe/Madrid", "spain": "Europe/Madrid", "amsterdam": "Europe/Amsterdam",
    "moscow": "Europe/Moscow", "russia": "Europe/Moscow", "istanbul": "Europe/Istanbul",
    "turkey": "Europe/Istanbul", "dubai": "Asia/Dubai", "uae": "Asia/Dubai",
    "abu dhabi": "Asia/Dubai", "saudi": "Asia/Riyadh", "riyadh": "Asia/Riyadh",
    "mecca": "Asia/Riyadh", "makkah": "Asia/Riyadh", "doha": "Asia/Qatar", "qatar": "Asia/Qatar",
    "kuwait": "Asia/Kuwait", "oman": "Asia/Muscat", "muscat": "Asia/Muscat",
    "karachi": "Asia/Karachi", "lahore": "Asia/Karachi", "pakistan": "Asia/Karachi",
    "kathmandu": "Asia/Kathmandu", "nepal": "Asia/Kathmandu", "dhaka": "Asia/Dhaka",
    "bangladesh": "Asia/Dhaka", "colombo": "Asia/Colombo", "sri lanka": "Asia/Colombo",
    "bangkok": "Asia/Bangkok", "thailand": "Asia/Bangkok", "singapore": "Asia/Singapore",
    "malaysia": "Asia/Kuala_Lumpur", "kuala lumpur": "Asia/Kuala_Lumpur",
    "jakarta": "Asia/Jakarta", "indonesia": "Asia/Jakarta", "bali": "Asia/Makassar",
    "hong kong": "Asia/Hong_Kong", "china": "Asia/Shanghai", "beijing": "Asia/Shanghai",
    "shanghai": "Asia/Shanghai", "tokyo": "Asia/Tokyo", "japan": "Asia/Tokyo",
    "seoul": "Asia/Seoul", "korea": "Asia/Seoul", "sydney": "Australia/Sydney",
    "australia": "Australia/Sydney", "melbourne": "Australia/Melbourne",
    "perth": "Australia/Perth", "auckland": "Pacific/Auckland", "new zealand": "Pacific/Auckland",
    "cairo": "Africa/Cairo", "egypt": "Africa/Cairo", "nairobi": "Africa/Nairobi",
    "kenya": "Africa/Nairobi", "johannesburg": "Africa/Johannesburg",
    "south africa": "Africa/Johannesburg", "lagos": "Africa/Lagos", "nigeria": "Africa/Lagos",
}
# Standard offsets (minutes) when the tz database is missing - no DST.
_FALLBACK_OFFSET = {
    "Asia/Kolkata": 330, "America/New_York": -300, "America/Los_Angeles": -480,
    "America/Chicago": -360, "America/Toronto": -300, "America/Vancouver": -480,
    "America/Mexico_City": -360, "America/Sao_Paulo": -180, "Europe/London": 0,
    "Europe/Paris": 60, "Europe/Berlin": 60, "Europe/Rome": 60, "Europe/Madrid": 60,
    "Europe/Amsterdam": 60, "Europe/Moscow": 180, "Europe/Istanbul": 180, "Asia/Dubai": 240,
    "Asia/Riyadh": 180, "Asia/Qatar": 180, "Asia/Kuwait": 180, "Asia/Muscat": 240,
    "Asia/Karachi": 300, "Asia/Kathmandu": 345, "Asia/Dhaka": 360, "Asia/Colombo": 330,
    "Asia/Bangkok": 420, "Asia/Singapore": 480, "Asia/Kuala_Lumpur": 480, "Asia/Jakarta": 420,
    "Asia/Makassar": 480, "Asia/Hong_Kong": 480, "Asia/Shanghai": 480, "Asia/Tokyo": 540,
    "Asia/Seoul": 540, "Australia/Sydney": 600, "Australia/Melbourne": 600,
    "Australia/Perth": 480, "Pacific/Auckland": 720, "Africa/Cairo": 120,
    "Africa/Nairobi": 180, "Africa/Johannesburg": 120, "Africa/Lagos": 60,
}


def find_city(text):
    t = " " + re.sub(r"[^a-z ]", " ", str(text or "").lower()) + " "
    for name in sorted(_CITY_TZ, key=len, reverse=True):
        if " " + name + " " in t:
            return name
    return None


def _city_now(tz_name, utc_now):
    try:
        from zoneinfo import ZoneInfo
        return utc_now.astimezone(ZoneInfo(tz_name)).replace(tzinfo=None)
    except Exception:
        off = _FALLBACK_OFFSET.get(tz_name)
        if off is None:
            return None
        return (utc_now + datetime.timedelta(minutes=off)).replace(tzinfo=None)


def world_time(args, utc_now=None):
    """Args: {city: str}."""
    a = args if isinstance(args, dict) else {"city": str(args or "")}
    raw = str(a.get("city") or a.get("place") or a.get("country") or "")
    city = find_city(raw)
    if city is None:
        return f"Boss, '{raw}' ka time zone nahi pata. Kisi bade shehar ka naam bolo."
    utc_now = utc_now or datetime.datetime.now(datetime.timezone.utc)
    there = _city_now(_CITY_TZ[city], utc_now)
    if there is None:
        return "Boss, time zone data nahi mila (pip install tzdata)."
    here = _city_now("Asia/Kolkata", utc_now)
    diff_min = round((there - here).total_seconds() / 60)
    if diff_min == 0:
        rel = "India jaisa hi time"
    else:
        h, m = divmod(abs(diff_min), 60)
        span = f"{h} ghante" + (f" {m} minute" if m else "") if h else f"{m} minute"
        rel = f"India se {span} {'aage' if diff_min > 0 else 'peeche'}"
    day = ""
    if there.date() != here.date():
        day = " (wahan kal hai)" if there.date() > here.date() else " (wahan abhi pichhli date hai)"
    return f"{city.title()} me abhi {there.strftime('%I:%M %p')}, {there.strftime('%A')} hai{day} - {rel}."


# ===================================================== convert_currency ===

_CURRENCIES = {
    "INR": ("rupee", "rupees", "rupaye", "rupaya", "rupay", "rupiya", "rs", "inr", "₹", "rupaiye"),
    "USD": ("dollar", "dollars", "usd", "$", "doller", "dolar"),
    "EUR": ("euro", "euros", "eur", "€"),
    "GBP": ("pound sterling", "gbp", "british pound", "£", "pounds sterling"),
    "JPY": ("yen", "jpy", "¥"),
    "AED": ("dirham", "dirhams", "aed"),
    "SAR": ("riyal", "riyals", "saudi riyal", "sar"),
    "CNY": ("yuan", "cny", "rmb"),
    "AUD": ("australian dollar", "aud"),
    "CAD": ("canadian dollar", "cad"),
    "SGD": ("singapore dollar", "sgd"),
    "PKR": ("pakistani rupee", "pkr"),
    "NPR": ("nepali rupee", "npr"),
    "BDT": ("taka", "bdt"),
    "CHF": ("franc", "swiss franc", "chf"),
    "RUB": ("ruble", "rouble", "rub"),
    "KWD": ("kuwaiti dinar", "kwd", "dinar"),
    "THB": ("baht", "thb"),
}
_CUR_NAMES = {n: code for code, names in _CURRENCIES.items() for n in names}
_CUR_ALT = "|".join(re.escape(n) for n in sorted(_CUR_NAMES, key=len, reverse=True))
_CUR_RE = re.compile(
    r"^(?:.*?\s)?(\d+(?:\.\d+)?)\s*(%s)\s+(?:to|in|into|ko|me|mein|=|kitne|kitna|se)\s+"
    r"(?:kitne\s+|kitna\s+|indian\s+)?(%s)(?:\s+.*)?$" % (_CUR_ALT, _CUR_ALT))
_RATE_RE = re.compile(r"^(?:aaj\s+(?:ka\s+)?)?(?:1\s+)?(%s)\s+(?:ka\s+)?(?:rate|price|bhav|daam)"
                      r"(?:\s+(?:kya|kitna))?(?:\s+(?:hai|h))?$" % _CUR_ALT)
_rate_cache = {}
RATE_TTL = 6 * 3600


def parse_currency(text):
    """'100 dollar kitne rupaye' -> (100.0, 'USD', 'INR') or None."""
    t = re.sub(r"\s+", " ", str(text or "").lower().replace(",", "")).strip().rstrip("?.!")
    t = re.sub(r"([$€£¥₹])\s*(\d+(?:\.\d+)?)", r"\2 \1", t)
    m = _CUR_RE.match(t)
    if m:
        if re.search(r"\d", t[m.end(3):]):
            return None
        src, dst = _CUR_NAMES[m.group(2)], _CUR_NAMES[m.group(3)]
        return (float(m.group(1)), src, dst) if src != dst else None
    m = _RATE_RE.match(t)
    if m and _CUR_NAMES[m.group(1)] != "INR":
        return 1.0, _CUR_NAMES[m.group(1)], "INR"
    return None


def _fetch_rates(base):
    url = "https://open.er-api.com/v6/latest/" + base
    with urllib.request.urlopen(url, timeout=8) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    if data.get("result") != "success" or not isinstance(data.get("rates"), dict):
        raise ValueError("bad rate data")
    return data["rates"]


def _rates(base, fetch=None):
    hit = _rate_cache.get(base)
    if hit and time.time() - hit[0] < RATE_TTL:
        return hit[1]
    rates = (fetch or _fetch_rates)(base)
    _rate_cache[base] = (time.time(), rates)
    return rates


def _money(x):
    if abs(x) >= 100:
        import skills
        whole, _, frac = ("%.2f" % x).partition(".")
        return skills._indian(int(whole)) + ("." + frac if frac != "00" else "")
    return ("%.4f" % x).rstrip("0").rstrip(".")


def convert_currency(args, fetch=None):
    """Args: {amount: num, from: str, to: str} or {query: '100 dollar to rupee'}."""
    a = args if isinstance(args, dict) else {"query": str(args or "")}
    parsed = parse_currency(a.get("query") or a.get("text") or "") if (a.get("query") or a.get("text")) else None
    if parsed is None and a.get("from"):
        src = _CUR_NAMES.get(str(a.get("from")).lower().strip(), str(a.get("from")).upper().strip())
        dst = _CUR_NAMES.get(str(a.get("to") or "inr").lower().strip(), str(a.get("to") or "INR").upper().strip())
        try:
            parsed = (float(a.get("amount", 1)), src, dst)
        except (TypeError, ValueError):
            parsed = None
    if parsed is None:
        return "Boss, aise bolo: '100 dollar kitne rupaye' ya 'euro ka rate'."
    amount, src, dst = parsed
    if not (re.fullmatch(r"[A-Z]{3}", src) and re.fullmatch(r"[A-Z]{3}", dst)):
        return "Boss, ye currency nahi pehchani."
    try:
        rates = _rates(src, fetch)
    except Exception:
        return "Boss, currency rate abhi nahi mil paaya (internet check karo)."
    rate = rates.get(dst)
    if not isinstance(rate, (int, float)):
        return f"Boss, {src} se {dst} ka rate nahi mila."
    return f"{_money(amount)} {src} = {_money(amount * rate)} {dst} (aaj ka rate)."


# ============================================================ random fun ===

def coin_toss(args=None):
    return "Sikka uchhala... " + ("Heads (chit)!" if secrets.randbelow(2) == 0 else "Tails (pat)!")


def roll_dice(args=None):
    a = args if isinstance(args, dict) else {}
    try:
        count = max(1, min(int(a.get("count", 1)), 10))
        sides = max(2, min(int(a.get("sides", 6)), 1000))
    except (TypeError, ValueError):
        count, sides = 1, 6
    rolls = [secrets.randbelow(sides) + 1 for _ in range(count)]
    if count == 1:
        return f"Dice pe {rolls[0]} aaya!"
    return f"Dice: {', '.join(map(str, rolls))} (total {sum(rolls)})."


def random_number(args=None):
    a = args if isinstance(args, dict) else {}
    try:
        lo, hi = int(a.get("min", 1)), int(a.get("max", 100))
    except (TypeError, ValueError):
        lo, hi = 1, 100
    if lo > hi:
        lo, hi = hi, lo
    if hi - lo > 10 ** 12:
        return "Boss, range bahut badi hai."
    return f"Random number: {lo + secrets.randbelow(hi - lo + 1)}"


def _copy(text):
    try:
        import pyperclip
        pyperclip.copy(text)
        return True
    except Exception:
        pass
    if sys.platform == "win32":
        try:
            p = subprocess.run(["clip"], input=text.encode("utf-16-le"), timeout=5,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            return p.returncode == 0
        except Exception:
            return False
    return False


def make_password(length=16):
    length = max(8, min(int(length), 64))
    pools = [string.ascii_lowercase, string.ascii_uppercase, string.digits, "!@#$%^&*-_=+?"]
    chars = [secrets.choice(p) for p in pools]
    allc = "".join(pools)
    chars += [secrets.choice(allc) for _ in range(length - len(chars))]
    for i in range(len(chars) - 1, 0, -1):          # Fisher-Yates with secrets
        j = secrets.randbelow(i + 1)
        chars[i], chars[j] = chars[j], chars[i]
    return "".join(chars)


def generate_password(args=None, copy=None):
    """Args: {length: 8-64}. Copied to clipboard, NOT spoken aloud."""
    a = args if isinstance(args, dict) else {}
    try:
        length = int(a.get("length", 16))
    except (TypeError, ValueError):
        length = 16
    pw = make_password(length)
    if (copy or _copy)(pw):
        return f"Strong password ({len(pw)} characters) clipboard me copy kar diya Boss - Ctrl+V se paste karo."
    return "Boss, clipboard me copy nahi ho paaya (pip install pyperclip)."


# ============================================================ stopwatch ===

_sw = {"start": None, "elapsed": 0.0}
_sw_lock = threading.Lock()


def _fmt_secs(s):
    s = int(s)
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    parts = []
    if h:
        parts.append(f"{h} ghante")
    if m:
        parts.append(f"{m} minute")
    parts.append(f"{sec} second")
    return " ".join(parts)


def stopwatch(args=None, clock=time.monotonic):
    """Args: {action: start|stop|status|reset}."""
    a = args if isinstance(args, dict) else {"action": str(args or "")}
    action = str(a.get("action") or "status").lower().strip()
    with _sw_lock:
        now = clock()
        running = _sw["start"] is not None
        total = _sw["elapsed"] + (now - _sw["start"] if running else 0)
        if action in ("start", "shuru", "chalu", "resume"):
            if running:
                return f"Stopwatch pehle se chal rahi hai: {_fmt_secs(total)}."
            _sw["start"] = now
            return "Stopwatch shuru." if total == 0 else f"Stopwatch phir se chalu ({_fmt_secs(total)} se)."
        if action in ("stop", "band", "ruko", "pause"):
            if not running:
                return "Stopwatch chal nahi rahi." if total == 0 else f"Stopwatch ruki hui hai: {_fmt_secs(total)}."
            _sw["elapsed"], _sw["start"] = total, None
            return f"Stopwatch roki: {_fmt_secs(total)}."
        if action in ("reset", "clear", "zero"):
            _sw["elapsed"], _sw["start"] = 0.0, None
            return "Stopwatch reset kar di."
        if not running and total == 0:
            return "Stopwatch chal nahi rahi. 'stopwatch start karo' bolo."
        return f"Stopwatch: {_fmt_secs(total)}" + ("" if running else " (ruki hui)") + "."


# ======================================================= network_status ===

def _online(timeout=2.0):
    for host in (("1.1.1.1", 53), ("8.8.8.8", 53)):
        t0 = time.monotonic()
        try:
            with socket.create_connection(host, timeout=timeout):
                return True, int((time.monotonic() - t0) * 1000)
        except OSError:
            continue
    return False, None


def _local_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("10.255.255.255", 1))      # no packet is sent for UDP connect
            return s.getsockname()[0]
        finally:
            s.close()
    except OSError:
        return None


def network_status(args=None, online=None):
    """Args: {what: 'status'|'ip'}."""
    a = args if isinstance(args, dict) else {}
    ok, ms = (online or _online)()
    parts = []
    if ok:
        speed = "tez" if ms < 80 else "theek" if ms < 250 else "slow"
        parts.append(f"Internet chal raha hai ({ms} ms, {speed}).")
    else:
        parts.append("Internet nahi chal raha Boss - WiFi/cable check karo.")
    if str(a.get("what", "")).lower() in ("ip", "all"):
        ip = _local_ip()
        if ip:
            parts.append(f"Local IP {ip} hai.")
        if ok:
            try:
                with urllib.request.urlopen("https://api.ipify.org", timeout=5) as r:
                    pub = r.read().decode().strip()
                if re.fullmatch(r"[0-9a-f.:]{3,45}", pub):
                    parts.append(f"Public IP {pub} hai.")
            except Exception:
                pass
    return " ".join(parts)


# ========================================================= window_action ==

_WINDOW_KEYS = {
    "show_desktop": (("win", "d"), "Desktop dikha diya."),
    "minimize_all": (("win", "d"), "Saari windows minimize kar di."),
    "minimize": (("win", "down"), "Window minimize kar di."),
    "maximize": (("win", "up"), "Window maximize kar di."),
    "snap_left": (("win", "left"), "Window left side kar di."),
    "snap_right": (("win", "right"), "Window right side kar di."),
    "switch": (("alt", "tab"), "Agli window pe switch kar diya."),
    "task_view": (("win", "tab"), "Task view khol diya."),
    "new_desktop": (("win", "ctrl", "d"), "Naya virtual desktop bana diya."),
    "next_desktop": (("win", "ctrl", "right"), "Agle desktop pe chala gaya."),
    "prev_desktop": (("win", "ctrl", "left"), "Pichle desktop pe aa gaya."),
    "emoji": (("win", "."), "Emoji panel khol diya."),
    "clipboard_history": (("win", "v"), "Clipboard history khol di."),
    "snip": (("win", "shift", "s"), "Snipping tool khol diya - area select karo."),
    "file_explorer": (("win", "e"), "File Explorer khol diya."),
}


def window_action(args, hotkey=None):
    """Args: {action: one of _WINDOW_KEYS}."""
    a = args if isinstance(args, dict) else {"action": str(args or "")}
    action = str(a.get("action") or "").lower().strip().replace(" ", "_").replace("-", "_")
    if action not in _WINDOW_KEYS:
        return "Boss, ye window action nahi pata. Jaise: show desktop, minimize, maximize, snap left."
    keys, msg = _WINDOW_KEYS[action]
    if hotkey is None:
        try:
            import pyautogui
            hotkey = pyautogui.hotkey
        except Exception:
            return "Boss, pyautogui nahi mila."
    try:
        hotkey(*keys)
    except Exception as e:
        return "Window action fail: " + str(e)[:60]
    return msg


# ============================================================ set_theme ===

_THEME_KEY = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"


def set_theme(args, reg=None):
    """Args: {mode: 'dark'|'light'}. Windows apps + system theme (current user)."""
    a = args if isinstance(args, dict) else {"mode": str(args or "")}
    mode = str(a.get("mode") or "").lower().strip()
    if mode in ("dark", "night", "kaala", "andhera"):
        light = 0
    elif mode in ("light", "day", "white", "safed", "ujala"):
        light = 1
    else:
        return "Boss, dark mode chahiye ya light mode?"
    if reg is None:
        if sys.platform != "win32":
            return "Boss, theme sirf Windows par badal sakta hoon."
        import winreg as reg
    try:
        with reg.OpenKey(reg.HKEY_CURRENT_USER, _THEME_KEY, 0, reg.KEY_SET_VALUE) as k:
            reg.SetValueEx(k, "AppsUseLightTheme", 0, reg.REG_DWORD, light)
            reg.SetValueEx(k, "SystemUsesLightTheme", 0, reg.REG_DWORD, light)
    except Exception as e:
        return "Theme nahi badla: " + str(e)[:60]
    return ("Dark" if light == 0 else "Light") + " mode on kar diya Boss."


# ======================================================= daily_briefing ===

def _greeting(hour):
    if 4 <= hour < 12:
        return "Good morning Boss!"
    if 12 <= hour < 17:
        return "Good afternoon Boss!"
    if 17 <= hour < 22:
        return "Good evening Boss!"
    return "Boss, kaafi raat ho gayi hai."


def _today_reminders(now):
    import reminders
    out = []
    with reminders._lock:
        items = [r for r in reminders._reminders if isinstance(r, dict) and not r.get("done")]
    for r in items:
        t = reminders._due_time(r)
        if t and t.date() == now.date() and t >= now:
            out.append((t, str(r.get("text", ""))))
    out.sort()
    return [f"{t.strftime('%I:%M %p')} {text}" for t, text in out[:5]]


def daily_briefing(args=None, parts=None):
    """Greeting, date, weather, today's reminders + calendar, lists, top news.
    Each part is optional: a failing part (no internet) is just skipped."""
    a = args if isinstance(args, dict) else {}
    now = datetime.datetime.now()
    city = str(a.get("city") or os.environ.get("NOVA_CITY") or "Jaipur")
    out = [_greeting(now.hour)]
    import skills
    out.append(skills.get_date({}))
    getters = parts or {}

    def part(name, fn):
        try:
            val = (getters.get(name) or fn)()
        except Exception:
            val = None
        if val:
            out.append(str(val).strip())

    def weather():
        import tools
        fn = tools.TOOLS.get("live_weather") or tools.TOOLS.get("get_weather")
        res = str(fn({"city": city}))
        return None if re.search(r"nahi|fail|error", res, re.I) else res

    def rem():
        items = _today_reminders(now)
        return ("Aaj ke reminders: " + "; ".join(items) + ".") if items else "Aaj koi reminder baaki nahi."

    def cal():
        import comms_agent
        res = str(comms_agent.calendar_list({"when": "today"}))
        return None if re.search(r"koi .*nahi|no event|fail", res, re.I) else res

    def lists_part():
        import lists
        res = lists.list_show({"list": "todo"})
        return None if "khali" in res else res

    def news():
        import tools
        res = str(tools.TOOLS["live_news"]({"topic": "top", "limit": 3}))
        return None if re.search(r"fail|error|nahi mil", res, re.I) else res[:500]

    def birthdays():
        import trackers
        return trackers.birthday_line(now.date()) or None

    part("weather", weather)
    part("birthdays", birthdays)
    part("reminders", rem)
    part("calendar", cal)
    part("todo", lists_part)
    if str(a.get("news", "yes")).lower() not in ("no", "false", "0"):
        part("news", news)
    return " ".join(out)


# ================================================== open_latest_download ==

_SAFE_OPEN_EXT = {
    ".pdf", ".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".txt", ".csv", ".md",
    ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".odt", ".mp3", ".wav", ".m4a",
    ".mp4", ".mkv", ".avi", ".mov", ".webm", ".zip", ".rar", ".7z", ".epub", ".srt",
}
_PARTIAL_EXT = {".crdownload", ".part", ".tmp", ".partial", ".download", ".opdownload"}


def latest_download(folder=None):
    folder = folder or os.path.join(os.path.expanduser("~"), "Downloads")
    best = None
    try:
        with os.scandir(folder) as it:
            for e in it:
                if not e.is_file(follow_symlinks=False):
                    continue
                ext = os.path.splitext(e.name)[1].lower()
                if ext in _PARTIAL_EXT or e.name.startswith((".", "~$")) or e.name.lower() == "desktop.ini":
                    continue
                mt = e.stat(follow_symlinks=False).st_mtime
                if best is None or mt > best[0]:
                    best = (mt, e.path)
    except OSError:
        return None
    return best[1] if best else None


def open_latest_download(args=None, opener=None, folder=None):
    """Opens the newest downloaded file. Programs/scripts are only shown
    (selected in Explorer), never run."""
    path = latest_download(folder)
    if not path:
        return "Downloads folder me koi file nahi mili."
    name = os.path.basename(path)
    ext = os.path.splitext(name)[1].lower()
    if opener is None:
        if sys.platform != "win32":
            return f"Latest download: {name}"

        def opener(p, select=False):
            if select:
                subprocess.Popen(["explorer", "/select,", p])
            else:
                os.startfile(p)
    try:
        if ext in _SAFE_OPEN_EXT:
            opener(path)
            return f"Latest download khol diya: {name}"
        opener(path, select=True)
        return f"Latest download '{name}' program/unknown file hai - safety ke liye sirf folder me dikha diya, chalaya nahi."
    except Exception as e:
        return "File nahi khuli: " + str(e)[:60]


# ================================================= sleep / recycle bin ===

def sleep_pc(args=None, runner=None):
    """Put the PC to sleep (policy asks once)."""
    if runner is None:
        if sys.platform != "win32":
            return "Boss, sleep sirf Windows par."
        runner = lambda: subprocess.Popen(["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"])
    try:
        runner()
    except Exception as e:
        return "Sleep fail: " + str(e)[:60]
    return "PC sleep me ja raha hai. Good night Boss!"


def empty_recycle_bin(args=None, shell=None):
    """Empty the Recycle Bin (policy asks once)."""
    if shell is None:
        if sys.platform != "win32":
            return "Boss, Recycle Bin sirf Windows par."
        import ctypes
        shell = ctypes.windll.shell32
    try:
        # SHERB_NOCONFIRMATION | SHERB_NOPROGRESSUI | SHERB_NOSOUND
        rc = shell.SHEmptyRecycleBinW(None, None, 0x1 | 0x2 | 0x4)
    except Exception as e:
        return "Recycle Bin khali nahi hua: " + str(e)[:60]
    if rc not in (0, -2147418113):       # S_OK, or E_UNEXPECTED when already empty
        return "Recycle Bin khali nahi hua (code " + str(rc) + ")."
    return "Recycle Bin khali kar diya Boss."


# ======================================================== read_clipboard ==

def _paste():
    try:
        import pyperclip
        return pyperclip.paste()
    except Exception:
        pass
    if sys.platform == "win32":
        try:
            out = subprocess.run(["powershell", "-NoProfile", "-Command", "Get-Clipboard -Raw"],
                                 capture_output=True, text=True, timeout=5,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            return out.stdout
        except Exception:
            return None
    return None


def read_clipboard(args=None, paste=None):
    """Read the copied text aloud (first 600 characters)."""
    text = (paste or _paste)()
    if text is None:
        return "Boss, clipboard padh nahi paaya (pip install pyperclip)."
    text = re.sub(r"\s+", " ", str(text)).strip()
    if not text:
        return "Clipboard khali hai."
    if len(text) > 600:
        return "Clipboard me likha hai: " + text[:600] + "... (aage aur bhi hai)"
    return "Clipboard me likha hai: " + text


# ========================================================== help_features ==

FEATURES_TEXT = (
    "Boss, main ye sab kar sakta hoon: "
    "apps aur websites kholna, YouTube pe gaana bajana, volume aur brightness set karna; "
    "reminders - ek baar, roz, har 2 ghante, har monday; timer, stopwatch aur alarm; "
    "calendar me events; shopping aur to-do list; "
    "hisaab, unit aur currency convert, duniya ke shehron ka time; "
    "EMI, GST, discount, bill baantna, FD aur SIP; din ginna aur umar; BMI; "
    "kharcha likhna aur report, paani aur exercise track karna, birthdays yaad rakhna; "
    "focus mode, eye care; joke, paheli, suvichar, fun fact, pahade; "
    "PC slow ho to wajah batana, temp files saaf karna, dheere ya tez bolna, female ya male awaaz; "
    "battery, internet, IP check; dark mode, desktop dikhana, window left-right; "
    "WhatsApp message aur call, email; news, mausam, live sawaal; "
    "good morning briefing; screenshot, clipboard padhna, password banana, sikka aur dice; "
    "aur aapki baatein yaad rakhna. Bas bolo!"
)


def help_features(args=None):
    return FEATURES_TEXT


EXTRA_TOOLS = {
    "world_time": world_time,
    "convert_currency": convert_currency,
    "coin_toss": coin_toss,
    "roll_dice": roll_dice,
    "random_number": random_number,
    "generate_password": generate_password,
    "stopwatch": stopwatch,
    "network_status": network_status,
    "window_action": window_action,
    "set_theme": set_theme,
    "daily_briefing": daily_briefing,
    "open_latest_download": open_latest_download,
    "sleep_pc": sleep_pc,
    "empty_recycle_bin": empty_recycle_bin,
    "read_clipboard": read_clipboard,
    "help_features": help_features,
}

EXTRA_SPECS = {
    "world_time": "Time in another city/country. Args: {city: str}.",
    "convert_currency": "Live currency conversion. Args: {amount: num, from: str, to: str} e.g. 100 USD to INR.",
    "coin_toss": "Toss a coin. Args: {}.",
    "roll_dice": "Roll dice. Args: {count: int, sides: int}.",
    "random_number": "Random number. Args: {min: int, max: int}.",
    "generate_password": "Strong password copied to clipboard. Args: {length: int}.",
    "stopwatch": "Stopwatch. Args: {action: 'start'|'stop'|'status'|'reset'}.",
    "network_status": "Is internet working / IP address. Args: {what: 'status'|'ip'}.",
    "window_action": "Windows shortcuts. Args: {action: 'show_desktop'|'minimize'|'maximize'|'snap_left'|'snap_right'|'switch'|'task_view'|'emoji'|'clipboard_history'|'snip'}.",
    "set_theme": "Windows dark/light mode. Args: {mode: 'dark'|'light'}.",
    "daily_briefing": "Morning briefing: date, weather, today's reminders/calendar, to-do, news. Args: {}. USE FOR 'good morning', 'aaj ka plan', 'briefing do'.",
    "open_latest_download": "Open the newest file in Downloads. Args: {}.",
    "sleep_pc": "Put PC to sleep. Args: {}. Requires confirmation.",
    "empty_recycle_bin": "Empty Recycle Bin. Args: {}. Requires confirmation.",
    "read_clipboard": "Read the copied (clipboard) text aloud. Args: {}.",
    "help_features": "List what NOVA can do. Args: {}. USE FOR 'tum kya kya kar sakte ho', 'help'.",
}
