"""NOVA offline skills - instant, exact, no LLM / internet needed.

calculate        "25 into 4", "2000 ka 15 percent", "144 ka square root"
convert_units    "5 km to mile", "100 fahrenheit ko celsius", "2 kilo kitne pound"
set_volume       "volume 40 percent kar do" (exact level)
system_info      battery / cpu / ram / disk / uptime
set_brightness   "brightness 70 karo", "brightness badhao"
get_date         "aaj kaunsa din hai", "25 dec me kitne din baaki"
set_timer        "5 minute ka timer" (uses the reminder watcher)
open_settings    "bluetooth settings kholo" (whitelisted ms-settings pages only)

Every tool takes one dict argument and returns a Hinglish string. Nothing
here deletes, sends or runs arbitrary commands.
"""
import ast
import datetime
import math
import operator
import os
import re
import subprocess
import sys

# ============================================================ calculate ===

_WORD_OPS = (
    # order matters: longer phrases first
    (r"\bdivided\s+by\b", " / "), (r"\bdivide\s+by\b", " / "),
    (r"\bmultiplied\s+by\b", " * "), (r"\bguna\s+karo\b", " * "),
    (r"\bka\s+bhag\b", " / "), (r"\bse\s+bhag\b", " / "),
    (r"\bto\s+the\s+power\s+(?:of\s+)?", " ** "), (r"\bki\s+power\b", " ** "),
    (r"\bpower\b", " ** "), (r"\braised\s+to\b", " ** "),
    (r"\bplus\b", " + "), (r"\bjama\b", " + "), (r"\bjodo\b", " + "), (r"\badd\b", " + "),
    (r"\bminus\b", " - "), (r"\bghata\b", " - "), (r"\bghatao\b", " - "),
    (r"\bsubtract\b", " - "), (r"\bless\b", " - "),
    (r"\binto\b", " * "), (r"\btimes\b", " * "), (r"\bguna\b", " * "),
    (r"\bmultiply\b", " * "), (r"\bx\b", " * "), (r"×", " * "),
    (r"\bdivide\b", " / "), (r"\bbhag\b", " / "), (r"\bby\b", " / "), (r"÷", " / "),
    (r"\bmod\b", " % "),
)
_FILLER = re.compile(
    r"\b(nova|boss|please|plz|zara|jara|batao|bata|bolo|do|karo|kar|calculate|calc|"
    r"what|is|whats|kya|kitna|kitne|kitni|hota|hote|hoti|hai|hain|equals|equal|to|"
    r"the|answer|jawab|result|hisab|hisaab|lagao|nikalo|value|of|ka|ki|ke|=)\b")

_BIN = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
        ast.Div: operator.truediv, ast.Mod: operator.mod, ast.Pow: operator.pow,
        ast.FloorDiv: operator.floordiv}
_UNARY = {ast.UAdd: operator.pos, ast.USub: operator.neg}
_FUNCS = {"sqrt": math.sqrt, "sin": lambda x: math.sin(math.radians(x)),
          "cos": lambda x: math.cos(math.radians(x)),
          "tan": lambda x: math.tan(math.radians(x)),
          "log": math.log10, "ln": math.log, "abs": abs, "round": round,
          "factorial": lambda x: math.factorial(int(x)) if x == int(x) and 0 <= x <= 170
          else (_ for _ in ()).throw(ValueError("factorial"))}
_CONSTS = {"pi": math.pi, "e": math.e}


def _safe_eval(node):
    if isinstance(node, ast.Expression):
        return _safe_eval(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) \
            and not isinstance(node.value, bool):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _BIN:
        left, right = _safe_eval(node.left), _safe_eval(node.right)
        if isinstance(node.op, ast.Pow) and (abs(right) > 1000 or abs(left) > 1e6):
            raise ValueError("too big")
        return _BIN[type(node.op)](left, right)
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY:
        return _UNARY[type(node.op)](_safe_eval(node.operand))
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) \
            and node.func.id in _FUNCS and len(node.args) == 1 and not node.keywords:
        return _FUNCS[node.func.id](_safe_eval(node.args[0]))
    if isinstance(node, ast.Name) and node.id in _CONSTS:
        return _CONSTS[node.id]
    raise ValueError("unsupported")


def _fmt_plain(x):
    return str(int(x)) if x == int(x) else repr(x)


