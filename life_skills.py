"""Everyday calculators NOVA answers offline, in Hinglish.

date_calc    "15 august me kitne din baaki", "10 din baad kya date hogi",
             "1995 me paida hua to umar kitni", "26 january 2027 ko kaunsa din hai"
finance_calc "10 lakh ka loan 9% pe 5 saal emi", "1000 pe 18% gst",
             "2000 pe 30% discount", "1200 ka bill 4 logon me baanto",
             "1 lakh ki fd 7% pe 3 saal", "5000 mahina sip 12% 10 saal"
bmi          "mera weight 70 kg height 5 feet 8 inch, bmi batao"
focus_mode   "focus mode 25 minute" -> break reminder when it ends
"""
import datetime
import math
import re

# ================================================================ numbers ==

_SCALE = {
    "k": 1e3, "hazaar": 1e3, "hazar": 1e3, "hajar": 1e3, "thousand": 1e3,
    "lakh": 1e5, "lac": 1e5, "lakhs": 1e5, "lacs": 1e5, "laakh": 1e5,
    "crore": 1e7, "cr": 1e7, "karod": 1e7, "karor": 1e7, "crores": 1e7,
}
_AMOUNT_RE = re.compile(
    r"(?:₹|rs\.?\s*|inr\s*)?(\d+(?:,\d{2,3})*(?:\.\d+)?)\s*"
    r"(k|hazaar|hazar|hajar|thousand|lakhs?|lacs?|laakh|crores?|cr|karod|karor)?\b")
_PCT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:%|percent\b|pratishat\b|per\s*cent\b|taka\b|parsent\b)")
_TENURE_RE = re.compile(
    r"(\d+(?:\.\d+)?)\s*(saal|sal|years?|yrs?|varsh|mahine|mahina|months?|mahino|mahinon)\b")


def _money(x):
    """Indian grouping, whole rupees for big amounts: 120000.4 -> '1,20,000'."""
    try:
        import skills
        indian = skills._indian
    except Exception:
        def indian(n):
            return "{:,}".format(int(n))
    if abs(x) >= 100 or abs(x - round(x)) < 0.005:
        return indian(int(round(x)))
    return "%.2f" % x


def _num(x):
    return ("%.2f" % x).rstrip("0").rstrip(".")


def amounts(text):
    """All money-like numbers in text with Indian scales: '10 lakh' -> 1000000."""
    out = []
    for m in _AMOUNT_RE.finditer(text):
        val = float(m.group(1).replace(",", ""))
        scale = (m.group(2) or "").lower()
        out.append(val * _SCALE.get(scale, 1))
    return out


def parse_amount(text):
    vals = amounts(str(text or "").lower())
    return vals[0] if vals else None


def _strip(rx, text):
    return rx.sub(" ", text)


# ================================================================== dates ==

_MONTHS = {}
for _i, _names in enumerate([
        ("jan", "january", "janvari", "janwari", "january"),
        ("feb", "february", "farvari", "farwari", "febuary"),
        ("mar", "march", "maarch"),
        ("apr", "april", "aprail", "aprel"),
        ("may", "mai", "mayi"),
        ("jun", "june", "joon", "jún"),
        ("jul", "july", "julai", "jula"),
        ("aug", "august", "agast", "agasth"),
        ("sep", "sept", "september", "sitambar", "sitamber"),
        ("oct", "october", "aktubar", "aktoobar", "octobar"),
        ("nov", "november", "navambar", "navamber"),
        ("dec", "december", "disambar", "disamber", "dicember")], start=1):
    for _n in _names:
        _MONTHS[_n] = _i
_MON_ALT = "|".join(sorted(_MONTHS, key=len, reverse=True))

