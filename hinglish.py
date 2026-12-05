"""Make Boss's spoken Hinglish easy for NOVA to understand.

Whisper writes the same words many ways. Seen on Boss's PC:
  "agle monday 5 bhaje"          -> "agle monday 5 baje"
  "har paanch minute"            -> "har 5 minute"
  "रोज सुबा आट baje दवाई"          -> "roz subah 8 baje dawai"
  "मैंने दो गलास पानी पिया"         -> "maine 2 glass paani piya"
  "focus mode bandh karo"        -> "focus mode band karo"
  "stop watch start karo"        -> "stopwatch start karo"

normalize() is applied to every command before routing and before the LLM.
Number words become digits ONLY right before a unit ("do glass", "paanch
minute", "aath baje"), so "laga do" or "bata do" are never touched.
"""
import re

try:
    import stt_utils as _stt
except Exception:                      # pragma: no cover
    _stt = None

# Devanagari words Whisper writes for Hinglish speech (whole words only).
# stt_utils.DEVANAGARI_MAP already covers time/yes-no/app words.
EXTRA_DEVANAGARI = {
    "रोज": "roz", "रोज़": "roz", "सुबा": "subah", "सुभा": "subah", "शाम": "shaam",
    "दवाई": "dawai", "दवा": "dawa", "पानी": "paani", "पिया": "piya", "पी": "pi",
    "लिया": "liya", "ली": "li", "गिलास": "glass", "गलास": "glass", "ग्लास": "glass", "ग्लाज": "glass",
    "मैंने": "maine", "मैने": "maine", "मेने": "maine", "हमने": "humne",
    "कितना": "kitna", "किटना": "kitna", "कितने": "kitne", "कितनी": "kitni", "किटनी": "kitni",
    "दिन": "din", "बाकी": "baaki", "बाक़ी": "baaki", "बचे": "bache", "साल": "saal",
    "महीने": "mahine", "महीना": "mahina", "हफ्ते": "hafte", "हफ़्ते": "hafte",
    "पैदा": "paida", "पाइदा": "paida", "हुआ": "hua", "हुई": "hui", "उम्र": "umar", "उमर": "umar",
    "तो": "to", "में": "me", "मे": "me", "पे": "pe", "पर": "par", "का": "ka", "की": "ki",
    "के": "ke", "को": "ko", "से": "se", "हर": "har", "और": "aur", "फिर": "phir",
    "लगाओ": "lagao", "लगा": "laga", "लगादो": "laga do", "दो": "do", "दे": "de",
    "एक": "ek", "तीन": "teen", "चार": "char", "पांच": "paanch", "पाँच": "paanch",
    "छह": "chhah", "छः": "chhah", "सात": "saat", "आठ": "aath", "आट": "aath", "नौ": "nau",
    "दस": "das", "बीस": "bees", "तीस": "tees", "पचास": "pachaas", "सौ": "sau",
    "हज़ार": "hazaar", "हजार": "hazaar", "लाख": "lakh", "करोड़": "crore", "करोड": "crore",
    "रुपये": "rupaye", "रुपए": "rupaye", "रूपये": "rupaye", "रुपया": "rupaya",
    "खर्च": "kharch", "खर्चा": "kharcha", "किए": "kiye", "किये": "kiye", "किया": "kiya",
    "लिस्ट": "list", "शॉपिंग": "shopping", "डालो": "daalo", "हटाओ": "hatao", "हटा": "hata",
    "देट": "date", "डेट": "date", "तारीख": "tarikh", "कौन": "kaun", "कोन": "kaun",
    "सी": "si", "सा": "sa", "होगी": "hogi", "होगा": "hoga", "होता": "hota", "हैं": "hain",
    "पहाड़ा": "pahada", "पहाडा": "pahada", "जोक": "joke", "सुनाओ": "sunao",
    "पहेली": "paheli", "पूछो": "pucho", "पुछो": "pucho", "जवाब": "jawab",
    "धीरे": "dheere", "तेज़": "tez", "तेज": "tez", "बोलो": "bolo", "अलार्म": "alarm",
    "रिमाइंडर": "reminder", "टाइमर": "timer", "लोन": "loan", "ईएमआई": "emi", "जीएसटी": "gst",
    "पताओ": "batao", "ब्लूटूथ": "bluetooth", "वाईफाई": "wifi", "वाई-फाई": "wifi",
    "ऑन": "on", "ओन": "on", "ऑफ": "off", "ओफ": "off", "करो": "karo", "मोड": "mode",
    "फोकस": "focus", "आंखों": "aankhon", "आँखों": "aankhon", "बर्थडे": "birthday",
    "जन्मदिन": "janamdin", "वजन": "wajan", "वज़न": "wajan", "हाइट": "height", "किलो": "kilo",
    "फीट": "feet", "इंच": "inch", "चाय": "chai", "पेट्रोल": "petrol", "आज": "aaj",
    "अभी": "abhi", "बजा": "bajao", "बज": "baj",
}