def math_expression(text):
    """Hinglish maths sentence -> Python expression string, or None.

    Only returns an expression when the WHOLE sentence is maths (numbers,
    operators and filler words), so "2 tablet lena" or "5 baje" never match.
    """
    t = str(text or "").lower().strip()
    t = re.sub(r"(\d+)\s*!", r"\1 factorial", t)
    t = t.rstrip("?.!").strip()
    if not t or not re.search(r"\d", t):
        return None
    t = t.replace(",", "")
    for word, mult in (("crore|karod|karor", "10000000"), ("lakh|lac|lakhs|laakh", "100000"),
                       ("hazaar|hazar|hajar|thousand|k", "1000"), ("million", "1000000"),
                       ("billion|arab", "1000000000"), ("sau|hundred", "100")):
        t = re.sub(r"(\d+(?:\.\d+)?)\s*(?:%s)\b" % word,
                   lambda m, mult=mult: _fmt_plain(float(m.group(1)) * int(mult)), t)
    t = re.sub(r"(\d)\s*(?:%|percent|pratishat|pratishat)", r"\1 percent", t)
    # "15 percent of 2000", "2000 ka 15 percent"
    m = re.fullmatch(r"(?:.*?\b)?(\d+(?:\.\d+)?) percent (?:of|ka|ki|ke) (\d+(?:\.\d+)?)\b.*", t)
    if m and not re.search(r"\d", t[:m.start(1)]) and not re.search(r"\d", t[m.end(2):]):
        return "(%s/100)*%s" % (m.group(1), m.group(2))
    m = re.fullmatch(r"(?:.*?\b)?(\d+(?:\.\d+)?) (?:ka|ki|ke|of) (\d+(?:\.\d+)?) percent\b.*", t)
    if m and not re.search(r"\d", t[:m.start(1)]) and not re.search(r"\d", t[m.end(2):]):
        return "(%s/100)*%s" % (m.group(2), m.group(1))
    if "percent" in t:
        return None
    # "144 ka square root", "square root of 144", "5 ka square", "3 ka cube"
    t = re.sub(r"(\d+(?:\.\d+)?)\s+(?:ka|ki|of)?\s*(?:square\s+root|sqrt|varg\s*mool|vargmool)",
               r"sqrt(\1)", t)
    t = re.sub(r"(?:square\s+root|sqrt|varg\s*mool)\s+(?:of\s+)?(\d+(?:\.\d+)?)", r"sqrt(\1)", t)
    t = re.sub(r"(\d+(?:\.\d+)?)\s+(?:ka|ki|of)?\s*(?:square|varg)\b", r"(\1**2)", t)
    t = re.sub(r"(\d+(?:\.\d+)?)\s+(?:ka|ki|of)?\s*(?:cube|ghan)\b", r"(\1**3)", t)
    t = re.sub(r"(\d+(?:\.\d+)?)\s+(?:ka|ki|of)?\s*factorial\b", r"factorial(\1)", t)
    t = re.sub(r"\bfactorial\s+(?:of\s+)?(\d+)", r"factorial(\1)", t)
    # "5 aur 3 ka jod" / "5 aur 3 jodo" -> 5 + 3
    t = re.sub(r"(\d+(?:\.\d+)?) aur (\d+(?:\.\d+)?) (?:ka |ki |ko )?(?:jod|jodo|total|sum)\b",
               r"\1 + \2", t)
    for pat, rep in _WORD_OPS:
        t = re.sub(pat, rep, t)
    t = t.replace("^", "**")
    t = _FILLER.sub(" ", t)
    t = re.sub(r"\s+", " ", t).strip()
    if not t or not re.fullmatch(r"[0-9.+\-*/%() a-z]*", t):
        return None
    # Only known function/constant names may remain.
    for word in re.findall(r"[a-z]+", t):
        if word not in _FUNCS and word not in _CONSTS:
            return None
    if not re.search(r"[+\-*/%]|sqrt|factorial|sin|cos|tan|log|ln", t):
        return None                     # a lone number is not a calculation
    try:
        ast.parse(t, mode="eval")
    except SyntaxError:
        return None
    return t


