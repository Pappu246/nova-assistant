"""
SEC-04 follow-up: Windows filesystem protection for credential files.

`os.chmod(0o600)` does nothing useful on Windows (it only toggles the
read-only bit), so the previous "chmod 600" claim was not real protection for
Windows users. These tests pin the ACL path.
"""
import os
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import comms_agent
import file_security

#: Permission-bit assertions are only meaningful where the OS enforces POSIX
#: mode bits. On native Windows ``os.chmod`` cannot express 0o600/0o644 at all,
#: so ``stat()`` reports the directory's inherited ACL (observed as 0o666) no
#: matter what the hardening code did. That is a property of the platform, not
#: of the code under test: the MODE tests are skipped there, while the
#: Windows-specific behaviour is covered by the ACL tests below and in
#: ``test_gmail_hardening.py``.
#:
#: The guard tests the real OS, not the ``is_windows`` stand-in that several
#: tests monkeypatch, so simulating Windows on a POSIX host still runs these.
posix_only = pytest.mark.skipif(
    os.name == "nt",
    reason="POSIX permission bits are not modelled by Windows; "
           "ACL coverage applies instead")


def test_acl_commands_are_argv_lists_without_a_shell(monkeypatch):
    monkeypatch.setenv("USERNAME", "boss")
    cmds = file_security.windows_acl_commands(r"C:\Nova\comms_config.json")
    assert cmds == [
        ["icacls", r"C:\Nova\comms_config.json", "/inheritance:r"],
        ["icacls", r"C:\Nova\comms_config.json", "/grant:r", "boss:(F)"],
    ]


def test_acl_commands_use_explicit_user(monkeypatch):
    monkeypatch.delenv("USERNAME", raising=False)
    monkeypatch.delenv("USER", raising=False)
    cmds = file_security.windows_acl_commands("/tmp/x.json", user="alice")
    assert cmds[-1][-1] == "alice:(F)"


def test_harden_file_on_windows_runs_icacls_without_shell(monkeypatch):
    calls = []

    def fake_run(argv, **kwargs):
        calls.append((list(argv), kwargs))
        return type("R", (), {"returncode": 0})()

    monkeypatch.setattr(file_security, "is_windows", lambda: True)
    monkeypatch.setattr(file_security.subprocess, "run", fake_run)
    ok, mechanism = file_security.harden_file(r"C:\Nova\comms_config.json",
                                              user="boss")
    assert ok is True
    assert mechanism == "acls"
    assert calls[0][0][:2] == ["icacls", r"C:\Nova\comms_config.json"]
    assert "/inheritance:r" in calls[0][0]
    assert calls[-1][0][-1] == "boss:(F)"
    for _argv, kwargs in calls:
        assert kwargs.get("shell", False) is False


@posix_only
def test_harden_file_on_posix_falls_back_to_chmod(tmp_path, monkeypatch):
    target = tmp_path / "comms_config.json"
    target.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(file_security, "is_windows", lambda: False)
    ok, mechanism = file_security.harden_file(str(target))
    assert ok is True
    assert mechanism == "chmod"
    assert oct(target.stat().st_mode & 0o777) == "0o600"


def test_save_json_calls_harden_file(tmp_path, monkeypatch):
    """
    Phase 1B / Stage 5: hardening now happens TWICE, on purpose.

    The temp file is hardened BEFORE os.replace() installs it, so the live path
    is never briefly unprotected; and the installed file is hardened again
    AFTERWARDS, because os.replace() lands a new inode (on Windows that inode
    carries the directory ACL, not the replaced file's explicit ACL).

    The assertion is therefore: a hardening call happened for the temp file, and
    the LAST hardening call targets the real path - which is the one that
    determines the file's final protection.
    """
    target = tmp_path / "comms_config.json"
    seen = []
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(target))
    monkeypatch.setattr(file_security, "harden_file",
                        lambda path, *a, **k: seen.append(path) or (True, "chmod"))
    assert comms_agent._save_json(str(target), {"gmail": "a@b.com"}) is True

    assert seen, "harden_file was never called"
    assert seen[-1] == str(target), (
        "the last hardening pass must target the real file, not the temp file")
    assert any(p != str(target) for p in seen), (
        "the temp file should be hardened before it is moved into place")
    data = target.read_text(encoding="utf-8")
    assert "app_password" not in data


