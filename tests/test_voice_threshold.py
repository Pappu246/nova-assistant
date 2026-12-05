"""Voice match threshold: other people must not pass as Boss.

Measured on Boss's PC (fresh registration): Boss 0.50-0.68, another person
0.17-0.34. The old limit 0.25 accepted the other person ("kisi ka bhi awaaz
sunkar bol de raha hai"). Profile and embeddings are synthetic unit vectors
with an exact cosine similarity; no model or microphone is used.
"""
import math

import numpy as np
import pytest

import voice_id

DIM = voice_id.PROFILE_DIM
E1 = np.zeros(DIM)
E1[0] = 1.0
E2 = np.zeros(DIM)
E2[1] = 1.0
AUDIO = np.zeros(16000, dtype=np.int16)


@pytest.fixture
def speaker(monkeypatch):
    """speaker(sim) -> is_boss() result for a voice with cosine `sim` to Boss."""
    monkeypatch.delenv("NOVA_VOICE_THRESHOLD", raising=False)
    monkeypatch.setattr(voice_id, "is_enrolled", lambda: True)
    monkeypatch.setattr(voice_id, "_load_profile", lambda: E1.copy())

    def run(sim, **kwargs):
        emb = sim * E1 + math.sqrt(max(0.0, 1.0 - sim * sim)) * E2
        monkeypatch.setattr(voice_id, "_embed", lambda *_a, **_k: emb.astype(np.float32))
        return voice_id.is_boss(AUDIO, **kwargs)
    return run


@pytest.mark.parametrize("sim", [0.17, 0.26, 0.28, 0.34, 0.39, 0.395])
def test_other_people_measured_on_boss_pc_are_rejected(speaker, sim):
    assert speaker(sim) is False


@pytest.mark.parametrize("sim", [0.41, 0.50, 0.51, 0.56, 0.64, 0.68])
def test_boss_measured_scores_are_accepted(speaker, sim):
    assert speaker(sim) is True


def test_default_threshold_value():
    assert voice_id.VOICE_MATCH_THRESHOLD == pytest.approx(0.40)


@pytest.mark.parametrize("env, expected", [
    ("", 0.40), ("0.45", 0.45), ("0.6", 0.6),
    ("0.25", 0.40), ("0", 0.40), ("-1", 0.40),      # can never be loosened
    ("abc", 0.40), ("nan", 0.40), ("inf", 0.40),
    ("2", 0.95),                                     # capped: never impossible
])
def test_env_can_only_make_it_stricter(monkeypatch, env, expected):
    monkeypatch.setenv("NOVA_VOICE_THRESHOLD", env)
    assert voice_id.match_threshold() == pytest.approx(expected)


def test_env_stricter_threshold_is_used(speaker, monkeypatch):
    monkeypatch.setenv("NOVA_VOICE_THRESHOLD", "0.55")
    assert speaker(0.50) is False
    assert speaker(0.60) is True


@pytest.mark.parametrize("bad", [0.1, 0.25, -5, "x", None, float("nan")])
def test_caller_threshold_cannot_loosen(speaker, bad):
    assert speaker(0.30, threshold=bad) is False


def test_caller_threshold_can_tighten(speaker):
    assert speaker(0.50, threshold=0.6) is False
    assert speaker(0.65, threshold=0.6) is True


def test_reject_message_says_why(speaker, capsys):
    speaker(0.28)
    out = capsys.readouterr().out
    assert "0.28" in out and "0.40" in out and "match nahi" in out
