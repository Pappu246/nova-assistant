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
    monkeypatch.setattr(voice_id, "VOICE_DB", str(tmp_path / "missing-profile.pkl"))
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