def _indian(n):
    """1200000 -> '12,00,000' (Indian digit grouping)."""
    sign, s = ("-" if n < 0 else ""), str(abs(int(n)))
    if len(s) <= 3:
        return sign + s
    head, tail = s[:-3], s[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    return sign + ",".join(groups) + "," + tail


def _fmt_number(x):
    if isinstance(x, float):
        if math.isnan(x) or math.isinf(x):
            raise ValueError("not finite")
        if x == int(x) and abs(x) < 1e15:
            x = int(x)
        else:
            x = float("%.10g" % x)
    if isinstance(x, int):
        if abs(x) >= 10 ** 21:
            return "%.6g" % x
        return _indian(x)
    if abs(x) >= 1000:
        whole, frac = ("%.4f" % x).rstrip("0").rstrip(".").partition(".")[::2]
        return _indian(int(whole)) + ("." + frac if frac else "")
    return "%.10g" % x


def calculate(args):
    """Args: {expression: str}. Safe maths; never runs code."""
    a = args if isinstance(args, dict) else {"expression": str(args or "")}
    raw = str(a.get("expression") or a.get("query") or a.get("text") or "").strip()
    expr = math_expression(raw)
    if expr is None:
        # LLM may already pass clean Python maths: "(25*4)+3"
        cand = raw.replace("^", "**").replace("×", "*").replace("÷", "/").replace(",", "")
        if raw and re.fullmatch(r"[0-9.+\-*/%() a-z]*", cand.lower()):
            expr = cand.lower()
    if not expr:
        return "Boss, ye calculation samajh nahi aaya. Aise bolo: '25 into 4' ya '2000 ka 15 percent'."
    try:
        value = _safe_eval(ast.parse(expr, mode="eval"))
        return "Jawab hai " + _fmt_number(value) + "."
    except ZeroDivisionError:
        return "Boss, zero se bhag nahi ho sakta."
    except Exception:
        return "Boss, ye calculation nahi ho paaya."


# ======================================================== convert_units ===

# unit -> (dimension, factor to base unit)
_UNITS = {}


def _add(dim, factor, *names):
    for n in names:
        _UNITS[n] = (dim, factor)


_add("length", 0.001, "mm", "millimeter", "millimetre", "millimeters", "millimetres")
_add("length", 0.01, "cm", "centimeter", "centimetre", "centimeters", "centimetres")
_add("length", 1.0, "m", "meter", "metre", "meters", "metres", "mtr")
_add("length", 1000.0, "km", "kilometer", "kilometre", "kilometers", "kilometres", "kms")
_add("length", 0.0254, "inch", "inches")
_add("length", 0.3048, "ft", "foot", "feet", "fut")
_add("length", 0.9144, "yard", "yards", "yd")
_add("length", 1609.344, "mile", "miles", "mi")
_add("mass", 0.001, "mg", "milligram", "milligrams")
_add("mass", 1.0, "g", "gm", "gram", "grams", "gms")
_add("mass", 1000.0, "kg", "kilo", "kilos", "kilogram", "kilograms", "kgs")
_add("mass", 1e6, "tonne", "tonnes", "ton", "tons")
_add("mass", 100000.0, "quintal", "quintals", "kwintal")
_add("mass", 453.59237, "lb", "lbs", "pound", "pounds")
_add("mass", 28.349523125, "oz", "ounce", "ounces")
_add("volume", 0.001, "ml", "milliliter", "millilitre", "milliliters", "millilitres")
_add("volume", 1.0, "l", "liter", "litre", "liters", "litres", "ltr")
_add("volume", 3.785411784, "gallon", "gallons", "gal")
_add("time", 1.0, "s", "sec", "second", "seconds", "secs", "second")
_add("time", 60.0, "min", "minute", "minutes", "mins", "minat")
_add("time", 3600.0, "h", "hr", "hour", "hours", "hrs", "ghanta", "ghante")
_add("time", 86400.0, "day", "days", "din")
_add("time", 604800.0, "week", "weeks", "hafta", "hafte")
_add("time", 31536000.0, "year", "years", "saal", "varsh")
_add("data", 1.0, "byte", "bytes", "b")
_add("data", 1024.0, "kb", "kilobyte", "kilobytes")
_add("data", 1024.0 ** 2, "mb", "megabyte", "megabytes")
_add("data", 1024.0 ** 3, "gb", "gigabyte", "gigabytes")
_add("data", 1024.0 ** 4, "tb", "terabyte", "terabytes")
_add("speed", 1 / 3.6, "kmph", "km/h", "kmh", "kph")
_add("speed", 0.44704, "mph")
_add("speed", 1.0, "m/s", "mps")
_add("area", 1.0, "sqm", "sq m", "square meter", "square metre")
_add("area", 0.09290304, "sqft", "sq ft", "square feet", "square foot")
_add("area", 4046.8564224, "acre", "acres")
_add("area", 10000.0, "hectare", "hectares")
_TEMPS = {"c": "c", "celsius": "c", "centigrade": "c", "degree celsius": "c",
          "f": "f", "fahrenheit": "f", "farenheit": "f", "faranheit": "f",
          "k": "k", "kelvin": "k"}
_TEMP_NAMES = {"c": "°C", "f": "°F", "k": "K"}


def _unit_alt():
    names = sorted(set(_UNITS) | set(_TEMPS), key=len, reverse=True)
    return "|".join(re.escape(n) for n in names)


_UNIT_ALT = _unit_alt()
_CONVERT_RE = re.compile(
    r"^(?:.*?\b)?(-?\d+(?:\.\d+)?)\s*(?:degree\s+|degrees\s+|°\s*)?(%s)\s+"
    r"(?:to|in|into|ko|se|me|mein|=|kitne|kitna|kitni|barabar)\s+"
    r"(?:kitne\s+|kitna\s+|kitni\s+|degree\s+|°\s*)?(%s)(?:\s+.*)?$" % (_UNIT_ALT, _UNIT_ALT))


def parse_conversion(text):
    """'5 km to mile' -> (5.0, 'km', 'mile') or None."""
    t = re.sub(r"\s+", " ", str(text or "").lower().replace(",", "")).strip().rstrip("?.!")
    m = _CONVERT_RE.match(t)
    if not m:
        return None
    tail = t[m.end(3):]
    if re.search(r"\d", tail) or re.search(r"\d", t[:m.start(1)]):
        return None
    return float(m.group(1)), m.group(2), m.group(3)


def _convert(value, src, dst):
    src, dst = src.lower().strip(), dst.lower().strip()
    if src in _TEMPS or dst in _TEMPS:
        if src not in _TEMPS or dst not in _TEMPS:
            return None
        s, d = _TEMPS[src], _TEMPS[dst]
        c = value if s == "c" else (value - 32) * 5 / 9 if s == "f" else value - 273.15
        out = c if d == "c" else c * 9 / 5 + 32 if d == "f" else c + 273.15
        return out, _TEMP_NAMES[s], _TEMP_NAMES[d]
    if src not in _UNITS or dst not in _UNITS:
        return None
    (d1, f1), (d2, f2) = _UNITS[src], _UNITS[dst]
    if d1 != d2:
        return None
    return value * f1 / f2, src, dst


def convert_units(args):
    """Args: {value: number, from: str, to: str} or {query: '5 km to mile'}."""
    a = args if isinstance(args, dict) else {"query": str(args or "")}
    parsed = None
    if a.get("query") or a.get("text"):
        parsed = parse_conversion(a.get("query") or a.get("text"))
    if parsed is None and a.get("from") and a.get("to"):
        try:
            parsed = (float(a.get("value", 1)), str(a["from"]), str(a["to"]))
        except (TypeError, ValueError):
            parsed = None
    if parsed is None:
        return "Boss, conversion samajh nahi aaya. Aise bolo: '5 km to mile' ya '100 fahrenheit ko celsius'."
    value, src, dst = parsed
    res = _convert(value, src, dst)
    if res is None:
        return f"Boss, {src} ko {dst} me convert nahi kar sakta (alag tarah ki units hain)."
    out, s_name, d_name = res
    return f"{_fmt_number(value)} {s_name} = {_fmt_number(round(out, 4))} {d_name}"


# =========================================================== set_volume ===

def _clamp_level(raw):
    try:
        level = float(str(raw).strip().rstrip("%"))
    except (TypeError, ValueError):
        return None
    if math.isnan(level):
        return None
    return int(max(0, min(100, round(level))))


def set_volume(args):
    """Args: {level: 0-100}. Exact system volume via pycaw, key-press fallback."""
    a = args if isinstance(args, dict) else {"level": args}
    level = _clamp_level(a.get("level", a.get("percent", a.get("value"))))
    if level is None:
        return "Boss, volume kitna karna hai? 0 se 100 ke beech bolo."
    try:
        import app_control
        vol = app_control._get_endpoint_volume()
    except Exception:
        vol = None
    if vol is not None:
        try:
            vol.SetMasterVolumeLevelScalar(level / 100.0, None)
            if level > 0:
                try:
                    vol.SetMute(False, None)
                except Exception:
                    pass
            return f"Volume {level}% kar diya Boss."
        except Exception:
            pass
    try:
        import pyautogui
        pyautogui.press("volumedown", presses=50, interval=0.01)     # each press = 2%
        pyautogui.press("volumeup", presses=round(level / 2), interval=0.01)
        return f"Volume lagbhag {level}% kar diya Boss."
    except Exception:
        return "Boss, volume set nahi ho paaya (pycaw / pyautogui nahi mila)."


# ========================================================== system_info ===

def _fmt_duration(seconds):
    seconds = int(max(0, seconds))
    h, rem = divmod(seconds, 3600)
    m = rem // 60
    if h and m:
        return f"{h} ghante {m} minute"
    if h:
        return f"{h} ghante"
    return f"{m} minute"


def _battery_text(psutil):
    try:
        b = psutil.sensors_battery()
    except Exception:
        b = None
    if b is None:
        return "Battery nahi mili (desktop PC hai ya info available nahi)."
    pct = int(round(b.percent))
    if b.power_plugged:
        state = "charging chal rahi hai" if pct < 100 else "full hai, charger laga hai"
        return f"Battery {pct}% hai, {state}."
    left = ""
    secs = getattr(b, "secsleft", None)
    if isinstance(secs, (int, float)) and 0 < secs < 10 ** 6:
        left = f", lagbhag {_fmt_duration(secs)} chalegi"
    warn = " Charger laga lo Boss." if pct <= 20 else ""
    return f"Battery {pct}% hai{left}.{warn}"


def system_info(args=None):
    """Args: {what: battery|cpu|ram|disk|uptime|all}."""
    a = args if isinstance(args, dict) else {}
    what = str(a.get("what") or a.get("type") or "all").lower().strip()
    try:
        import psutil
    except Exception:
        return "Boss, system info ke liye psutil chahiye: pip install psutil"
    parts = []
    if what in ("battery", "charge", "charging", "all"):
        parts.append(_battery_text(psutil))
    if what in ("cpu", "processor", "all"):
        try:
            parts.append(f"CPU {psutil.cpu_percent(interval=0.5):.0f}% use ho raha hai.")
        except Exception:
            pass
    if what in ("ram", "memory", "all"):
        try:
            vm = psutil.virtual_memory()
            parts.append(f"RAM {vm.percent:.0f}% bhari hai "
                         f"({vm.available / 1024 ** 3:.1f} GB free).")
        except Exception:
            pass
    if what in ("disk", "storage", "space", "all"):
        try:
            root = os.environ.get("SystemDrive", "C:") + "\\" if sys.platform == "win32" else "/"
            du = psutil.disk_usage(root)
            parts.append(f"Disk me {du.free / 1024 ** 3:.0f} GB khali hai "
                         f"({du.percent:.0f}% bhara).")
        except Exception:
            pass
    if what in ("uptime", "all"):
        try:
            up = datetime.datetime.now().timestamp() - psutil.boot_time()
            parts.append(f"PC {_fmt_duration(up)} se chal raha hai.")
        except Exception:
            pass
    return " ".join(parts) if parts else "Boss, ye system info nahi mili."


# ======================================================= set_brightness ===

def _ps(cmd, timeout=8):
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", cmd],
                          capture_output=True, text=True, timeout=timeout,
                          creationflags=flags)