_NAMED_DAYS = [
    (r"new\s*year|naya\s+saal|nav\s*varsh", 1, 1, "New Year"),
    (r"republic\s+day|gantantra\s+diwas|26\s+jan", 1, 26, "Republic Day"),
    (r"valentine'?s?(?:\s+day)?", 2, 14, "Valentine's Day"),
    (r"women'?s\s+day|mahila\s+diwas", 3, 8, "Women's Day"),
    (r"yoga\s+day|yog\s+diwas", 6, 21, "Yoga Day"),
    (r"independence\s+day|swatantrata\s+diwas|azadi\s+(?:ka\s+)?din|azaadi\s+(?:ka\s+)?din", 8, 15, "Independence Day"),
    (r"teachers?'?\s+day|shikshak\s+diwas", 9, 5, "Teachers' Day"),
    (r"gandhi\s+jayanti", 10, 2, "Gandhi Jayanti"),
    (r"children'?s\s+day|bal\s+diwas", 11, 14, "Children's Day"),
    (r"christmas|xmas|krismas|bada\s+din", 12, 25, "Christmas"),
]
_VARIABLE_FESTIVALS = re.compile(
    r"\b(diwali|deepawali|dipawali|holi|eid|bakrid|raksha\s*bandhan|rakhi|dussehra|dashahra|dasehra"
    r"|navratri|karva\s*chauth|janmashtami|ganesh\s+chaturthi|chhath|ramzan|ramadan|lohri|pongal"
    r"|makar\s+sankranti|guru\s+purnima|mahashivratri|shivratri)\b")


def _year(y, today):
    y = int(y)
    if y < 100:
        y += 2000 if y <= (today.year % 100) + 10 else 1900
    return y


def _mkdate(y, m, d):
    try:
        return datetime.date(int(y), int(m), int(d))
    except (TypeError, ValueError):
        return None


