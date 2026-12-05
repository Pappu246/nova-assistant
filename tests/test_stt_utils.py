"""stt_utils: Devanagari -> Latin words, Urdu-script retry, mic selection.

On Boss's PC Whisper wrote Hinglish speech in Urdu script
("بوچ پوریک ہیں...") and NOVA searched YouTube for it; a spoken "haan" in that
script would not approve anything. suno.py itself loads Whisper and the
microphone at import, so its pure helpers live in stt_utils and are tested here.
"""
import ast
from pathlib import Path

import pytest

import stt_utils

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("text, expected", [
    ("शाम 7 बजे याद दिलाना dawai", "shaam 7 baje yaad dilana dawai"),
    ("कल सुबह ९ बजे", "kal subah 9 baje"),
    ("10 मिनट बाद", "10 minute baad"),
    ("साढ़े 5 बजे", "saadhe 5 baje"),
    ("हाँ", "haan"),
    ("नहीं", "nahi"),
    ("टाइम क्या है", "time kya hai"),
    ("यूट्यूब खोलो", "youtube kholo"),
])
def test_fix_transcription_maps_words(text, expected):
    assert stt_utils.fix_transcription(text) == expected


@pytest.mark.parametrize("text", [
    "निकल",      # contains "कल" but is another word
    "काम",       # not "कम"
    "बसंत",      # contains "बस"
    "यहां",      # contains "हां"
])
def test_fix_transcription_never_rewrites_inside_a_word(text):
    assert stt_utils.fix_transcription(text) == text


def test_fix_transcription_keeps_latin_and_empty():
    assert stt_utils.fix_transcription("time kya hai") == "time kya hai"
    assert stt_utils.fix_transcription("") == ""
    assert stt_utils.fix_transcription(None) is None


@pytest.mark.parametrize("detected, retry", [
    ("en", None), ("hi", None), ("HI", None), (None, None), ("", None),
    ("ur", "hi"), ("pa", "hi"), ("ne", "hi"), ("ja", "hi"),
])
def test_retry_language(detected, retry):
    assert stt_utils.retry_language(detected) == retry


@pytest.mark.parametrize("text, foreign", [
    ("بوچ پوریک ہیں سارے لالیہ دوکھیں", True),
    ("ہاں", True),
    ("你好", True),
    ("time kya hai", False),
    ("टाइम क्या है", False),
    ("", False),
])
def test_has_foreign_script(text, foreign):
    assert stt_utils.has_foreign_script(text) is foreign


class FakeSD:
    def __init__(self, devices):
        self._devices = devices

    def query_devices(self):
        return self._devices


DEVICES = [
    {"name": "Microsoft Sound Mapper - Input", "max_input_channels": 2},
    {"name": "Microphone (Realtek(R) Audio)", "max_input_channels": 2},
    {"name": "Speakers (Realtek(R) Audio)", "max_input_channels": 0},
]


@pytest.mark.parametrize("value, expected", [
    ("", None),            # not set -> Windows default mic
    ("1", 1),
    (" 1 ", 1),
    ("2", None),           # output-only device
    ("99", None),          # no such device
    ("realtek", 1),        # first INPUT device whose name matches
    ("Speakers", None),    # name matches only an output device
    ("nothing-like-this", None),
])
def test_mic_device(value, expected, capsys):
    assert stt_utils.mic_device(FakeSD(DEVICES), env={"NOVA_MIC_DEVICE": value}) == expected


def test_mic_device_without_device_list():
    assert stt_utils.mic_device(None, env={"NOVA_MIC_DEVICE": "3"}) == 3
    assert stt_utils.mic_device(None, env={"NOVA_MIC_DEVICE": "Realtek"}) is None
    assert stt_utils.mic_device(None, env={}) is None


def _source(name):
    return (ROOT / name).read_text(encoding="utf-8")


def test_no_hardcoded_mic_device_left():
    """suno.py and voice_id.py registration use stt_utils.mic_device()."""
    assert "MIC_DEVICE = 1" not in _source("suno.py")
    assert "device=1" not in _source("voice_id.py")
    assert "stt_utils.mic_device(sd)" in _source("suno.py")
    assert "stt_utils.mic_device(sd)" in _source("voice_id.py")


def test_suno_transcribes_only_through_the_language_retry():
    """Every command transcription in suno.py goes through _transcribe()."""
    tree = ast.parse(_source("suno.py"))
    funcs = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}
    assert "_transcribe" in funcs
    for name in ("listen", "listen_continuous"):
        calls = [c for c in ast.walk(funcs[name]) if isinstance(c, ast.Call)]
        direct = [c for c in calls if isinstance(c.func, ast.Attribute)
                  and c.func.attr == "transcribe"]
        via = [c for c in calls if isinstance(c.func, ast.Name) and c.func.id == "_transcribe"]
        assert not direct and via, name
        has_check = any(isinstance(c.func, ast.Attribute) and c.func.attr == "has_foreign_script"
                        for c in calls)
        assert has_check, name + " must drop Urdu/CJK text"