def _get_brightness():
    try:
        import screen_brightness_control as sbc
        vals = sbc.get_brightness()
        return int(vals[0] if isinstance(vals, list) else vals)
    except Exception:
        pass
    if sys.platform != "win32":
        return None
    try:
        out = _ps("(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightness"
                  " -ErrorAction Stop | Select-Object -First 1).CurrentBrightness")
        return int(out.stdout.strip()) if out.returncode == 0 and out.stdout.strip() else None
    except Exception:
        return None


def _apply_brightness(level):
    try:
        import screen_brightness_control as sbc
        sbc.set_brightness(level)
        return True
    except Exception:
        pass
    if sys.platform != "win32":
        return False
    try:
        out = _ps("(Get-WmiObject -Namespace root/WMI -Class WmiMonitorBrightnessMethods"
                  " -ErrorAction Stop).WmiSetBrightness(1,%d)" % int(level))
        return out.returncode == 0
    except Exception:
        return False


def set_brightness(args):
    """Args: {level: 0-100} or {change: 'up'|'down', step: int}."""
    a = args if isinstance(args, dict) else {"level": args}
    level = None
    if a.get("level") is not None:
        level = _clamp_level(a.get("level"))
    else:
        change = str(a.get("change") or a.get("direction") or "").lower()
        step = _clamp_level(a.get("step", 20)) or 20
        if change in ("up", "increase", "badhao", "+", "more", "zyada"):
            sign = 1
        elif change in ("down", "decrease", "kam", "-", "less", "ghatao"):
            sign = -1
        else:
            return "Boss, brightness kitni karni hai? Jaise 'brightness 70 karo'."
        cur = _get_brightness()
        if cur is None:
            return "Boss, is screen ki brightness control nahi ho sakti (external monitor?)."
        level = max(0, min(100, cur + sign * step))
    if level is None:
        return "Boss, brightness 0 se 100 ke beech bolo."
    if _apply_brightness(level):
        return f"Brightness {level}% kar di Boss."
    return "Boss, is screen ki brightness control nahi ho sakti (external monitor ya driver support nahi)."


