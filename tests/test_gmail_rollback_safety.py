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


# ---------------------------------------------------------------------------
# Finding A - the INSTALLED restore destination must be hardened too
#
# os.replace() installs a NEW inode. Hardening the temporary copy therefore says
# nothing about the file that ends up live: on Windows the installed file takes
# the directory ACL rather than the explicit ACL set on the temp file. The
# restore path used to verify only the copy, then report a secure restoration.
# ---------------------------------------------------------------------------
def test_restore_hardens_the_installed_destination_after_replacement(env,
                                                                     monkeypatch):
    """
    Both the temporary copy AND the installed destination must be hardened,
    and in that order: verifying the copy proves nothing if the replacement
    installs an unprotected inode.
    """
    before = b'{"gmail": "old@x.com"}'
    ours = b'{"gmail": "new@x.com"}'
    env.write_bytes(ours)

    hardened = []
    real_harden = comms_agent._harden_and_verify

    def spy(path):
        hardened.append(str(path))
        return real_harden(path)

    monkeypatch.setattr(comms_agent, "_harden_and_verify", spy)

    state = setup._restore_config_bytes(str(env), before, True, ours)
    assert "restored to its previous contents" in state, state

    temp_paths = [p for p in hardened if ".comms-restore-" in p]
    dest_paths = [p for p in hardened if str(env) == p]
    assert temp_paths, "the temporary copy was never hardened: " + repr(hardened)
    assert dest_paths, ("the installed destination was never hardened: "
                        + repr(hardened))
    # Copy first, destination after it was installed.
    assert hardened.index(temp_paths[0]) < hardened.index(dest_paths[-1]), (
        "the destination was verified before the copy was moved into place")


def test_restore_reports_a_security_warning_when_the_destination_cannot_be_hardened(
        env, monkeypatch):
    """
    Injected post-replacement hardening failure: the address/file bytes are
    restored, but the run must NOT claim a secure restoration.
    """
    before = b'{"gmail": "old@x.com"}'
    ours = b'{"gmail": "new@x.com"}'
    env.write_bytes(ours)

    real = comms_agent._harden_and_verify

    def failing_destination(path):
        # The temp copy succeeds (so the replace happens); the installed file
        # fails, which is the post-replacement condition under test.
        if ".comms-restore-" in str(path):
            return real(path)
        return False, "file permissions could not be restricted"

    monkeypatch.setattr(comms_agent, "_harden_and_verify", failing_destination)

    state = setup._restore_config_bytes(str(env), before, True, ours)

    assert "SECURITY WARNING" in state, (
        "a post-replacement hardening failure was not reported: " + state)
    assert "could NOT be protected" in state, state
    # It must be explicit that this is not a verified-secure restoration.
    assert "restored to its previous contents" not in state, (
        "an unprotected destination was reported as a clean restoration")
    # The bytes are restored even though protection failed - the caller is told
    # to fix permissions rather than left with the wrong address.
    assert env.read_bytes() == before, "the config bytes were not restored"
    # And no temporary file is left behind on this failure path.
    leftovers = [p.name for p in env.parent.iterdir()
                 if p.name.startswith(".comms-restore-")]
    assert leftovers == [], f"restore temp files left behind: {leftovers}"


def test_restore_cleans_up_temporary_files_on_every_path(env, monkeypatch):
    """
    No restore path may leave the temporary copy on disk - it holds the user's
    configuration and would outlive the transaction.
    """
    before = b'{"gmail": "old@x.com"}'
    ours = b'{"gmail": "new@x.com"}'
    env.write_bytes(ours)
    real = comms_agent._harden_and_verify

    # 1) success path
    state = setup._restore_config_bytes(str(env), before, True, ours)
    assert "restored to its previous contents" in state
    assert [p.name for p in env.parent.iterdir()
            if p.name.startswith(".comms-restore-")] == []

    # 2) temp-hardening failure path
    env.write_bytes(ours)
    monkeypatch.setattr(comms_agent, "_harden_and_verify",
                        lambda _p: (False, "nope"))
    setup._restore_config_bytes(str(env), before, True, ours)
    assert [p.name for p in env.parent.iterdir()
            if p.name.startswith(".comms-restore-")] == [], (
        "a temp file leaked from the fail-closed path")

    # 3) os.replace() raising
    env.write_bytes(ours)
    monkeypatch.setattr(comms_agent, "_harden_and_verify", real)
    monkeypatch.setattr(setup.os, "replace",
                        lambda *_a, **_k: (_ for _ in ()).throw(OSError("boom")))
    state = setup._restore_config_bytes(str(env), before, True, ours)
    assert "could NOT be restored" in state, state
    assert [p.name for p in env.parent.iterdir()
            if p.name.startswith(".comms-restore-")] == [], (
        "a temp file leaked from the os.replace failure path")