_WORD_CHAR = r"[\u0900-\u097F\w]"
_EXTRA_RE = re.compile(
    r"(?<!" + _WORD_CHAR + r")("
    + "|".join(re.escape(k) for k in sorted(EXTRA_DEVANAGARI, key=len, reverse=True))
    + r")(?!" + _WORD_CHAR + r")")

# Latin spelling variants -> the one NOVA's parsers know.
_VARIANTS = [
    (r"\b(?:bhaje|bhje|bje|baaje|bajhe|bajey)\b", "baje"),
    (r"\b(?:bandh|bundh|bandd)\b", "band"),
    (r"\b(?:aavaj|aavaaj|awaj|aawaj|avaaz|aavaz|aawaz)\b", "awaaz"),
    (r"\b(?:hajaar|hajar|hazar|hajaar)\b", "hazaar"),
    (r"\b(?:subha|suba|subeh)\b", "subah"),
    (r"\bstop\s+watch\b", "stopwatch"),
    (r"\beye\s*care\b", "eye care"),
    (r"\bclip\s*(?:board|bord|bod|bard|pad|paad)\b", "clipboard"),
    (r"\bnote\s+pad\b", "notepad"),
    (r"\b(?:minat|minit|mint)\b", "minute"),
    (r"\b(?:roj)\b", "roz"),
]

# Number words -> digits, only right before a unit.
_NUMBERS = {
    "ek": 1, "one": 1, "do": 2, "two": 2, "teen": 3, "three": 3, "char": 4, "chaar": 4, "four": 4,
    "paanch": 5, "panch": 5, "paach": 5, "pach": 5, "five": 5, "chhe": 6, "chhah": 6, "chah": 6,
    "che": 6, "six": 6, "saat": 7, "seven": 7, "aath": 8, "aat": 8, "aanth": 8, "eight": 8,
    "nau": 9, "nine": 9, "das": 10, "dus": 10, "ten": 10, "gyarah": 11, "gyaarah": 11, "eleven": 11,
    "barah": 12, "baarah": 12, "baara": 12, "twelve": 12, "terah": 13, "chaudah": 14, "pandrah": 15,
    "pandhrah": 15, "fifteen": 15, "solah": 16, "satrah": 17, "atharah": 18, "unnis": 19,
    "bees": 20, "twenty": 20, "pachchis": 25, "pachis": 25, "tees": 30, "thirty": 30,
    "chalis": 40, "chaalis": 40, "forty": 40, "pachaas": 50, "pachas": 50, "fifty": 50,
}
_UNITS = (r"baje|minute|minutes|min|mins|ghante|ghanta|ghanton|second|seconds|din|dino|dinon|hafte|hafta"
          r"|mahine|mahina|saal|sal|glass|gilas|rupaye|rupay|rupees|rs|log|logon|logo|km|kg|kilo|litre|liter"
          r"|percent|pratishat|hazaar|lakh|crore|sau|bajkar|baj")
_NUM_ALT = "|".join(sorted(_NUMBERS, key=len, reverse=True))
_NUM_RE = re.compile(r"\b(" + _NUM_ALT + r")\s+(?=(?:" + _UNITS + r")\b)", re.I)
_SAU_RE = re.compile(r"\b(\d{1,2})\s+sau\b", re.I)


def _numbers(text):
    t = _NUM_RE.sub(lambda m: str(_NUMBERS[m.group(1).lower()]) + " ", text)
    # "2 sau" -> "200", "5 sau rupaye" -> "500 rupaye"
    t = _SAU_RE.sub(lambda m: str(int(m.group(1)) * 100), t)
    t = re.sub(r"\b(?<![\d.])sau\s+(rupaye|rupay|rs)\b", r"100 \1", t, flags=re.I)
    return t


def normalize(text):
    """Hinglish command text in the form NOVA's parsers understand."""
    if not text:
        return text
    t = str(text)
    if _stt is not None:
        try:
            t = _stt.fix_transcription(t)
        except Exception:
            pass
    t = _EXTRA_RE.sub(lambda m: EXTRA_DEVANAGARI[m.group(1)], t)
    for pattern, repl in _VARIANTS:
        t = re.sub(pattern, repl, t, flags=re.I)
    t = _numbers(t)
    return re.sub(r"\s+", " ", t).strip()