# ============================================================= get_date ===

_HINDI_DAYS = ("Somvar", "Mangalvar", "Budhvar", "Guruvar", "Shukravar", "Shanivar", "Ravivar")
_MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August",
           "September", "October", "November", "December")
_FESTIVALS = {
    # fixed-date days Boss may ask about ("new year me kitne din")
    "new year": (1, 1), "naya saal": (1, 1), "republic day": (1, 26),
    "gantantra diwas": (1, 26), "valentine": (2, 14), "independence day": (8, 15),
    "swatantrata diwas": (8, 15), "15 august": (8, 15), "gandhi jayanti": (10, 2),
    "christmas": (12, 25), "xmas": (12, 25), "children's day": (11, 14),
    "bal diwas": (11, 14),
}


def _day_text(d):
    return f"{d.day:02d} {_MONTHS[d.month - 1]} {d.year}, {d.strftime('%A')} ({_HINDI_DAYS[d.weekday()]})"


def get_date(args=None):
    """Args: {target: str (optional, e.g. '25 dec', 'christmas', 'kal')}."""
    a = args if isinstance(args, dict) else {}
    today = datetime.datetime.now().date()
    target = str(a.get("target") or a.get("date") or a.get("when") or "").strip().lower()
    if not target or target in ("aaj", "today", "aj"):
        return "Aaj " + _day_text(today) + " hai."
    if target in ("kal", "tomorrow"):
        return "Kal " + _day_text(today + datetime.timedelta(days=1)) + " hai."
    if target in ("parso", "parson", "day after tomorrow"):
        return "Parso " + _day_text(today + datetime.timedelta(days=2)) + " hai."
    day = None
    for name, (mo, dd) in _FESTIVALS.items():
        if name in target:
            day = datetime.date(today.year, mo, dd)
            if day < today:
                day = datetime.date(today.year + 1, mo, dd)
            break
    if day is None:
        try:
            import comms_agent
            dt = comms_agent._parse_when(target)
            day = dt.date() if dt else None
        except Exception:
            day = None
    if day is None:
        return "Boss, wo date samajh nahi aayi. Aise bolo: '25 dec' ya 'christmas'."
    diff = (day - today).days
    if diff == 0:
        return _day_text(day) + " - wo aaj hi hai!"
    if diff > 0:
        return f"{_day_text(day)} me {diff} din baaki hain."
    return f"{_day_text(day)} ko {-diff} din ho gaye."


