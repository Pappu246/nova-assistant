"""Telegram authorization regressions; no real bot, network or credentials."""
import asyncio
import importlib.util
from pathlib import Path
import sys
import types

import pytest


@pytest.fixture
def bridge(monkeypatch):
    # Load the bridge with inert modules, without importing NOVA's real brain or
    # initializing a Telegram client. Never start polling in these tests.
    telegram = types.ModuleType("telegram")
    telegram.Update = type("Update", (), {})
    ext = types.ModuleType("telegram.ext")
    ext.Application = object
    ext.CommandHandler = object
    ext.MessageHandler = object
    ext.filters = object()
    ext.ContextTypes = types.SimpleNamespace(DEFAULT_TYPE=object)
    brain = types.ModuleType("brain")
    brain.ask_nova = lambda text, history: "synthetic reply"
    monkeypatch.setitem(sys.modules, "telegram", telegram)
    monkeypatch.setitem(sys.modules, "telegram.ext", ext)
    monkeypatch.setitem(sys.modules, "brain", brain)
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)
    path = Path(__file__).resolve().parents[1] / "telegram_bridge.py"
    spec = importlib.util.spec_from_file_location("nova_telegram_auth_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def update(chat_id=123, user_id=123, chat_type="private"):
    return types.SimpleNamespace(
        effective_chat=types.SimpleNamespace(id=chat_id, type=chat_type),
        effective_user=types.SimpleNamespace(id=user_id),
    )


@pytest.mark.parametrize("configured", [None, "", "0", "-123", "+123", " 123", "123 ", "１２３", "1" * 21])
def test_invalid_or_missing_id_denies_all(bridge, monkeypatch, configured):
    monkeypatch.setattr(bridge, "ALLOWED_CHAT_ID", configured)
    assert bridge._configured_chat_id() is None
    assert bridge._is_allowed(update()) is False


def test_only_matching_private_user_is_allowed(bridge, monkeypatch):
    monkeypatch.setattr(bridge, "ALLOWED_CHAT_ID", "123")
    assert bridge._is_allowed(update()) is True
    assert bridge._is_allowed(update(chat_id=124)) is False
    assert bridge._is_allowed(update(user_id=124)) is False
    assert bridge._is_allowed(update(chat_type="group")) is False
    assert bridge._is_allowed(update(chat_type="supergroup")) is False
    assert bridge._is_allowed(types.SimpleNamespace(effective_chat=None, effective_user=None)) is False


def test_missing_id_never_starts_polling(bridge, monkeypatch):
    class ForbiddenApplication:
        @staticmethod
        def builder():
            raise AssertionError("must not construct a bot")

    monkeypatch.setattr(bridge, "TOKEN", "synthetic-token")
    monkeypatch.setattr(bridge, "ALLOWED_CHAT_ID", None)
    monkeypatch.setattr(bridge, "Application", ForbiddenApplication)
    bridge._run_bot()
    assert bridge._app is None


def test_missing_brain_never_starts_polling(bridge, monkeypatch):
    class ForbiddenApplication:
        @staticmethod
        def builder():
            raise AssertionError("must not construct a bot")

    monkeypatch.setattr(bridge, "TOKEN", "synthetic-token")
    monkeypatch.setattr(bridge, "ALLOWED_CHAT_ID", "123")
    monkeypatch.setattr(bridge, "_BRAIN", False)
    monkeypatch.setattr(bridge, "Application", ForbiddenApplication)
    bridge._run_bot()
    assert bridge._app is None


def test_unauthorised_handlers_never_call_brain_or_reply(bridge, monkeypatch):
    monkeypatch.setattr(bridge, "ALLOWED_CHAT_ID", "123")
    def forbidden(*args, **kwargs):
        raise AssertionError("unauthorised operation")
    async def forbidden_reply(*args, **kwargs):
        forbidden()
    monkeypatch.setattr(bridge, "ask_nova", forbidden)
    incoming = update(chat_id=124, user_id=124)
    incoming.message = types.SimpleNamespace(text="synthetic", reply_text=forbidden_reply)
    asyncio.run(bridge._handle_message(incoming, None))
    asyncio.run(bridge._start_cmd(incoming, None))
    asyncio.run(bridge._status_cmd(incoming, None))


def test_authorised_private_message_reaches_stub_brain(bridge, monkeypatch):
    monkeypatch.setattr(bridge, "ALLOWED_CHAT_ID", "123")
    replies = []
    calls = []
    def fake_brain(text, history):
        calls.append(text)
        return "synthetic reply"
    async def reply(text):
        replies.append(text)
    monkeypatch.setattr(bridge, "ask_nova", fake_brain)
    incoming = update()
    incoming.message = types.SimpleNamespace(text="synthetic request", reply_text=reply)
    asyncio.run(bridge._handle_message(incoming, None))
    assert calls == ["synthetic request"]
    assert replies[-1] == "synthetic reply"