def find_dates(text, today):
    """[(date_or_None_year, (month, day), has_year, start, label)] in order of appearance."""
    t = str(text or "").lower()
    found = []
    taken = []

    def add(m, y, mo, d, label=None):
        if any(s < m.end() and m.start() < e for s, e in taken):
            return
        if not (1 <= int(mo) <= 12 and 1 <= int(d) <= 31):
            return
        has_year = y is not None
        if has_year:
            dt = _mkdate(_year(y, today), mo, d)
            if dt is None:
                return
        else:
            if _mkdate(2024, mo, d) is None:          # 2024 is a leap year
                return
            dt = None
        taken.append((m.start(), m.end()))
        found.append((dt, (int(mo), int(d)), has_year, m.start(), label))

    for m in re.finditer(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b", t):
        add(m, m.group(1), m.group(2), m.group(3))
    for m in re.finditer(r"\b(\d{1,2})[/.-](\d{1,2})(?:[/.-](\d{2}|\d{4}))?\b", t):
        add(m, m.group(3), m.group(2), m.group(1))
    for m in re.finditer(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?(" + _MON_ALT + r")\b\.?(?:,?\s+(\d{4}))?", t):
        add(m, m.group(3), _MONTHS[m.group(2)], m.group(1))
    for m in re.finditer(r"\b(" + _MON_ALT + r")\s+(\d{1,2})(?:st|nd|rd|th)?\b(?:,?\s+(\d{4}))?", t):
        add(m, m.group(3), _MONTHS[m.group(1)], m.group(2))
    for pattern, mo, d, label in _NAMED_DAYS:
        for m in re.finditer(r"\b(?:" + pattern + r")\b(?:\s+(\d{4}))?", t):
            add(m, m.group(1), mo, d, label)
    for m in re.finditer(r"\b(aaj|today)\b", t):
        if not any(s < m.end() and m.start() < e for s, e in taken):
            taken.append((m.start(), m.end()))
            found.append((today, (today.month, today.day), True, m.start(), "aaj"))
    named = {(mo, d): label for _, mo, d, label in _NAMED_DAYS}
    found = [f if f[4] else f[:4] + (named.get(f[1]),) for f in found]
    found.sort(key=lambda x: x[3])
    return found


def next_occurrence(month, day, today):
    """This year's date if still ahead (today counts), else next year's.
    29 Feb -> the next leap year."""
    for y in range(today.year, today.year + 9):
        d = _mkdate(y, month, day)
        if d is not None and d >= today:
            return d
    return None


def _date_label(d):
    return "%d %s %d" % (d.day, d.strftime("%B"), d.year)


def _span_words(days):
    """473 -> 'lagbhag 1 saal 3 mahine'."""
    days = abs(days)
    if days < 45:
        return ""
    years, rem = divmod(days, 365)
    months = int(round(rem / 30.44))
    if months == 12:
        years, months = years + 1, 0
    parts = []
    if years:
        parts.append("%d saal" % years)
    if months:
        parts.append("%d mahine" % months)
    return " (lagbhag " + " ".join(parts) + ")" if parts else ""


def _add_months(d, n):
    m = d.month - 1 + n
    y = d.year + m // 12
    m = m % 12 + 1
    for day in (d.day, 30, 29, 28):
        out = _mkdate(y, m, day)
        if out:
            return out
    return d


def _age(born, today):
    years = today.year - born.year - ((today.month, today.day) < (born.month, born.day))
    last = _mkdate(born.year + years, born.month, born.day) or _mkdate(born.year + years, 3, 1)
    months = (today.year - last.year) * 12 + today.month - last.month - (today.day < last.day)
    return years, max(0, months)


_WEEKDAY_Q = re.compile(r"kaun\s*sa\s+din|konsa\s+din|kaunsa\s+din|kis\s+din|which\s+day|what\s+day|kya\s+din|\bvaar\b|\bvar\b")
_SINCE_Q = re.compile(r"\bse\b.*\b(hue|hui|ho\s+gaye|ho\s+gye|ho\s+gaya|beet|bite|guzar|passed|since)\b|\bsince\b|\bago\b")
_AGE_Q = re.compile(r"\b(umar|umr|umra|age|aayu|paida|janam|janm|born)\b|kitne\s+saal\s+(?:ka|ki|ke)\b")
_OFFSET_RE = re.compile(
    r"\b(\d{1,4})\s*(din|dino|dinon|days?|hafte|hafta|haftay|haftey|weeks?|mahine|mahina|mahino|months?|saal|sal|years?)"
    r"\s*(?:ke\s+)?(baad|bad|later|after|pehle|pahle|ago|before)\b")


def date_calc(args, today=None):
    """Args: {query: the whole question}."""
    a = args if isinstance(args, dict) else {"query": str(args or "")}
    q = str(a.get("query") or a.get("text") or a.get("date") or "").lower().strip()
    today = today or datetime.date.today()
    if not q:
        return "Boss, kaunsi date? Jaise '15 august me kitne din baaki hain'."
    dates = find_dates(q, today)

    fest = _VARIABLE_FESTIVALS.search(q)
    if fest and not dates:
        name = fest.group(1).title()
        return ("Boss, %s ki date har saal panchang ke hisaab se badalti hai. "
                "Calendar me date dekh ke bolo, jaise '8 november me kitne din' - main gin dunga." % name)

    m = _OFFSET_RE.search(q)
    if m:
        n, unit, direction = int(m.group(1)), m.group(2), m.group(3)
        sign = -1 if direction in ("pehle", "pahle", "ago", "before") else 1
        base = today
        if dates and dates[0][3] < m.start():
            d0 = dates[0]
            base = d0[0] if d0[2] else next_occurrence(*d0[1], today)
        try:
            if unit.startswith(("din", "day")):
                target = base + datetime.timedelta(days=sign * n)
            elif unit.startswith(("haft", "week")):
                target = base + datetime.timedelta(weeks=sign * n)
            elif unit.startswith(("mahin", "month")):
                target = _add_months(base, sign * n)
            else:
                target = _add_months(base, sign * 12 * n)
        except (OverflowError, ValueError):
            return "Boss, itni door ki date nahi gin sakta."
        verb = "thi" if target < today else ("hai" if target == today else "hogi")
        return "%s (%s) %s." % (_date_label(target), target.strftime("%A"), verb)

    if len(dates) >= 2:
        d1 = dates[0][0] or next_occurrence(*dates[0][1], today)
        d2 = dates[1][0] or (_mkdate(d1.year, *dates[1][1]) if d1 else None)
        if d1 and d2:
            if d2 < d1 and not dates[1][2]:
                d2 = _mkdate(d2.year + 1, d2.month, d2.day) or d2
            days = abs((d2 - d1).days)
            return "%s se %s tak %d din hain%s." % (_date_label(d1), _date_label(d2), days, _span_words(days))

    if _AGE_Q.search(q):
        born = None
        if dates and dates[0][2]:
            born = dates[0][0]
        else:
            ym = re.search(r"\b(19\d{2}|20\d{2})\b", q)
            if ym:
                y = int(ym.group(1))
                if dates:                                # day+month given, year separately
                    born = _mkdate(y, *dates[0][1])
                if born is None:
                    if y > today.year:
                        return "Boss, %d to abhi aaya hi nahi." % y
                    return "Agar %d me paida hue to umar lagbhag %d saal hai (birthday ke hisaab se %d ya %d)." % (
                        y, today.year - y, today.year - y - 1, today.year - y)
        if born:
            if born > today:
                return "Boss, ye date to future me hai."
            years, months = _age(born, today)
            nb = next_occurrence(born.month, born.day, today)
            left = (nb - today).days if nb else None
            extra = " Aaj birthday hai - happy birthday!" if left == 0 else (
                " Agla birthday %d din me." % left if left is not None else "")
            return "Umar %d saal %d mahine hai.%s" % (years, months, extra)

    if not dates:
        return ("Boss, date samajh nahi aayi. Aise bolo: '15 august me kitne din baaki', "
                "'10 din baad kya date hogi', '26 january 2027 ko kaunsa din hai'.")

    dt, (mo, d), has_year, _, label = dates[0]
    target = dt if has_year else next_occurrence(mo, d, today)
    if target is None:
        return "Boss, ye date samajh nahi aayi."
    name = (label + ", ") if label and label != "aaj" else ""

    if _WEEKDAY_Q.search(q):
        verb = "tha" if target < today else ("hai" if target == today else "hoga")
        return "%s%s ko %s %s." % (name, _date_label(target), target.strftime("%A"), verb)

    days = (target - today).days
    if days == 0:
        return "%s%s to aaj hi hai!" % (name, _date_label(target))
    if days < 0 or _SINCE_Q.search(q):
        if days > 0:
            return "Boss, %s to abhi aane wali hai - %d din baaki." % (_date_label(target), days)
        return "%s%s se %d din ho gaye%s." % (name, _date_label(target), -days, _span_words(days))
    return "%s%s (%s) me %d din baaki hain%s." % (
        name, _date_label(target), target.strftime("%A"), days, _span_words(days))


# ================================================================ finance ==

def _pct(q):
    m = _PCT_RE.search(q)
    return float(m.group(1)) if m else None


def _tenure_match(q):
    """The loan/investment period: '5 saal', '18 mahine'. '5000 mahina'
    (a monthly amount) is not a period."""
    for m in _TENURE_RE.finditer(q):
        n = float(m.group(1))
        months = n if m.group(2).startswith(("mah", "month")) else n * 12
        if 0 < months <= 600:
            return m, months
    return None, None


def _tenure_months(q):
    return _tenure_match(q)[1]


def _principal(q):
    m, _ = _tenure_match(q)
    rest = (q[:m.start()] + " " + q[m.end():]) if m else q
    rest = _strip(_PCT_RE, rest)
    vals = [v for v in amounts(rest) if v > 0]
    return max(vals) if vals else None


def _emi(q):
    p, r, n = _principal(q), _pct(q), _tenure_months(q)
    if not (p and r is not None and n):
        return "EMI ke liye teen cheezein bolo: loan amount, byaj (%) aur kitne saal. Jaise '10 lakh ka loan 9% pe 5 saal'."
    n = int(round(n))
    if n <= 0 or n > 600 or r > 60:
        return "Boss, ye loan details sahi nahi lag rahi."
    i = r / 1200.0
    emi = p / n if i == 0 else p * i * (1 + i) ** n / ((1 + i) ** n - 1)
    total = emi * n
    return ("%s rupaye ke loan pe %s%% byaj, %s: EMI %s rupaye mahina. Kul byaj %s rupaye, kul bharna %s rupaye." % (
        _money(p), _num(r), _months_label(n), _money(emi), _money(total - p), _money(total)))


def _months_label(n):
    if n % 12 == 0:
        return "%d saal" % (n // 12)
    return "%d mahine" % n


def _gst(q):
    rest = _strip(_PCT_RE, q)
    vals = amounts(rest)
    if not vals:
        return "Kitne amount pe GST? Jaise '1000 pe 18% GST'."
    amt, r = vals[0], _pct(q)
    r = 18.0 if r is None else r
    if re.search(r"includ|inclusive|\bsamet\b|\bshamil\b|ke\s+andar|\bwith\s+gst\b|\bgst\s+(?:ke\s+)?saath\b", q):
        base = amt / (1 + r / 100)
        return "%s rupaye me %s%% GST shamil hai: asli keemat %s, GST %s rupaye." % (
            _money(amt), _num(r), _money(base), _money(amt - base))
    tax = amt * r / 100
    return "%s rupaye pe %s%% GST = %s rupaye. Total %s rupaye (CGST %s + SGST %s)." % (
        _money(amt), _num(r), _money(tax), _money(amt + tax), _money(tax / 2), _money(tax / 2))


def _discount(q):
    rest = _strip(_PCT_RE, q)
    vals, r = amounts(rest), _pct(q)
    if not vals or r is None:
        return "Jaise bolo: '2000 pe 30% discount'."
    amt = vals[0]
    off = amt * r / 100
    return "%s rupaye pe %s%% discount: %s rupaye bachenge, dene honge %s rupaye." % (
        _money(amt), _num(r), _money(off), _money(amt - off))


_PEOPLE_RE = re.compile(r"(\d{1,3})\s*(?:log|logo|logon|logon|people|persons?|dost|doston|jan|jano|friends|members?|hisse|parts?)\b")


def _split(q):
    pm = _PEOPLE_RE.search(q)
    rest = _strip(_PCT_RE, _PEOPLE_RE.sub(" ", q))
    vals = amounts(rest)
    if not pm or not vals:
        return "Jaise bolo: '1200 ka bill 4 logon me baanto'."
    people = int(pm.group(1))
    if people < 1:
        return "Kitne log hain?"
    bill = vals[0]
    tip = _pct(q) if re.search(r"\btip\b", q) else None
    total = bill * (1 + (tip or 0) / 100)
    each = total / people
    tip_part = " (%s%% tip milake %s)" % (_num(tip), _money(total)) if tip else ""
    return "%s rupaye%s %d logon me: har ek ke %s rupaye." % (_money(bill), tip_part, people, _money(each))


def _tip(q):
    if _PEOPLE_RE.search(q):
        return _split(q)
    rest = _strip(_PCT_RE, q)
    vals = amounts(rest)
    if not vals:
        return "Kitne bill pe tip? Jaise '1500 pe 10% tip'."
    r = _pct(q)
    r = 10.0 if r is None else r
    tip = vals[0] * r / 100
    return "%s rupaye pe %s%% tip = %s rupaye, total %s." % (_money(vals[0]), _num(r), _money(tip), _money(vals[0] + tip))


def _fd(q):
    p, r, n = _principal(q), _pct(q), _tenure_months(q)
    if not (p and r is not None and n):
        return "FD ke liye amount, byaj (%) aur kitne saal bolo. Jaise '1 lakh ki FD 7% pe 3 saal'."
    years = n / 12.0
    if years > 50 or r > 50:
        return "Boss, ye details sahi nahi lag rahi."
    final = p * (1 + r / 400.0) ** (4 * years)                     # banks: quarterly
    return "%s rupaye ki FD %s%% pe %s: maturity pe lagbhag %s rupaye milenge (byaj %s). Quarterly compounding maan ke." % (
        _money(p), _num(r), _months_label(int(round(n))), _money(final), _money(final - p))


def _sip(q):
    p, r, n = _principal(q), _pct(q), _tenure_months(q)
    if not (p and r is not None and n):
        return "SIP ke liye mahine ki rakam, return (%) aur saal bolo. Jaise '5000 mahina SIP 12% 10 saal'."
    n = int(round(n))
    if n > 600 or r > 50:
        return "Boss, ye details sahi nahi lag rahi."
    i = r / 1200.0
    fv = p * n if i == 0 else p * (((1 + i) ** n - 1) / i) * (1 + i)
    invested = p * n
    return ("%s rupaye mahina SIP, %s%% saalana return, %s: lagbhag %s rupaye banenge. "
            "Lagaya %s, munafa %s. (Market return guaranteed nahi hota.)" % (
                _money(p), _num(r), _months_label(n), _money(fv), _money(invested), _money(fv - invested)))


def _simple_interest(q):
    p, r, n = _principal(q), _pct(q), _tenure_months(q)
    if not (p and r is not None and n):
        return "Simple interest ke liye amount, byaj (%) aur samay bolo."
    si = p * r * (n / 12.0) / 100
    return "%s rupaye pe %s%% saalana, %s: simple interest %s rupaye, total %s." % (
        _money(p), _num(r), _months_label(int(round(n))), _money(si), _money(p + si))


def _percent_of(q):
    vals = amounts(q)
    if len(vals) < 2 or vals[1] == 0 and vals[0] == 0:
        return None
    part, whole = vals[0], vals[1]
    if re.search(r"\bme\s+se\b|\bmein\s+se\b|\bout\s+of\b", q):
        whole, part = vals[0], vals[1]
    if whole == 0:
        return None
    return "%s, %s ka %s%% hai." % (_money(part), _money(whole), _num(part * 100 / whole))


def _change(q):
    vals = amounts(_strip(_PCT_RE, q))
    if len(vals) < 2 or vals[0] == 0:
        return None
    old, new = vals[0], vals[1]
    ch = (new - old) * 100 / old
    word = "badha" if ch > 0 else ("kam hua" if ch < 0 else "badla nahi")
    return "%s se %s: %s%% %s." % (_money(old), _money(new), _num(abs(ch)), word)


def finance_calc(args):
    """Args: {query}. EMI, GST, discount, tip, bill split, FD, SIP, simple interest, percent."""
    a = args if isinstance(args, dict) else {"query": str(args or "")}
    q = str(a.get("query") or a.get("text") or "").lower().strip()
    q = q.replace("₹", " rs ")
    if not q:
        return "Kya calculate karna hai? EMI, GST, discount, bill split, FD ya SIP."
    if re.search(r"\bemi\b|\bloan\b|\bkist\b|\bkisht\b|\bqist\b|\bkarz\b|\bkarza\b", q):
        return _emi(q)
    if re.search(r"\bsip\b|mutual\s+fund", q):
        return _sip(q)
    if re.search(r"simple\s+interest|saral\s+byaj|sadharan\s+byaj|\bsi\b", q):
        return _simple_interest(q)
    if re.search(r"\bfd\b|fixed\s+deposit|compound|chakravriddhi|chakravridhi|\brd\b", q):
        return _fd(q)
    if re.search(r"\bgst\b|\btax\b", q):
        return _gst(q)
    if re.search(r"discount|\boff\b|chhoot|chhut|\bchoot\b|\bsale\b", q):
        return _discount(q)
    if re.search(r"\btip\b", q):
        return _tip(q)
    if re.search(r"baant|bant|\bbaato\b|\bbato\b|split|divide|hissa|share", q):
        return _split(q)
    if re.search(r"badh|increase|ghat|kam\s+hu|decrease|\bchange\b|growth", q) and re.search(r"percent|%|pratishat", q):
        res = _change(q)
        if res:
            return res
    if re.search(r"kitne\s+percent|kitna\s+percent|what\s+percent|kitne\s+%|kitna\s+%|percentage", q):
        res = _percent_of(q)
        if res:
            return res
    return ("Boss, ye calculation samajh nahi aaya. Aise bolo: '10 lakh loan 9% 5 saal EMI', "
            "'1000 pe 18% GST', '2000 pe 30% discount', '1200 ka bill 4 logon me baanto'.")


# ==================================================================== bmi ==

def _parse_weight(q):
    m = re.search(r"(\d{2,3}(?:\.\d+)?)\s*(?:kg|kgs|kilo|kilogram|kilograms|kilogramme)\b", q)
    if m:
        return float(m.group(1))
    m = re.search(r"(?:weight|wajan|vajan|vazan|wazan)\s*(?:hai|is|=|:)?\s*(\d{2,3}(?:\.\d+)?)", q)
    return float(m.group(1)) if m else None


def _parse_height(q):
    """Height in metres."""
    m = re.search(r"(\d)\s*(?:feet|foot|ft|fit|fut|fuut|')\s*(?:(\d{1,2})\s*(?:inches|inch|in|\"|inchi)?)?", q)
    if m:
        inches = int(m.group(1)) * 12 + int(m.group(2) or 0)
        return inches * 0.0254
    m = re.search(r"(\d{2,3}(?:\.\d+)?)\s*(?:cm|cms|centimet(?:er|re)s?)\b", q)
    if m:
        return float(m.group(1)) / 100
    m = re.search(r"\b([12](?:\.\d{1,2})?)\s*(?:m|meter|metre|meters|metres)\b", q)
    if m:
        return float(m.group(1))
    return None


def bmi(args):
    """Args: {weight (kg), height ("5 feet 8 inch" / "172 cm")} or {query}."""
    a = args if isinstance(args, dict) else {"query": str(args or "")}
    q = " ".join(str(a.get(k) or "") for k in ("query", "text")).lower()
    w = a.get("weight")
    h = a.get("height")
    try:
        w = float(w) if w not in (None, "") else _parse_weight(q)
    except (TypeError, ValueError):
        w = _parse_weight(str(w).lower() + " kg")
    if isinstance(h, (int, float)):
        h = h / 100 if h > 3 else float(h)
    elif h:
        hs = str(h).lower()
        h = _parse_height(hs) or _parse_height(hs + " cm")
    else:
        h = _parse_height(q)
    if not w or not h:
        return "BMI ke liye weight aur height bolo, jaise 'weight 70 kg height 5 feet 8 inch'."
    if not (20 <= w <= 300 and 1.0 <= h <= 2.5):
        return "Boss, ye weight ya height sahi nahi lag rahi."
    val = w / (h * h)
    if not (10 <= val <= 80):
        return "Boss, ye weight ya height sahi nahi lag rahi - BMI %.1f ho hi nahi sakta. Dobara bolo." % val
    if val < 18.5:
        cat = "underweight (kam)"
    elif val < 25:
        cat = "normal"
    elif val < 30:
        cat = "overweight (thoda zyada)"
    else:
        cat = "obese (kaafi zyada)"
    lo, hi = 18.5 * h * h, 24.9 * h * h
    msg = "BMI %.1f hai - %s. Aapki height ke liye healthy weight lagbhag %d se %d kg hai." % (val, cat, lo, hi)
    if 23 <= val < 25:
        msg += " Bharatiya logon ke liye 23 se upar thoda dhyan rakhna accha hai."
    return msg


# ============================================================= focus_mode ==

FOCUS_LABEL = "Focus session khatam - ab 5 minute ka break lo"
_focus = {"end": None}


def focus_mode(args=None, add=None, delete=None, now=None):
    """Args: {action: start|stop|status, minutes: 25}."""
    a = args if isinstance(args, dict) else {"action": str(args or "")}
    action = str(a.get("action") or "start").lower().strip()
    now = now or datetime.datetime.now()
    if add is None or delete is None:
        import reminders
        add = add or reminders.add_reminder
        delete = delete or reminders.delete_reminder
    if action in ("stop", "band", "end", "cancel", "khatam"):
        if not _focus["end"]:
            return "Koi focus session chal nahi raha."
        _focus["end"] = None
        delete("Focus session khatam")
        return "Focus session band kar diya."
    if action in ("status", "kitna", "time"):
        end = _focus["end"]
        if not end or end <= now:
            _focus["end"] = None
            return "Koi focus session chal nahi raha."
        left = int(math.ceil((end - now).total_seconds() / 60))
        return "Focus session me %d minute baaki hain." % left
    try:
        minutes = int(float(a.get("minutes") or 25))
    except (TypeError, ValueError):
        minutes = 25
    if not 5 <= minutes <= 180:
        return "Focus session 5 se 180 minute ka ho sakta hai."
    if _focus["end"] and _focus["end"] > now:
        delete("Focus session khatam")
    reply = add(FOCUS_LABEL, "%d minute baad" % minutes)
    if not str(reply).startswith("Theek hai"):
        return str(reply)
    _focus["end"] = now + datetime.timedelta(minutes=minutes)
    return ("Focus mode shuru: %d minute tak sirf kaam! %s pe break ka bata dunga. "
            "Phone door rakho, all the best Boss." % (minutes, _focus["end"].strftime("%I:%M %p")))


LIFE_TOOLS = {
    "date_calc": date_calc,
    "finance_calc": finance_calc,
    "bmi": bmi,
    "focus_mode": focus_mode,
}

LIFE_SPECS = {
    "date_calc": "Days until/since a date, date after N days, weekday of a date, age. Args: {query: Boss's words}. "
                 "USE FOR '15 august me kitne din', '10 din baad kya date', '1995 me paida hua umar', 'christmas kab hai'.",
    "finance_calc": "EMI, GST, discount, tip, bill split, FD, SIP, simple interest, percent change. Args: {query}. "
                    "USE FOR '10 lakh loan 9% 5 saal emi', '1000 pe 18% gst', '1200 ka bill 4 log me baanto'.",
    "bmi": "Body mass index. Args: {weight: kg, height: '5 feet 8 inch' or cm}.",
    "focus_mode": "Pomodoro focus session with break reminder. Args: {action: start|stop|status, minutes: 25}.",
}