# ============================================================ set_timer ===

def set_timer(args):
    """Args: {minutes: num, seconds: num, hours: num, label: str}."""
    a = args if isinstance(args, dict) else {"minutes": args}
    total = 0.0
    try:
        total += float(a.get("hours") or 0) * 3600
        total += float(a.get("minutes") or 0) * 60
        total += float(a.get("seconds") or 0)
    except (TypeError, ValueError):
        total = 0
    if not total and a.get("duration"):
        try:
            import reminders
            now = datetime.datetime.now()
            when = reminders._parse_time(str(a["duration"]) + " baad", now)
            total = (when - now).total_seconds() if when else 0
        except Exception:
            total = 0
    if total <= 0 or total > 24 * 3600:
        return "Boss, timer kitni der ka? Jaise '5 minute ka timer lagao'."
    secs = int(round(total))
    label = str(a.get("label") or a.get("text") or "").strip() or "Timer khatam"
    try:
        import reminders
    except Exception as e:
        return "Timer fail: " + str(e)[:60]
    parts = []
    h, rem = divmod(secs, 3600)
    m, s = divmod(rem, 60)
    if h:
        parts.append(f"{h} ghante")
    if m:
        parts.append(f"{m} minute")
    if s:
        parts.append(f"{s} second")
    reply = reminders.add_reminder(label, " ".join(parts) + " baad")
    if reply.startswith("Theek hai"):
        ring = (datetime.datetime.now() + datetime.timedelta(seconds=secs)).strftime("%I:%M %p")
        msg = f"Timer laga diya Boss: {' '.join(parts)} ({ring} pe yaad dilaunga)."
        if "save nahi" in reply:
            msg += " (file save nahi hui)"
        return msg
    return reply


