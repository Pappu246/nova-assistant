"""Regression tests for fail-closed voice authorization."""
import ast
import builtins
import sys
import types
from pathlib import Path

import numpy as np

from voice_auth import is_authorized_speaker


def _install_voice_id(monkeypatch, verifier):
    module = types.ModuleType("voice_id")
    module.is_boss = verifier
    monkeypatch.setitem(sys.modules, "voice_id", module)


def test_missing_voice_id_import_rejects_audio(monkeypatch):
    original_import = builtins.__import__

    def blocked_import(name, globals=None, locals=None, fromlist=(), level=0):
        if name == "voice_id":
            raise ImportError("synthetic missing voice verifier")
        return original_import(name, globals, locals, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", blocked_import)
    assert is_authorized_speaker(object()) is False


def test_voice_verifier_exception_rejects_audio(monkeypatch):
    def broken_verifier(_audio):
        raise RuntimeError("synthetic verifier failure")

    _install_voice_id(monkeypatch, broken_verifier)
    assert is_authorized_speaker(object()) is False


def test_negative_voice_verification_rejects_audio(monkeypatch):
    _install_voice_id(monkeypatch, lambda _audio: False)
    assert is_authorized_speaker(object()) is False


def test_only_positive_voice_verification_authorizes_audio(monkeypatch):
    _install_voice_id(monkeypatch, lambda _audio: True)
    assert is_authorized_speaker(object()) is True


def test_nova_allow_any_cannot_bypass_missing_voice_profile(monkeypatch, tmp_path):
    import voice_id

    monkeypatch.setenv("NOVA_ALLOW_ANY", "1")
    monkeypatch.setattr(voice_id, "VOICE_DB", str(tmp_path / "missing-profile.npy"))
    monkeypatch.setattr(voice_id, "LEGACY_VOICE_DB", str(tmp_path / "missing-profile.pkl"))
    audio = np.zeros(16000, dtype=np.int16)

    assert voice_id.is_boss(audio) is False


def test_suno_voice_entrypoints_use_shared_fail_closed_verifier():
    source = Path(__file__).resolve().parents[1] / "suno.py"
    tree = ast.parse(source.read_text(encoding="utf-8-sig"))
    functions = {
        node.name: node
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }

    for name in ("listen", "listen_continuous"):
        assert name in functions
        calls = {
            node.func.id
            for node in ast.walk(functions[name])
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
        }
        assert "is_authorized_speaker" in calls
        assert "is_boss" not in calls


def test_ci_workflow_does_not_enable_voice_auth_bypass():
    workflow = (
        Path(__file__).resolve().parents[1] / ".github" / "workflows" / "tests.yml"
    ).read_text(encoding="utf-8-sig")
    assert 'NOVA_ALLOW_ANY: "1"' not in workflow

def test_rt_main_authenticates_audio_before_transcription():
    source = Path(__file__).resolve().parents[1] / "rt_main.py"
    tree = ast.parse(source.read_text(encoding="utf-8-sig"))
    realtime_loop = next(
        node for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "realtime_loop"
    )
    auth_guards = [
        node for node in ast.walk(realtime_loop)
        if isinstance(node, ast.If)
        and isinstance(node.test, ast.UnaryOp)
        and isinstance(node.test.op, ast.Not)
        and isinstance(node.test.operand, ast.Call)
        and isinstance(node.test.operand.func, ast.Name)
        and node.test.operand.func.id == "is_authorized_speaker"
    ]
    stt_calls = [
        node for node in ast.walk(realtime_loop)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "rt_stt"
        and node.func.attr == "transcribe"
    ]

    assert len(auth_guards) == 1
    assert len(stt_calls) == 1
    assert auth_guards[0].lineno < stt_calls[0].lineno


# ---- strict verdicts (only a real True authorizes) ----

import pytest  # noqa: E402

import voice_auth  # noqa: E402


@pytest.mark.parametrize("verdict", [1, "yes", "True", object(), None, [True], 0.9])
def test_non_boolean_truthy_verdicts_are_rejected(monkeypatch, verdict):
    _install_voice_id(monkeypatch, lambda _audio: verdict)
    assert is_authorized_speaker(object()) is False


def test_numpy_boolean_verdicts_are_respected(monkeypatch):
    _install_voice_id(monkeypatch, lambda _audio: np.bool_(True))
    assert is_authorized_speaker(object()) is True
    _install_voice_id(monkeypatch, lambda _audio: np.bool_(False))
    assert is_authorized_speaker(object()) is False


def test_voice_auth_has_no_environment_override(monkeypatch):
    for name in ("NOVA_ALLOW_ANY", "NOVA_VOICE_BYPASS", "NOVA_DEV"):
        monkeypatch.setenv(name, "1")
    _install_voice_id(monkeypatch, lambda _audio: False)
    assert is_authorized_speaker(object()) is False
    source = Path(voice_auth.__file__).read_text(encoding="utf-8-sig")
    assert "os.environ" not in source and "getenv" not in source and "import os" not in source


# ---- readiness / startup notice (never authorizes, only explains) ----

_MODEL = object()


def _install_voice_state(monkeypatch, sb=True, enrolled=True, enrolled_error=None,
                         usable=True, model=_MODEL):
    module = types.ModuleType("voice_id")
    module._SB = sb
    if model is not False:          # False = old voice_id without get_classifier
        def get_classifier():
            if isinstance(model, Exception):
                raise model
            return model
        module.get_classifier = get_classifier
    if usable is not None:
        def profile_usable():
            if isinstance(usable, Exception):
                raise usable
            return usable
        module.profile_usable = profile_usable

    def is_enrolled():
        if enrolled_error:
            raise enrolled_error
        return enrolled
    module.is_enrolled = is_enrolled
    module.is_boss = lambda _audio: pytest.fail("readiness must not run verification")
    monkeypatch.setitem(sys.modules, "voice_id", module)


def test_readiness_ok_only_with_model_and_enrolled_voice(monkeypatch):
    _install_voice_state(monkeypatch)
    assert voice_auth.readiness() == (True, "")
    assert voice_auth.startup_notice() is None


@pytest.mark.parametrize("kwargs,needle", [
    ({"sb": False}, "speechbrain"),
    ({"enrolled": False}, "registered nahi"),
    ({"enrolled_error": OSError("synthetic")}, "OSError"),
    ({"usable": False}, "kharab"),                 # file exists but does not load
    ({"usable": ValueError("synthetic")}, "ValueError"),
    ({"usable": "yes"}, "kharab"),                 # only a real True counts
    ({"usable": None}, "available nahi"),          # old voice_id without the check
    ({"model": None}, "model load nahi"),          # SpeechBrain present, model init failed
    ({"model": OSError("synthetic cache")}, "OSError"),
    ({"model": False}, "model check available nahi"),
])
def test_readiness_explains_why_voice_is_ignored(monkeypatch, kwargs, needle):
    _install_voice_state(monkeypatch, **kwargs)
    ready, reason = voice_auth.readiness()
    assert ready is False and needle in reason
    notice = voice_auth.startup_notice()
    assert notice and needle in notice and "python voice_id.py" in notice


def test_readiness_when_verifier_cannot_import(monkeypatch):
    original_import = builtins.__import__

    def blocked_import(name, globals=None, locals=None, fromlist=(), level=0):
        if name == "voice_id":
            raise ImportError("synthetic")
        return original_import(name, globals, locals, fromlist, level)

    monkeypatch.delitem(sys.modules, "voice_id", raising=False)
    monkeypatch.setattr(builtins, "__import__", blocked_import)
    ready, reason = voice_auth.readiness()
    assert ready is False and "ImportError" in reason


def test_readiness_checks_the_model_only_after_cheap_checks(monkeypatch):
    calls = []
    _install_voice_state(monkeypatch, enrolled=False)
    sys.modules["voice_id"].get_classifier = lambda: calls.append(1) or _MODEL
    assert voice_auth.readiness()[0] is False
    assert calls == [], "no model load when nothing is registered"


def test_readiness_never_authorizes_audio(monkeypatch):
    """A ready setup still needs a positive verdict for every buffer."""
    _install_voice_state(monkeypatch)
    sys.modules["voice_id"].is_boss = lambda _audio: False
    assert voice_auth.readiness()[0] is True
    assert is_authorized_speaker(object()) is False


def test_main_continuous_mode_shows_the_startup_notice():
    source = Path(__file__).resolve().parents[1] / "main.py"
    tree = ast.parse(source.read_text(encoding="utf-8-sig"))
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "continuous_mode")
    calls = {n.func.id for n in ast.walk(fn)
             if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
    assert "startup_notice" in calls


# ---- the real profile loader (temporary files only) ----

import pickle  # noqa: E402


@pytest.fixture
def real_voice_id(monkeypatch, tmp_path):
    """The real voice_id with the CURRENT profile file (boss_voice.npy) in tmp_path."""
    import voice_id
    profile = tmp_path / "boss_voice.npy"
    monkeypatch.setattr(voice_id, "VOICE_DB", str(profile))
    monkeypatch.setattr(voice_id, "LEGACY_VOICE_DB", str(tmp_path / "boss_voice.pkl"))
    monkeypatch.setattr(voice_id, "MIGRATED_VOICE_DB", str(tmp_path / "boss_voice.pkl.migrated"))
    monkeypatch.delenv("NOVA_ALLOW_ANY", raising=False)
    return voice_id, profile


def _write_profile(path, obj=None, raw=None):
    """Write `obj` as .npy (allow_pickle=False). Objects numpy cannot store
    without pickle (dicts...) are written as pickle bytes: a corrupt .npy."""
    import io
    if raw is None:
        buf = io.BytesIO()
        try:
            np.save(buf, obj, allow_pickle=False)
            raw = buf.getvalue()
        except (ValueError, TypeError):
            raw = pickle.dumps(obj)
    path.write_bytes(raw)


def test_valid_profile_loads_and_is_usable(real_voice_id):
    voice_id, profile = real_voice_id
    _write_profile(profile, np.linspace(0.1, 1.0, 192, dtype=np.float32))
    loaded = voice_id._load_profile()
    assert loaded is not None and loaded.shape == (192,)
    assert voice_id.profile_usable() is True


@pytest.mark.parametrize("raw,obj", [
    (b"", None),                                   # empty file
    (b"\x80\x04synthetic-corrupt", None),         # truncated/corrupt pickle
    (None, "not a vector"),
    (None, np.array([], dtype=np.float32)),
    (None, np.zeros(192, dtype=np.float32)),
    (None, np.array([0.1, np.nan, 0.3], dtype=np.float32)),
    (None, np.array([0.1, np.inf], dtype=np.float32)),
    (None, {"emb": [1, 2, 3]}),
    (None, np.linspace(0.1, 1.0, 191, dtype=np.float32)),   # wrong embedding size
    (None, np.linspace(0.1, 1.0, 384, dtype=np.float32)),
    (None, np.ones(7, dtype=np.float32)),
    (None, np.full(192, 1e308)),                       # finite values, norm overflows
])
def test_unusable_profile_is_reported_and_rejects_audio(real_voice_id, monkeypatch, raw, obj):
    voice_id, profile = real_voice_id
    _write_profile(profile, obj=obj, raw=raw)
    monkeypatch.setattr(voice_id, "_embed",
                        lambda *_a, **_k: pytest.fail("no model work with an unusable profile"))
    assert voice_id.profile_usable() is False
    assert voice_id.is_boss(np.zeros(16000, dtype=np.int16)) is False


def test_missing_profile_is_not_usable(real_voice_id):
    voice_id, _ = real_voice_id
    assert voice_id.profile_usable() is False


def test_readiness_uses_the_real_loader(real_voice_id, monkeypatch):
    voice_id, profile = real_voice_id
    monkeypatch.setattr(voice_id, "_SB", True)
    monkeypatch.setattr(voice_id, "get_classifier", lambda: _MODEL)   # no real model
    _write_profile(profile, raw=b"synthetic-corrupt")
    ready, reason = voice_auth.readiness()
    assert ready is False and "kharab" in reason
    assert "python voice_id.py" in voice_auth.startup_notice()
    _write_profile(profile, np.linspace(0.1, 1.0, 192, dtype=np.float32))
    assert voice_auth.readiness() == (True, "")


def test_is_boss_compares_against_the_loaded_profile(real_voice_id, monkeypatch):
    voice_id, profile = real_voice_id
    vec = np.linspace(0.1, 1.0, 192, dtype=np.float32)
    _write_profile(profile, vec)
    monkeypatch.setattr(voice_id, "_embed", lambda *_a, **_k: vec.copy())
    assert voice_id.is_boss(np.zeros(16000, dtype=np.int16)) is True
    monkeypatch.setattr(voice_id, "_embed", lambda *_a, **_k: -vec)
    assert voice_id.is_boss(np.zeros(16000, dtype=np.int16)) is False
    monkeypatch.setattr(voice_id, "_embed", lambda *_a, **_k: np.ones(7, dtype=np.float32))
    assert voice_id.is_boss(np.zeros(16000, dtype=np.int16)) is False   # size mismatch


def test_profile_shape_is_flattened_but_size_must_match(real_voice_id):
    voice_id, profile = real_voice_id
    assert voice_id.PROFILE_DIM == 192
    _write_profile(profile, np.linspace(0.1, 1.0, 192, dtype=np.float32).reshape(1, 1, 192))
    assert voice_id.profile_usable() is True     # (1, 1, 192) as saved by older code
    _write_profile(profile, np.linspace(0.1, 1.0, 384, dtype=np.float32).reshape(2, 192))
    assert voice_id.profile_usable() is False


def test_readiness_wrong_size_profile_asks_to_re_register(real_voice_id, monkeypatch):
    voice_id, profile = real_voice_id
    monkeypatch.setattr(voice_id, "_SB", True)
    _write_profile(profile, np.ones(256, dtype=np.float32))
    ready, reason = voice_auth.readiness()
    assert ready is False and "dobara register" in reason


def test_readiness_reports_real_model_init_failure(real_voice_id, monkeypatch):
    """Packages 'present' but from_hparams fails -> get_classifier() is None -> not ready."""
    voice_id, profile = real_voice_id
    monkeypatch.setattr(voice_id, "_SB", True)
    monkeypatch.setattr(voice_id, "_classifier", None)

    class _BrokenEncoder:
        @staticmethod
        def from_hparams(**_kwargs):
            raise OSError("synthetic: model cache unreadable")
    monkeypatch.setattr(voice_id, "EncoderClassifier", _BrokenEncoder, raising=False)
    _write_profile(profile, np.linspace(0.1, 1.0, 192, dtype=np.float32))
    ready, reason = voice_auth.readiness()
    assert ready is False and "model load nahi" in reason
    assert "python voice_id.py" in voice_auth.startup_notice()


def test_extreme_but_finite_profile_still_compares_correctly(real_voice_id, monkeypatch):
    """1e20-sized values: float64 unit vector, so the cosine is finite and correct."""
    voice_id, profile = real_voice_id
    big = np.full(192, 1e39)          # inf after float32 conversion; fine in float64
    big[::2] = 2e39
    _write_profile(profile, big)
    assert voice_id.profile_usable() is True
    loaded = voice_id._load_profile()
    assert np.isclose(np.linalg.norm(loaded), 1.0)
    direction = big / np.linalg.norm(big)
    monkeypatch.setattr(voice_id, "_embed", lambda *_a, **_k: direction.astype(np.float32) * 3)
    assert voice_id.is_boss(np.zeros(16000, dtype=np.int16)) is True
    monkeypatch.setattr(voice_id, "_embed", lambda *_a, **_k: -direction)
    assert voice_id.is_boss(np.zeros(16000, dtype=np.int16)) is False


@pytest.mark.parametrize("emb", [
    np.zeros(192, dtype=np.float32),
    np.full(192, np.nan, dtype=np.float32),
    np.full(192, 1e308),
    np.array([], dtype=np.float32),
])
def test_unusable_embedding_is_rejected(real_voice_id, monkeypatch, emb):
    voice_id, profile = real_voice_id
    _write_profile(profile, np.linspace(0.1, 1.0, 192, dtype=np.float32))
    monkeypatch.setattr(voice_id, "_embed", lambda *_a, **_k: emb)
    assert voice_id.is_boss(np.zeros(16000, dtype=np.int16)) is False


def test_is_boss_returns_a_real_bool(real_voice_id, monkeypatch):
    voice_id, profile = real_voice_id
    vec = np.linspace(0.1, 1.0, 192, dtype=np.float32)
    _write_profile(profile, vec)
    monkeypatch.setattr(voice_id, "_embed", lambda *_a, **_k: vec)
    assert voice_id.is_boss(np.zeros(16000, dtype=np.int16)) is True
