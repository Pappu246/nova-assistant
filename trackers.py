"""Personal trackers: expenses, habits (paani, exercise ...) and birthdays.

"200 rupaye chai pe kharch kiye"   -> add_expense
"aaj ka kharcha", "is mahine ka kharcha" -> expense_report
"aakhri kharcha hatao"             -> undo_expense
"maine 2 glass paani piya"         -> log_habit
"aaj kitna paani piya"             -> habit_report
"roz 10 glass paani ka goal"       -> set_habit_goal
"Rahul ka birthday 5 march hai"    -> save_birthday
"aaj kiska birthday hai", "agle birthdays" -> list_birthdays

Everything lives in trackers.json next to NOVA (NOVA_TRACKERS_PATH overrides),
written atomically; a damaged file is moved aside, never overwritten silently.
"""
import datetime
import os
import re

from json_store import JsonStore
import life_skills

DB_PATH = os.environ.get("NOVA_TRACKERS_PATH") or os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "trackers.json")
MAX_EXPENSES = 5000
MAX_HABIT_LOGS = 5000


def _store():
    return JsonStore(DB_PATH, "trackers")


def _clean(data):
    out = {"expenses": [], "habits": {}, "goals": {}, "birthdays": {}}
    for e in data.get("expenses") or []:
        if isinstance(e, dict) and isinstance(e.get("amount"), (int, float)) and isinstance(e.get("ts"), str):
            out["expenses"].append(e)
    for k, v in (data.get("habits") or {}).items():
        if isinstance(k, str) and isinstance(v, list):
            out["habits"][k] = [x for x in v if isinstance(x, dict) and isinstance(x.get("ts"), str)]
    for k, v in (data.get("goals") or {}).items():
        if isinstance(k, str) and isinstance(v, (int, float)):
            out["goals"][k] = v
    for k, v in (data.get("birthdays") or {}).items():
        if isinstance(k, str) and isinstance(v, dict) and isinstance(v.get("month"), int) and isinstance(v.get("day"), int):
            out["birthdays"][k] = v
    return out


def _with_data(fn):
    """Run fn(data) under the lock; fn returns (reply, changed)."""
    st = _store()
    with st.lock:
        raw, ok = st.load()
        data = _clean(raw) if ok else _clean({})
        reply, changed = fn(data)
        if changed:
            if not st.save(data, load_ok=ok):
                reply += " (file save nahi hui)"
            elif not ok:
                reply += " (purani kharab file alag rakh di)"
        return reply


def _now():
    return datetime.datetime.now()


def _rs(x):
    return life_skills._money(x) + " rupaye"


# =============================================================== expenses ==

_CATEGORIES = [
    ("khana", r"chai|coffee|khana|khaana|lunch|dinner|nashta|breakfast|swiggy|zomato|pizza|burger|restaurant|hotel|food"
              r"|doodh|dudh|sabzi|sabji|fruit|phal|grocery|kirana|ration|snacks?|samosa|biscuit|aata|atta|chawal|dal|maggi|juice|mithai"),
    ("travel", r"petrol|diesel|cng|auto|cab|uber|ola|rapido|bus|train|metro|ticket|flight|fuel|taxi|toll|parking|rickshaw"),
    ("bills", r"bijli|electricity|light\s+bill|recharge|mobile|internet|wifi|broadband|rent|kiraya|kiraaya|gas|cylinder"
              r"|paani\s+bill|water\s+bill|emi|insurance|dth|bill|fees?|school"),
    ("shopping", r"kapde|kapda|clothes|shirt|jeans|shoes?|joote|amazon|flipkart|myntra|meesho|shopping|gift|phone|cover|charger"),
    ("health", r"dawai|dawa|medicine|tablet|doctor|hospital|gym|test|checkup|chashma|dentist"),
    ("masti", r"movie|film|netflix|prime|hotstar|game|party|outing|picnic|trip|ghumna"),
]


def guess_category(text):
    t = str(text or "").lower()
    for name, pattern in _CATEGORIES:
        if re.search(r"\b(?:" + pattern + r")\b", t):
            return name
    return "baaki"


_EXP_NOISE = re.compile(
    r"\b(?:maine|mene|humne|aaj|abhi|kal|ke|ka|ki|ko|pe|par|me|mein|liye|lie|rupaye|rupay|rupees?|rs|inr|kharch|kharcha"
    r"|kharche|kiye|kiya|kie|hue|hua|ho\s+gaye|diye|diya|lagaye|lagaya|spent|spend|on|for|paise|paisa|add|karo|kar\s+do|likho"
    r"|note|expense|bill|wala|wale|wali|ka\s+bill)\b")