# ---------------------------------------------------------------------------
# Finding B - an unexpected exception after the write must still roll back
# ---------------------------------------------------------------------------
class _ExplodingStore(dict):
    """
    A store that raises on the Nth read of one key.

    The failure is injected in the DATA, never in a storage METHOD: F4 binds
    the three storage methods at pin time and refuses the transaction if they
    change, so patching ``get_password`` on the instance would be caught as a
    same-class substitution before the generic handler could ever be reached.
    """

    def __init__(self, arm_key, raise_on_read=2):
        super().__init__()
        self._arm_key = arm_key
        self._raise_on = raise_on_read
        self._reads = 0
        self.raised = 0

    raise_always_after = False

    def get(self, key, default=None):
        if key == self._arm_key:
            self._reads += 1
            if self._reads == self._raise_on:
                self.raised += 1
                raise RuntimeError("backend verification exploded")
            if self.raise_always_after and self._reads > self._raise_on:
                self.raised += 1
                raise RuntimeError("backend verification exploded")
        return super().get(key, default)


def test_unexpected_runtime_error_after_write_rolls_back(env, monkeypatch):
    """
    A plain RuntimeError raised by POST-WRITE verification used to escape
    store_credentials() with the NEW credential live and no rollback.

    Deterministic sequence required by the review:
      1. the backend probe succeeds (it uses a separate canary account),
      2. the previous credential is captured (read #1 of the real account),
      3. the new credential write succeeds,
      4. the FIRST post-write read-back (read #2) raises RuntimeError,
      5. every later rollback/verification operation succeeds.
    """
    env.write_text('{"gmail": "old@x.com"}', encoding="utf-8")
    before = env.read_bytes()

    backend = _backend()
    key = (setup.SERVICE, "boss@gmail.com")
    backend.store = _ExplodingStore(key, raise_on_read=2)
    backend.store[key] = PREVIOUS

    ok, msg = setup.store_credentials("boss@gmail.com", SECRET,
                                      keyring_module=_module(backend),
                                      platform=GENERIC)

    # The injected failure definitely fired, and only once.
    assert backend.store.raised == 1, (
        "the post-write read-back never raised: " + str(backend.store.raised))
    # 1. No exception escaped, and the operation reports failure.
    assert ok is False, "an unexpected exception was reported as success"
    # 2. The previous credential is restored EXACTLY.
    assert backend.store.get(key) == PREVIOUS, (
        "the previous credential was not restored: "
        + repr(backend.store.get(key)))
    # 3. The new credential is no longer active.
    assert backend.store.get(key) != SECRET
    # 4. The config transaction had not started, so it is byte-identical.
    assert env.read_bytes() == before, "the config was modified by a failed run"
    # 5. Nothing sensitive in the diagnostic, but the type is reported.
    assert SECRET not in msg, "the password leaked into the failure message"
    assert "RuntimeError" in msg, (
        "the exception TYPE should be reported so the failure is diagnosable: "
        + msg)
    assert "rolled back" in msg, msg


def test_unexpected_exception_reports_when_rollback_cannot_be_verified(
        env, monkeypatch):
    """
    If the rollback cannot be VERIFIED, the message must say so rather than
    implying the previous credential is confirmed back.

    The store raises on every read of the real account from the post-write
    verification onward, so the restore WRITE can succeed but its verification
    read raises - ``_rollback`` then returns False and must be reported.
    """
    env.write_text('{"gmail": "old@x.com"}', encoding="utf-8")
    backend = _backend()
    key = (setup.SERVICE, "boss@gmail.com")
    backend.store = _ExplodingStore(key, raise_on_read=2)
    backend.store.raise_always_after = True
    backend.store[key] = PREVIOUS

    ok, msg = setup.store_credentials("boss@gmail.com", SECRET,
                                      keyring_module=_module(backend),
                                      platform=GENERIC)

    assert backend.store.raised >= 1, "the test never reached the write"
    assert ok is False
    assert SECRET not in msg, "the password leaked into the failure message"
    assert "FAILED - remove the entry" in msg, (
        "an unverifiable rollback was reported as a success: " + msg)


def test_system_exit_is_not_converted_into_a_rollback(env, monkeypatch):
    """
    Finding B's new handler must not swallow BaseException: SystemExit is a
    process exit, not a transaction failure.
    """
    backend = _backend()
    monkeypatch.setattr(comms_agent, "_config_lock",
                        lambda *a, **k: (_ for _ in ()).throw(SystemExit()))
    with pytest.raises(SystemExit):
        setup.store_credentials("boss@gmail.com", SECRET,
                                keyring_module=_module(backend),
                                platform=GENERIC)