# ======================================================== open_settings ===

SETTINGS_PAGES = {
    "wifi": "network-wifi", "wi-fi": "network-wifi", "internet": "network-status",
    "network": "network-status", "bluetooth": "bluetooth", "display": "display",
    "screen": "display", "brightness": "display", "sound": "sound", "audio": "sound",
    "awaaz": "sound", "battery": "batterysaver", "power": "powersleep",
    "update": "windowsupdate", "windows update": "windowsupdate",
    "apps": "appsfeatures", "uninstall": "appsfeatures", "default apps": "defaultapps",
    "notifications": "notifications", "notification": "notifications",
    "privacy": "privacy", "wallpaper": "personalization-background",
    "background": "personalization-background", "theme": "themes",
    "dark mode": "colors", "colors": "colors", "personalization": "personalization",
    "storage": "storagesense", "mouse": "mousetouchpad", "touchpad": "devices-touchpad",
    "keyboard": "keyboard", "language": "regionlanguage", "time": "dateandtime",
    "date": "dateandtime", "night light": "nightlight", "hotspot": "network-mobilehotspot",
    "vpn": "network-vpn", "printer": "printers", "camera": "privacy-webcam",
    "microphone": "privacy-microphone", "mic": "privacy-microphone",
    "accounts": "yourinfo", "about": "about", "system": "about", "focus": "quiethours",
}


def open_settings(args):
    """Args: {page: str}. Opens a whitelisted Windows Settings page."""
    a = args if isinstance(args, dict) else {"page": args}
    page = str(a.get("page") or a.get("name") or "").lower().strip()
    page = re.sub(r"\b(settings?|setting|ki|ka|ke|kholo|open)\b", " ", page)
    page = re.sub(r"\s+", " ", page).strip()
    target = SETTINGS_PAGES.get(page)
    if target is None:
        for name in sorted(SETTINGS_PAGES, key=len, reverse=True):
            if re.search(r"(?<![a-z])" + re.escape(name) + r"(?![a-z])", page):
                target = SETTINGS_PAGES[name]
                break
    uri = "ms-settings:" + (target or "")
    if sys.platform != "win32":
        return "Boss, Settings sirf Windows par khulti hai."
    try:
        os.startfile(uri)
    except Exception as e:
        return "Settings nahi khuli: " + str(e)[:60]
    return f"{page.title() or 'Windows'} settings khol di Boss." if target else "Windows Settings khol di Boss."


SKILL_TOOLS = {
    "calculate": calculate,
    "convert_units": convert_units,
    "set_volume": set_volume,
    "system_info": system_info,
    "set_brightness": set_brightness,
    "get_date": get_date,
    "set_timer": set_timer,
    "open_settings": open_settings,
}

SKILL_SPECS = {
    "calculate": "EXACT maths, never compute yourself. Args: {expression: str} e.g. '2000 ka 15 percent'.",
    "convert_units": "Unit conversion. Args: {value: num, from: str, to: str}.",
    "set_volume": "Volume to exact level. Args: {level: 0-100}.",
    "system_info": "PC battery/cpu/ram/disk/uptime. Args: {what: str}.",
    "set_brightness": "Screen brightness. Args: {level: 0-100} or {change: 'up'|'down'}.",
    "get_date": "Today's date/day, or days left till a date. Args: {target: str optional}.",
    "set_timer": "Countdown timer. Args: {minutes, seconds, hours: num, label: str}.",
    "open_settings": "Open Windows Settings page. Args: {page: 'wifi'|'bluetooth'|'display'|'sound'|'update'|...}.",
}
