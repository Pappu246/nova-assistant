"""
Findings 3, 4 and 5: rollback must survive the failures that actually happen
after the credential has been written.

Finding 3 - the restore temp file was created with NO hardening at all, so the
restore copy of the user's configuration could transiently exist world-readable
and could be installed as the live file unhardened.

Finding 4 - ``config_written_bytes`` was only recorded when the strict write
returned True. A strict write can fail AFTER ``os.replace()`` installed the new
file (the post-replacement hardening step), so the restore could not prove the
file was ours, refused to touch it, and left the NEW address in place while the
OLD credential was rolled back.

Finding 5 - ``ConfigLockTimeout`` is a ``RuntimeError`` and was not in
``except (SetupAborted, OSError)``, so it escaped after the write with no
rollback at all.

Every test here drives the real ``store_credentials()`` transaction with an
explicit generic platform, so it exercises the same code a Linux or macOS user
runs rather than the Windows Credential Manager gate.
"""
import json
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import comms_agent
import file_security
import setup_gmail_keyring as setup

SECRET = "fakeapppass12345"          # 16 chars, obviously fake
PREVIOUS = "previous-secret-1234"
GENERIC = "linux"


# ---------------------------------------------------------------------------
# a backend that really stores, so "nothing was written" is meaningful
# ---------------------------------------------------------------------------
def _backend():
    class Backend:
        def __init__(self):
            self.store = {}

        def set_password(self, service, username, password):
            self.store[(service, username)] = password

        def get_password(self, service, username):
            return self.store.get((service, username))

        def delete_password(self, service, username):
            self.store.pop((service, username), None)

    return Backend()


def _module(backend):
    class _M:
        @staticmethod
        def get_keyring():
            return backend
    return _M()


@pytest.fixture
def env(tmp_path, monkeypatch):
    for key in comms_agent.ENV_EMAIL_KEYS + comms_agent.ENV_PASSWORD_KEYS:
        monkeypatch.delenv(key, raising=False)
    config = tmp_path / "comms_config.json"
    config.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(config))
    monkeypatch.setattr(comms_agent, "_keyring_module", lambda: _module(_backend()))
    return config


# ---------------------------------------------------------------------------
# Finding 3 - the restore temp file must be hardened
# ---------------------------------------------------------------------------
def test_restore_temp_file_is_hardened_before_replacement(env, monkeypatch):
    """
    The restore image must be hardened while it is still a temp file, i.e.
    before it becomes the live configuration. Otherwise the user's config can
    be installed (and briefly exist) with default permissions.
    """
    before = b'{"gmail": "old@x.com"}'
    ours = b'{"gmail": "new@x.com"}'
    env.write_bytes(ours)          # the live file holds THIS RUN's output

    hardened = []
    real_harden = comms_agent._harden_and_verify

    def spy(path):
        hardened.append(str(path))
        return real_harden(path)

    monkeypatch.setattr(comms_agent, "_harden_and_verify", spy)

    state = setup._restore_config_bytes(str(env), before, True, ours)
    assert "restored to its previous contents" in state, state

    temp_hardening = [p for p in hardened if ".comms-restore-" in p]
    assert temp_hardening, (
        "the restore temporary file was never hardened: " + repr(hardened))
    assert env.read_bytes() == before


def test_restore_fails_closed_when_the_temp_cannot_be_hardened(env, monkeypatch):
    """
    Windows reports the weak chmod fallback as NOT hardened. A restore must
    then refuse to install the file and say so - never claim a secure restore.
    """
    before = b'{"gmail": "old@x.com"}'
    ours = b'{"gmail": "new@x.com"}'
    env.write_bytes(ours)
    monkeypatch.setattr(comms_agent, "_harden_and_verify",
                        lambda _p: (False, "file permissions could not be restricted"))

    state = setup._restore_config_bytes(str(env), before, True, ours)
    assert "could NOT be restored" in state, state
    assert "restored to its previous" not in state, "a failed restore claimed success"
    # The live file is untouched, and no temp file is left behind.
    assert env.read_bytes() == ours
    leftovers = [p.name for p in env.parent.iterdir()
                 if p.name.startswith(".comms-restore-")]
    assert leftovers == [], f"restore temp files left behind: {leftovers}"