def _item_from(text):
    t = re.sub(r"(?:₹|rs\.?)?\s*\d[\d,.]*\s*(?:k|hazaar|hazar|hajar|thousand|lakh|lac)?\b", " ", str(text or "").lower())
    t = _EXP_NOISE.sub(" ", t)
    t = re.sub(r"[^a-z0-9\u0900-\u097f ]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()[:40]


def add_expense(args, now=None):
    """Args: {amount, item?, category?} or {query: '200 rupaye chai pe kharch kiye'}."""
    a = args if isinstance(args, dict) else {"query": str(args or "")}
    q = str(a.get("query") or a.get("text") or "")
    amount = a.get("amount")
    try:
        amount = float(str(amount).replace(",", "")) if amount not in (None, "") else life_skills.parse_amount(q)
    except (TypeError, ValueError):
        amount = life_skills.parse_amount(str(amount))
    if not amount or amount <= 0:
        return "Kitne rupaye kharch hue? Jaise '200 rupaye chai pe kharch kiye'."
    if amount > 1e8:
        return "Boss, itna bada kharcha? Amount dobara bolo."
    item = str(a.get("item") or "").strip()[:40] or _item_from(q) or "kharcha"
    cat = str(a.get("category") or "").strip().lower() or guess_category(item + " " + q)
    now = now or _now()

    def fn(data):
        data["expenses"].append({"amount": round(amount, 2), "item": item, "cat": cat,
                                 "ts": now.isoformat(timespec="seconds")})
        data["expenses"] = data["expenses"][-MAX_EXPENSES:]
        today = sum(e["amount"] for e in data["expenses"] if e["ts"][:10] == now.date().isoformat())
        return ("Likh liya: %s - %s (%s). Aaj ka kul kharcha %s." % (_rs(amount), item, cat, _rs(today)), True)
    return _with_data(fn)


_PERIODS = {
    "today": "aaj", "yesterday": "kal", "week": "is hafte", "month": "is mahine",
    "last_month": "pichhle mahine", "year": "is saal", "all": "ab tak",
}


def _period_of(text):
    t = str(text or "").lower()
    if re.search(r"pichh?le\s+mahine|last\s+month|pichla\s+mahina", t):
        return "last_month"
    if re.search(r"\bkal\b|yesterday", t):
        return "yesterday"
    if re.search(r"hafte|hafta|week|7\s+din", t):
        return "week"
    if re.search(r"mahine|mahina|month", t):
        return "month"
    if re.search(r"\bsaal\b|year", t):
        return "year"
    if re.search(r"ab\s+tak|total|sab|all", t):
        return "all"
    return "today"


def _in_period(ts, period, now):
    try:
        d = datetime.date.fromisoformat(ts[:10])
    except ValueError:
        return False
    today = now.date()
    if period == "today":
        return d == today
    if period == "yesterday":
        return d == today - datetime.timedelta(days=1)
    if period == "week":
        return today - datetime.timedelta(days=6) <= d <= today
    if period == "month":
        return (d.year, d.month) == (today.year, today.month)
    if period == "last_month":
        first = today.replace(day=1)
        prev = first - datetime.timedelta(days=1)
        return (d.year, d.month) == (prev.year, prev.month)
    if period == "year":
        return d.year == today.year
    return True


def expense_report(args=None, now=None):
    """Args: {period: today|yesterday|week|month|last_month|year|all, category?}."""
    a = args if isinstance(args, dict) else {"query": str(args or "")}
    period = str(a.get("period") or "").lower().strip()
    if period not in _PERIODS:
        period = _period_of(period + " " + str(a.get("query") or ""))
    cat = str(a.get("category") or "").lower().strip()
    now = now or _now()

    def fn(data):
        rows = [e for e in data["expenses"] if _in_period(e["ts"], period, now)
                and (not cat or e.get("cat") == cat or cat in str(e.get("item", "")).lower())]
        label = _PERIODS[period]
        if not rows:
            return ("%s koi kharcha likha nahi hai." % label.capitalize(), False)
        total = sum(e["amount"] for e in rows)
        by = {}
        for e in rows:
            by[e.get("cat", "baaki")] = by.get(e.get("cat", "baaki"), 0) + e["amount"]
        top = sorted(by.items(), key=lambda x: -x[1])[:4]
        parts = ", ".join("%s %s" % (c, _rs(v)) for c, v in top)
        what = (" (%s)" % cat) if cat else ""
        msg = "%s ka kharcha%s: %s, %d entries. %s." % (label.capitalize(), what, _rs(total), len(rows), parts)
        if period in ("today", "yesterday") and len(rows) <= 5:
            msg += " Detail: " + "; ".join("%s %s" % (e.get("item", ""), _rs(e["amount"])) for e in rows) + "."
        return (msg, False)
    return _with_data(fn)


def undo_expense(args=None):
    """Removes the most recent expense entry."""
    def fn(data):
        if not data["expenses"]:
            return ("Koi kharcha likha hi nahi hai.", False)
        e = data["expenses"].pop()
        return ("Aakhri entry hata di: %s - %s." % (e.get("item", "kharcha"), _rs(e["amount"])), True)
    return _with_data(fn)


# ================================================================= habits ==

_HABITS = {
    "paani": r"paani|pani|water|glass",
    "exercise": r"exercise|workout|gym|kasrat|vyayam|push\s*ups?|running|daud",
    "walk": r"walk|walking|tehalna|tahalna|tehla|tahla|tehal|sair|morning\s+walk|evening\s+walk|steps",
    "yoga": r"yoga|yog|pranayam",
    "meditation": r"meditation|meditate|dhyan|dhyaan",
    "dawai": r"dawai|dawa|medicine|tablet|goli",
    "padhai": r"padhai|padhayi|study|studies|reading|kitab|book",
    "neend": r"neend|sleep|soya|soyi",
}
_UNITS = {"paani": "glass", "walk": "baar", "exercise": "baar", "yoga": "baar", "meditation": "baar",
          "dawai": "baar", "padhai": "baar", "neend": "ghante"}
DEFAULT_GOALS = {"paani": 8}


def habit_name(text):
    t = str(text or "").lower()
    for name, pattern in _HABITS.items():
        if re.search(r"\b(?:" + pattern + r")\b", t):
            return name
    t = re.sub(r"\b(?:maine|mene|aaj|kar|li|liya|ki|ka|ke|kiya|ho|gayi|gaya|gai|abhi|wala|wali)\b", " ", t)
    t = re.sub(r"[^a-z0-9\u0900-\u097f ]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()[:25]


def _streak(logs, today):
    days = {x["ts"][:10] for x in logs}
    d = today if today.isoformat() in days else today - datetime.timedelta(days=1)
    n = 0
    while d.isoformat() in days:
        n += 1
        d -= datetime.timedelta(days=1)
    return n


def _today_count(logs, today):
    return sum(float(x.get("n", 1)) for x in logs if x["ts"][:10] == today.isoformat())


def log_habit(args, now=None):
    """Args: {habit: 'paani', count: 2}."""
    a = args if isinstance(args, dict) else {"habit": str(args or "")}
    raw = str(a.get("habit") or a.get("query") or a.get("text") or "")
    name = habit_name(raw)
    if not name:
        return "Kya note karun? Jaise 'maine 2 glass paani piya' ya 'exercise ho gayi'."
    try:
        count = float(a.get("count") or 0)
    except (TypeError, ValueError):
        count = 0
    if not count:
        m = re.search(r"(\d+(?:\.\d+)?)", raw)
        count = float(m.group(1)) if m else 1
    if not 0 < count <= 50:
        return "Boss, itna? Ginti dobara bolo."
    now = now or _now()

    def fn(data):
        logs = data["habits"].setdefault(name, [])
        logs.append({"ts": now.isoformat(timespec="seconds"), "n": count})
        data["habits"][name] = logs[-MAX_HABIT_LOGS:]
        today = _today_count(logs, now.date())
        unit = _UNITS.get(name, "baar")
        goal = data["goals"].get(name, DEFAULT_GOALS.get(name))
        msg = "Note kar liya! Aaj %s %s %s." % (name, _num(today), unit)
        if goal:
            left = goal - today
            msg += (" Goal %s - %s aur." % (_num(goal), _num(left))) if left > 0 else " Aaj ka goal poora - shabaash Boss!"
        st = _streak(logs, now.date())
        if st >= 2 and name != "paani":
            msg += " Lagatar %d din se!" % st
        return (msg, True)
    return _with_data(fn)


def _num(x):
    return ("%.1f" % x).rstrip("0").rstrip(".")


def habit_report(args=None, now=None):
    """Args: {habit?}. No habit -> today's summary of everything."""
    a = args if isinstance(args, dict) else {"habit": str(args or "")}
    raw = str(a.get("habit") or a.get("query") or "")
    name = habit_name(raw) if raw.strip() else ""
    now = now or _now()
    today = now.date()

    def fn(data):
        if name:
            logs = data["habits"].get(name, [])
            unit = _UNITS.get(name, "baar")
            t = _today_count(logs, today)
            week = sum(float(x.get("n", 1)) for x in logs
                       if x["ts"][:10] >= (today - datetime.timedelta(days=6)).isoformat())
            goal = data["goals"].get(name, DEFAULT_GOALS.get(name))
            msg = "Aaj %s %s %s" % (name, _num(t), unit)
            if goal:
                msg += " (goal %s)" % _num(goal)
            msg += ", pichhle 7 din me %s." % _num(week)
            st = _streak(logs, today)
            if st >= 2:
                msg += " Lagatar %d din se chal raha hai!" % st
            return (msg, False)
        parts = []
        for h, logs in sorted(data["habits"].items()):
            t = _today_count(logs, today)
            if t:
                parts.append("%s %s %s" % (h, _num(t), _UNITS.get(h, "baar")))
        if not parts:
            return ("Aaj abhi tak kuch note nahi kiya. Bolo jaise 'maine paani piya'.", False)
        return ("Aaj: " + ", ".join(parts) + ".", False)
    return _with_data(fn)


def set_habit_goal(args):
    """Args: {habit, goal}: 'roz 10 glass paani ka goal'."""
    a = args if isinstance(args, dict) else {"habit": str(args or "")}
    raw = str(a.get("habit") or a.get("query") or "")
    name = habit_name(raw)
    goal = a.get("goal")
    try:
        goal = float(goal) if goal not in (None, "") else None
    except (TypeError, ValueError):
        goal = None
    if goal is None:
        m = re.search(r"(\d+(?:\.\d+)?)", raw)
        goal = float(m.group(1)) if m else None
    if not name or not goal or not 0 < goal <= 100:
        return "Goal kya rakhna hai? Jaise 'roz 10 glass paani ka goal'."

    def fn(data):
        data["goals"][name] = goal
        return ("Theek hai, roz %s %s %s ka goal set." % (_num(goal), _UNITS.get(name, "baar"), name), True)
    return _with_data(fn)


# ============================================================== birthdays ==

def _person(name):
    n = re.sub(r"\b(?:ka|ki|ke|mera|meri|mere|my|birthday|janamdin|janmdin|bday|b'day)\b", " ", str(name or "").lower())
    n = re.sub(r"[^a-z\u0900-\u097f ]+", " ", n)
    return re.sub(r"\s+", " ", n).strip()[:30]


def save_birthday(args, today=None):
    """Args: {name, date: '5 march' / '05/03/1995'}."""
    a = args if isinstance(args, dict) else {"query": str(args or "")}
    name = _person(a.get("name"))
    date_text = str(a.get("date") or a.get("query") or "")
    today = today or datetime.date.today()
    found = life_skills.find_dates(date_text, today)
    if not name:
        return "Kiska birthday? Jaise 'Rahul ka birthday 5 march hai'."
    if not found or found[0][4] == "aaj" and "aaj" not in date_text.lower():
        return "%s ka birthday kis date ko hai? Jaise '5 march'." % name.title()
    dt, (mo, d), has_year, _, _ = found[0]
    entry = {"month": mo, "day": d}
    if has_year and dt and dt.year < today.year:
        entry["year"] = dt.year

    def fn(data):
        data["birthdays"][name] = entry
        nxt = life_skills.next_occurrence(mo, d, today)
        left = (nxt - today).days if nxt else None
        when = "aaj hi hai!" if left == 0 else ("%d din baad hai." % left if left is not None else "")
        label = datetime.date(2024, mo, d).strftime("%d %B").lstrip("0")
        return ("Yaad rakh liya: %s ka birthday %s. Agla %s Us din yaad dila dunga." % (name.title(), label, when), True)
    return _with_data(fn)


def upcoming_birthdays(today=None, days=30):
    """[(days_left, name, age_or_None)] sorted, within `days`."""
    today = today or datetime.date.today()
    st = _store()
    with st.lock:
        raw, ok = st.load()
    data = _clean(raw) if ok else _clean({})
    out = []
    for name, b in data["birthdays"].items():
        nxt = life_skills.next_occurrence(b["month"], b["day"], today)
        if nxt is None:
            continue
        left = (nxt - today).days
        if left <= days:
            age = nxt.year - b["year"] if isinstance(b.get("year"), int) else None
            out.append((left, name, age))
    return sorted(out)


def birthday_line(today=None):
    """Briefing/startup sentence for today's (and tomorrow's) birthdays, or ''."""
    soon = upcoming_birthdays(today, days=1)
    parts = []
    for left, name, age in soon:
        if left == 0:
            parts.append("Aaj %s ka birthday hai%s - wish karna mat bhoolna!" % (
                name.title(), (" (%d saal)" % age) if age else ""))
        else:
            parts.append("Kal %s ka birthday hai." % name.title())
    return " ".join(parts)


def list_birthdays(args=None, today=None):
    """Args: {name?}. No name -> upcoming birthdays (next 60 days)."""
    a = args if isinstance(args, dict) else {"name": str(args or "")}
    name = _person(a.get("name") or "")
    today = today or datetime.date.today()
    if name and name not in ("aaj", "kiska", "agle", "sab", "sabhi", "upcoming"):
        def fn(data):
            b = data["birthdays"].get(name)
            if not b:
                close = [n for n in data["birthdays"] if name in n or n in name]
                if len(close) == 1:
                    b = data["birthdays"][close[0]]
                else:
                    return ("%s ka birthday mujhe nahi pata. Bolo '%s ka birthday 5 march hai'." % (
                        name.title(), name.title()), False)
            nxt = life_skills.next_occurrence(b["month"], b["day"], today)
            left = (nxt - today).days
            label = nxt.strftime("%d %B").lstrip("0")
            if left == 0:
                return ("%s ka birthday aaj hi hai!" % name.title(), False)
            return ("%s ka birthday %s ko hai - %d din baaki." % (name.title(), label, left), False)
        return _with_data(fn)
    soon = upcoming_birthdays(today, days=60)
    if not soon:
        return "Agle 2 mahine me koi birthday nahi (jo mujhe pata ho). Bolo 'Rahul ka birthday 5 march hai'."
    parts = []
    for left, n, age in soon[:6]:
        when = "aaj" if left == 0 else ("kal" if left == 1 else "%d din me" % left)
        parts.append("%s - %s" % (n.title(), when))
    return "Aane wale birthdays: " + "; ".join(parts) + "."


def forget_birthday(args):
    a = args if isinstance(args, dict) else {"name": str(args or "")}
    name = _person(a.get("name"))

    def fn(data):
        if name not in data["birthdays"]:
            return ("%s ka birthday list me nahi hai." % (name.title() or "Ye"), False)
        del data["birthdays"][name]
        return ("%s ka birthday hata diya." % name.title(), True)
    return _with_data(fn)


TRACKER_TOOLS = {
    "add_expense": add_expense,
    "expense_report": expense_report,
    "undo_expense": undo_expense,
    "log_habit": log_habit,
    "habit_report": habit_report,
    "set_habit_goal": set_habit_goal,
    "save_birthday": save_birthday,
    "list_birthdays": list_birthdays,
    "forget_birthday": forget_birthday,
}

TRACKER_SPECS = {
    "add_expense": "Note money spent. Args: {amount: number, item: str, category?: khana|travel|bills|shopping|health|masti}. "
                   "USE FOR '200 rupaye chai pe kharch kiye'.",
    "expense_report": "Spending summary. Args: {period: today|yesterday|week|month|last_month|year|all, category?}.",
    "undo_expense": "Remove the last expense entry. Args: {}.",
    "log_habit": "Log a habit done. Args: {habit: paani|exercise|walk|yoga|meditation|dawai|padhai|<name>, count?}. "
                 "USE FOR 'maine 2 glass paani piya', 'exercise ho gayi'.",
    "habit_report": "Habit progress / streak. Args: {habit?}. USE FOR 'aaj kitna paani piya'.",
    "set_habit_goal": "Daily goal for a habit. Args: {habit, goal: number}.",
    "save_birthday": "Remember someone's birthday. Args: {name, date: '5 march' or '5 march 1995'}.",
    "list_birthdays": "Upcoming birthdays, or one person's. Args: {name?}.",
    "forget_birthday": "Delete one saved birthday. Args: {name}.",
}