@posix_only
def test_saved_config_is_not_world_readable(tmp_path, monkeypatch):
    target = tmp_path / "comms_config.json"
    monkeypatch.setattr(file_security, "is_windows", lambda: False)
    assert comms_agent._save_json(str(target), {"gmail": "a@b.com"}) is True
    assert oct(target.stat().st_mode & 0o777) == "0o600"


def test_protection_status_reports_no_contents(tmp_path):
    target = tmp_path / "secret.json"
    target.write_text('{"app_password": "should-never-be-returned"}',
                      encoding="utf-8")
    status = file_security.protection_status(str(target))
    assert status["exists"] is True
    assert "should-never-be-returned" not in str(status)


def test_no_plaintext_password_in_errors(tmp_path, monkeypatch):
    """A save failure must not echo the credential."""
    secret = "abcd efgh ijkl mnop".replace(" ", "")
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(tmp_path / "cfg.json"))

    def boom(path, *a, **k):
        raise OSError("permission denied")

    monkeypatch.setattr(comms_agent, "_load_json", lambda *a, **k: {})
    # Phase 1B / Finding 1: _keyring_set() no longer exists - setup_email()
    # delegates to setup_gmail_keyring.store_credentials(). With no usable
    # keyring the delegating path refuses before it ever reaches _save_json,
    # which is exactly the property this test is protecting.
    monkeypatch.setattr(comms_agent, "_keyring_module", lambda: None)
    monkeypatch.setattr(comms_agent, "_env_first", lambda keys: "")
    monkeypatch.setattr(comms_agent, "_save_json", boom)
    reply = comms_agent.setup_email({"email": "a@b.com", "app_password": secret})
    assert secret not in reply


def test_harden_file_reports_failure_when_acl_fails(monkeypatch):
    """
    WINDOWS PERMISSION FIX: when icacls fails, the chmod fallback must NOT be
    reported as a security success. On Windows chmod only toggles the read-only
    bit; treating it as success previously let the strict F2 write path report
    an unprotected credential file as hardened.

    This test replaces the old one that asserted ``ok is (mechanism == "chmod")``
    - i.e. that pinned the vulnerable behaviour as correct.
    """
    def failing_run(argv, **kwargs):
        return type("R", (), {"returncode": 1})()

    chmod_calls = []
    monkeypatch.setattr(file_security, "is_windows", lambda: True)
    monkeypatch.setattr(file_security.subprocess, "run", failing_run)
    # chmod SUCCEEDS here: this is the dangerous case, because success used to
    # be reported as hardening.
    monkeypatch.setattr(file_security.os, "chmod",
                        lambda p, m: chmod_calls.append((p, m)))

    ok, mechanism = file_security.harden_file(r"C:\Nova\x.json", user="boss")

    assert chmod_calls, "the chmod fallback should still be attempted"
    assert ok is False, (
        "a Windows ACL failure was reported as successful hardening; chmod "
        "cannot restrict who can read a file on Windows")
    assert mechanism != "acls", "the ACL mechanism must not be claimed"
    assert mechanism == "chmod-weak", (
        "the weak outcome must be distinguishable, got " + repr(mechanism))


def test_windows_chmod_fallback_never_reports_security_success(tmp_path,
                                                               monkeypatch):
    """
    Same guarantee on a REAL file, without touching global platform state:
    only ``file_security.is_windows`` is patched, and it is restored by
    monkeypatch so unrelated tests see the real platform again.

    Asserts the caller-visible contract: a boolean that can be trusted as
    "this file is protected".
    """
    target = tmp_path / "comms_config.json"
    target.write_text('{"gmail": "a@b.co"}', encoding="utf-8")

    def failing_run(argv, **kwargs):
        return type("R", (), {"returncode": 1})()

    monkeypatch.setattr(file_security, "is_windows", lambda: True)
    monkeypatch.setattr(file_security.subprocess, "run", failing_run)

    ok, mechanism = file_security.harden_file(str(target), user="boss")

    assert ok is False, "chmod on Windows must never be reported as hardening"
    assert mechanism in {"chmod-weak", ""}, (
        "unexpected mechanism for the failed Windows path: " + repr(mechanism))
    # The file still exists and was not destroyed by the failed hardening.
    assert target.exists()