# ---------------------------------------------------------------------------
# Finding 4 - a failure AFTER os.replace must still restore the config
# ---------------------------------------------------------------------------
def test_post_replacement_hardening_failure_restores_the_config(env, monkeypatch):
    """
    The strict write installs the new file, THEN hardening fails. The exact
    installed bytes must already be recorded, so the transaction can restore
    the original config instead of leaving the new address in place next to a
    rolled-back credential.
    """
    env.write_text('{"gmail": "old@x.com"}', encoding="utf-8")
    before = env.read_bytes()

    backend = _backend()
    # Fail the POST-replacement hardening pass only. The pre-replacement pass
    # (on the temp file) must succeed, otherwise strict mode aborts before the
    # replace and never reaches the state under test.
    real = comms_agent._harden_and_verify
    calls = []

    def failing_second(path):
        calls.append(str(path))
        if ".comms-" in path and ".tmp" in path:
            return real(path)          # temp file: allow the replace to happen
        return False, "file permissions could not be restricted"

    monkeypatch.setattr(comms_agent, "_harden_and_verify", failing_second)

    ok, msg = setup.store_credentials("boss@gmail.com", SECRET,
                                      keyring_module=_module(backend),
                                      platform=GENERIC)

    assert ok is False, "a write that could not be protected reported success"
    assert SECRET not in msg
    assert env.read_bytes() == before, (
        "the new address survived while the credential was rolled back: "
        + env.read_text(encoding="utf-8"))
    # The credential must not have been left behind either.
    assert backend.store.get((setup.SERVICE, "boss@gmail.com")) != SECRET, (
        "the credential stayed stored after a failed transaction")


# ---------------------------------------------------------------------------
# Finding 5 - ConfigLockTimeout must roll back, not escape
# ---------------------------------------------------------------------------
def test_lock_timeout_after_storing_rolls_back(env, monkeypatch):
    """
    A lock timeout raised during the config step used to propagate straight out
    of store_credentials() - a RuntimeError, not caught by the OSError handler -
    leaving the new credential live with no rollback.
    """
    env.write_text('{"gmail": "old@x.com"}', encoding="utf-8")
    backend = _backend()
    backend.store[(setup.SERVICE, "boss@gmail.com")] = PREVIOUS

    def timeout(*_a, **_k):
        raise comms_agent.ConfigLockTimeout("lock timeout after 5s")

    monkeypatch.setattr(comms_agent, "_config_lock", timeout)

    ok, msg = setup.store_credentials("boss@gmail.com", SECRET,
                                      keyring_module=_module(backend),
                                      platform=GENERIC)

    assert ok is False, "a lock timeout must not report success"
    assert SECRET not in msg
    assert backend.store[(setup.SERVICE, "boss@gmail.com")] == PREVIOUS, (
        "the previous credential was not restored after the lock timeout")


def test_keyboard_interrupt_is_not_swallowed(env, monkeypatch):
    """Ctrl-C must propagate: it is not a transaction failure."""
    backend = _backend()
    monkeypatch.setattr(comms_agent, "_config_lock",
                        lambda *a, **k: (_ for _ in ()).throw(KeyboardInterrupt()))
    with pytest.raises(KeyboardInterrupt):
        setup.store_credentials("boss@gmail.com", SECRET,
                                keyring_module=_module(backend),
                                platform=GENERIC)


def test_no_secret_in_any_failure_message(env, monkeypatch):
    """None of these paths may put the password in the message."""
    env.write_text("{}", encoding="utf-8")
    backend = _backend()
    monkeypatch.setattr(comms_agent, "_config_lock",
                        lambda *a, **k: (_ for _ in ()).throw(
                            comms_agent.ConfigLockTimeout("boom")))
    ok, msg = setup.store_credentials("boss@gmail.com", SECRET,
                                      keyring_module=_module(backend),
                                      platform=GENERIC)
    assert ok is False
    assert SECRET not in msg
