"""Small, dependency-free helpers for NOVA's speech input.

Kept separate from suno.py (which loads Whisper and opens the microphone at
import time) so they can be tested on any machine.

- fix_transcription(): Devanagari words Whisper often writes for Hinglish speech
  -> the Latin words the rest of NOVA understands (whole words only).
- retry_language(): Whisper sometimes detects Hindi speech as Urdu (Arabic
  script) or another language; such text is transcribed again as Hindi.
- has_foreign_script(): text still in Arabic/CJK script is not used as a command.
- mic_device(): which microphone to use (NOVA_MIC_DEVICE or the system default).
"""
import os
import re

# Devanagari -> Hinglish (Latin) words. Matched as WHOLE words only, so a short
# key such as "कल" never rewrites the middle of a longer word.
DEVANAGARI_MAP = {
    "ताम": "time", "टाइम": "time", "समय": "time", "ताईं": "time",
    "क्रोम": "chrome", "यूट्यूब": "youtube", "गूगल": "google",
    "नोवा": "nova", "हैलो": "hello", "हाय": "hi", "नमस्ते": "namaste",
    "बॉस": "boss", "ठीक": "theek", "बंद": "band",
    "खोलो": "kholo", "खोल": "kholo", "बजाओ": "bajao",
    "चलाओ": "chalao", "बढ़ाओ": "badhao", "कम": "kam",
    "म्यूट": "mute", "स्क्रीनशॉट": "screenshot", "फोटो": "photo",
    "आवाज़": "volume", "आवाज": "volume", "गाना": "gaana",
    "गाने": "gaana", "रुको": "ruko", "रुक": "ruk",
    "स्टॉप": "stop", "चुप": "chup", "बस": "bas",
    "मेरा": "mera", "मेरी": "meri", "मेरे": "mere", "मुझे": "mujhe",
    "नाम": "naam", "क्या": "kya", "क्यों": "kyun", "कैसे": "kaise",
    "दोस्त": "dost", "भाई": "bhai", "बहन": "behen",
    "माँ": "maa", "पापा": "papa", "हूँ": "hoon", "है": "hai",
    "कर": "kar", "रहा": "raha", "रही": "rahi", "बता": "bata",
    "बताओ": "batao", "दिखा": "dikha", "दिखाओ": "dikhao",
    "अच्छा": "accha", "मदद": "madad", "मौसम": "mausam",
    "बाय": "bye", "तुम": "tum", "आप": "aap", "हो": "ho",
    "मैं": "main", "मै": "main", "जाओ": "jao", "आओ": "aao",
    # Time words, so spoken reminders reach the time parser in Latin.
    "बजे": "baje", "शाम": "shaam", "सुबह": "subah", "रात": "raat",
    "दोपहर": "dopahar", "आज": "aaj", "कल": "kal", "परसों": "parso",
    "मिनट": "minute", "मिनिट": "minute", "घंटे": "ghante", "घंटा": "ghanta",
    "सेकंड": "second", "बाद": "baad", "साढ़े": "saadhe", "साढे": "saadhe",
    "सवा": "sava", "पौने": "paune", "याद": "yaad", "दिलाना": "dilana",
    "दिलाओ": "dilao", "दिला": "dila",
    # Yes / no, so a spoken confirmation is recognised.
    "हाँ": "haan", "हां": "haan", "नहीं": "nahi", "नही": "nahi", "ओके": "ok",
}

_DEVANAGARI_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")
# A Devanagari letter/mark or a Latin word character on either side means
# "inside a longer word".
_WORD_CHAR = r"[\u0900-\u097F\w]"
_MAP_RE = re.compile(
    r"(?<!" + _WORD_CHAR + r")("
    + "|".join(re.escape(k) for k in sorted(DEVANAGARI_MAP, key=len, reverse=True))
    + r")(?!" + _WORD_CHAR + r")"
)

# Arabic/Urdu (incl. presentation forms) and CJK scripts.
_FOREIGN_SCRIPT = re.compile(
    "[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF"
    "\u4e00-\u9fff\u3040-\u30ff]"
)

# Languages NOVA expects from Boss. Whisper's other guesses for Hinglish speech
# (mostly Urdu) are transcribed again as Hindi.
_EXPECTED_LANGUAGES = ("en", "hi")


def fix_transcription(text):
    """Map known Devanagari words (whole words) and digits to Latin."""
    if not text:
        return text
    t = str(text).translate(_DEVANAGARI_DIGITS)
    t = _MAP_RE.sub(lambda m: DEVANAGARI_MAP[m.group(1)], t)
    return re.sub(r"\s+", " ", t).strip()


def stop_word_in(text, words):
    """The first stop word found in text as a WHOLE word ("bas" in "basically"
    or "stop" in "stopwatch" do not count), else None."""
    if not text:
        return None
    t = str(text).lower()
    for w in words:
        if re.search(r"(?<!" + _WORD_CHAR + r")" + re.escape(str(w).lower()) + r"(?!" + _WORD_CHAR + r")", t):
            return w
    return None


def retry_language(detected):
    """Language to transcribe again with, or None when the first pass is fine."""
    if not detected:
        return None
    if str(detected).strip().lower() in _EXPECTED_LANGUAGES:
        return None
    return "hi"


def has_foreign_script(text):
    """True when text contains Arabic/Urdu or CJK script (not a usable command)."""
    return bool(text) and bool(_FOREIGN_SCRIPT.search(str(text)))


def mic_device(sd=None, env=None):
    """Input device for sounddevice: an index, or None for the system default.

    NOVA_MIC_DEVICE may be a device index ("1") or part of its name
    ("Realtek"). An unknown value falls back to the system default (with a
    message) instead of crashing NOVA.
    """
    env = os.environ if env is None else env
    raw = str(env.get("NOVA_MIC_DEVICE", "") or "").strip()
    if not raw:
        return None
    devices = None
    if sd is not None:
        try:
            devices = list(sd.query_devices())
        except Exception:
            devices = None

    def _is_input(dev):
        try:
            return int(dev.get("max_input_channels", 0)) > 0
        except Exception:
            return False

    if re.fullmatch(r"\d+", raw):
        index = int(raw)
        if devices is None:
            return index
        if index < len(devices) and _is_input(devices[index]):
            return index
        print("[mic] NOVA_MIC_DEVICE=" + raw + " input device nahi hai - default mic use kar raha hoon")
        return None
    if devices is None:
        print("[mic] device list nahi mili - default mic use kar raha hoon")
        return None
    want = raw.lower()
    for index, dev in enumerate(devices):
        if _is_input(dev) and want in str(dev.get("name", "")).lower():
            return index
    print("[mic] '" + raw + "' naam ka mic nahi mila - default mic use kar raha hoon")
    return None
