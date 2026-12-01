"""
Finding 6 regression: the inbox must give Gmail SETUP guidance when the
credential is missing, not a misleading missing-RECIPIENT prompt.

The old code was:

    gmail, app_password, _ = get_email_credentials()
    if not gmail or not app_password:
        return send_email({})

``send_email({})`` has no recipient, so it fell through to:

    "Kisko bhejna hai? Email address ya saved contact bolo."

That tells the user to name a recipient when the real problem is that Gmail is
not set up - and it does so after a pointless call into the SMTP path.

The behaviour was already reachable on ``main`` (which required plaintext in
the config file). This PR makes it far easier to hit: the keyring is now the
only accepted store, so a user whose password is still sitting in
``comms_config.json`` lands here on every attempt.

The second case is the important one for security: a legacy plaintext
``app_password`` must be IGNORED, not used, and never disclosed - not in the
reply, and not on stdout/stderr.
"""
import json
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import comms_agent

LEGACY = "legacyplaintext1"        # 16 chars, obviously fake


@pytest.fixture
def empty_config(tmp_path, monkeypatch):
    path = tmp_path / "comms_config.json"
    path.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(path))
    for key in comms_agent.ENV_EMAIL_KEYS + comms_agent.ENV_PASSWORD_KEYS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(comms_agent, "_keyring_get", lambda _e: "")
    comms_agent._reset_plaintext_warning()
    return path


def _no_network(monkeypatch):
    """Fail loudly if anything tries to open SMTP/IMAP."""
    import imaplib
    import smtplib

    def boom(*a, **k):
        raise AssertionError("the network must not be contacted")

    monkeypatch.setattr(smtplib, "SMTP_SSL", boom, raising=False)
    monkeypatch.setattr(imaplib, "IMAP4_SSL", boom, raising=False)


def test_missing_credentials_return_setup_guidance(empty_config, monkeypatch):
    """No credentials at all: guidance, not "who should I send to?"."""
    _no_network(monkeypatch)
    reply = comms_agent.read_email({})
    assert "setup" in reply.lower(), reply
    assert "bhejna" not in reply.lower(), (
        "the reply still looks like a missing-recipient prompt: " + reply)


def test_missing_credentials_do_not_call_send_email(empty_config, monkeypatch):
    """The SMTP helper must not be entered at all."""
    called = []
    monkeypatch.setattr(comms_agent, "send_email",
                        lambda *a, **k: called.append(a) or "SENT")
    reply = comms_agent.read_email({})
    assert called == [], "read_email still routed through send_email()"
    assert "setup" in reply.lower()


def test_legacy_plaintext_is_ignored_but_acknowledged(empty_config, monkeypatch):
    """
    A legacy plaintext password: not used, not leaked, but the user is told it
    exists so they can remove it.
    """
    _no_network(monkeypatch)
    empty_config.write_text(
        json.dumps({"gmail": "boss@gmail.com", "app_password": LEGACY}),
        encoding="utf-8")

    reply = comms_agent.read_email({})
    assert LEGACY not in reply, "the legacy plaintext password leaked into the reply"
    assert "setup" in reply.lower()
    assert "purana" in reply.lower() or "old" in reply.lower(), (
        "the user is not told that a stale plaintext password is present")


def test_legacy_plaintext_is_never_used_as_a_credential(empty_config, monkeypatch):
    """The legacy value must not authenticate anything."""
    _no_network(monkeypatch)
    empty_config.write_text(
        json.dumps({"gmail": "boss@gmail.com", "app_password": LEGACY}),
        encoding="utf-8")

    _email, password, source = comms_agent.get_email_credentials()
    assert password == "", "the legacy plaintext value was returned as a credential"
    assert source == "missing"


def test_no_secret_in_stdout(empty_config, monkeypatch, capsys):
    """Nothing secret may reach stdout or stderr."""
    _no_network(monkeypatch)
    empty_config.write_text(
        json.dumps({"gmail": "boss@gmail.com", "app_password": LEGACY}),
        encoding="utf-8")

    comms_agent.read_email({})
    captured = capsys.readouterr()
    assert LEGACY not in captured.out
    assert LEGACY not in captured.err
