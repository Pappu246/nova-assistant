"""
Phase 1B implementation tests: atomic storage, probe hygiene, IMAP safety.

These are the tests for the *new* controls added in this phase. They live in a
separate module so the intent is obvious: `test_gmail_setup.py` covers the
transactional writer and its identity policy, `test_gmail_credentials.py` covers
the credential-resolution contract, and this file covers

  * Stage 5 - atomic configuration replacement, permissions, locking,
  * Stage 7 - probe entry safety (no residue, no clobbering, no false "clean"),
  * Stage 6 - IMAP redaction and guaranteed connection cleanup.

Nothing here contacts the network, and no real credential is used.
"""
import io
import json
import os
import pathlib
import stat
import sys
import time
import types

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import comms_agent
import setup_gmail_keyring as setup

SECRET = "fakeapppass12345"

#: See the same marker in ``test_file_security.py``: exact mode-bit assertions
#: only hold where the OS models POSIX permissions. On native Windows
#: ``stat()`` reports the inherited directory ACL (0o666 here) because
#: ``os.chmod`` cannot set 0o600 - so the mode half of the atomic-write test is
#: skipped there. The atomicity half still runs everywhere.
posix_only = pytest.mark.skipif(
    os.name == "nt",
    reason="POSIX permission bits are not modelled by Windows; "
           "ACL coverage applies instead")


# ---------------------------------------------------------------------------
# STAGE 5 - atomic configuration writes
# ---------------------------------------------------------------------------
@pytest.fixture
def config(tmp_path, monkeypatch):
    path = tmp_path / "comms_config.json"
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(path))
    return path


def test_atomic_write_leaves_no_temp_files(config):
    path = str(config)
    assert comms_agent._save_json(path, {"gmail": "a@b.co"}) is True
    leftovers = [p.name for p in config.parent.iterdir()
                 if p.name.startswith(".comms-")]
    assert leftovers == [], f"temporary files left behind: {leftovers}"


def test_atomic_write_replaces_a_corrupt_file_completely(config):
    """The old file is either intact or fully replaced - never truncated."""
    config.write_text("{ this is not json", encoding="utf-8")
    assert comms_agent._save_json(str(config), {"gmail": "a@b.co"}) is True
    assert json.loads(config.read_text(encoding="utf-8")) == {"gmail": "a@b.co"}


@posix_only
def test_atomic_write_hardens_an_existing_world_readable_file(config):
    """
    The old `os.open(..., 0o600)` only applied the mode on CREATION, so an
    existing 0644 file stayed 0644 forever. A replacement installs a new inode,
    so the mode finally applies.

    POSIX-only: this asserts exact mode bits, which native Windows does not
    model (``os.chmod`` cannot set 0o644 either, so even the setup line below
    is meaningless there). The replacement-is-atomic half is covered by
    ``test_atomic_write_replaces_a_corrupt_file_completely``, which runs
    everywhere.
    """
    config.write_text("{}", encoding="utf-8")
    os.chmod(config, 0o644)
    assert oct(config.stat().st_mode & 0o777) == "0o644"

    assert comms_agent._save_json(str(config), {"gmail": "a@b.co"}) is True

    mode = stat.S_IMODE(config.stat().st_mode)
    assert oct(mode) == "0o600", f"existing file kept mode {oct(mode)}"


def test_atomic_write_failure_keeps_the_previous_file(config, monkeypatch):
    """A failed write must not damage the config that is already there."""
    config.write_text('{"gmail": "old@b.co"}', encoding="utf-8")
    before = config.read_bytes()

    class Unserialisable:
        pass

    ok = comms_agent._save_json(str(config), {"gmail": Unserialisable()})

    assert ok is False, "a serialisation failure must be reported"
    assert config.read_bytes() == before, "the live file was damaged"
    leftovers = [p.name for p in config.parent.iterdir()
                 if p.name.startswith(".comms-")]
    assert leftovers == [], f"temporary files left behind: {leftovers}"


def test_atomic_write_failure_cleans_up_the_temp_file(config, monkeypatch):
    """Even when the REPLACE fails, the temp file is removed."""
    config.write_text('{"gmail": "old@b.co"}', encoding="utf-8")

    def boom(src, dst):
        raise OSError("replace refused")

    monkeypatch.setattr(comms_agent.os, "replace", boom)
    ok = comms_agent._save_json(str(config), {"gmail": "new@b.co"})

    assert ok is False
    leftovers = [p.name for p in config.parent.iterdir()
                 if p.name.startswith(".comms-")]
    assert leftovers == [], f"temporary file leaked on replace failure: {leftovers}"
    assert json.loads(config.read_text(encoding="utf-8"))["gmail"] == "old@b.co"


def test_atomic_write_reports_hardening_failure(config, monkeypatch):
    """
    F2: under STRICT protection a write that cannot be hardened must report
    failure. The previous version of this test asserted ``ok is True``, which
    locked in the bug: an unprotected file was announced as a clean success.
    """
    import file_security
    monkeypatch.setattr(file_security, "harden_file", lambda *a, **k: (False, ""))
    ok = comms_agent._save_json(str(config), {"gmail": "a@b.co"},
                                strict_protection=True)
    assert ok is False, (
        "strict protection reported success for an unprotected file")
    # Nothing was installed: neither hardening pass could protect the file, so
    # the strict path aborted before os.replace. The caller can tell this apart
    # from a successful write by the False return.
    assert not config.exists(), (
        "an unprotectable file was installed under strict protection")


def test_atomic_write_default_contract_is_unchanged_for_other_callers(
        config, monkeypatch):
    """
    F2 regression guard: unrelated callers (calendar, contacts, WhatsApp)
    keep the historic contract - content written means True, with an honest
    message about the missing protection.
    """
    import file_security
    monkeypatch.setattr(file_security, "harden_file", lambda *a, **k: (False, ""))
    ok = comms_agent._save_json(str(config), {"gmail": "a@b.co"})
    assert ok is True, "the shared default contract changed under other callers"
    assert json.loads(config.read_text(encoding="utf-8")) == {"gmail": "a@b.co"}


def test_strict_protection_aborts_before_replace_when_temp_hardening_fails(
        config, monkeypatch):
    """
    F2: a strict caller must not INSTALL a file whose protection could not be
    established. When the temp copy cannot be hardened the write aborts before
    os.replace, so the previous live config survives byte-for-byte and no temp
    file is left behind.

    The previous version of this test asserted ok is True here, which accepted
    an unprotectable file being moved into the live path.
    """
    import file_security
    target = str(config)
    config.write_text('{"gmail": "old@x.com", "keep": 1}', encoding="utf-8")
    before = config.read_bytes()

    def harden(path, *a, **k):
        # Fail only for the temp copy, so a (wrongly) proceeding install would
        # have hardened the final path successfully.
        if os.path.abspath(path) != os.path.abspath(target):
            return (False, "")
        return (True, "chmod")

    monkeypatch.setattr(file_security, "harden_file", harden)
    ok = comms_agent._save_json(target, {"gmail": "a@b.co"},
                                strict_protection=True)

    assert ok is False, "strict protection installed an unhardened temp file"
    assert config.read_bytes() == before, (
        "the previous live config was replaced by an unprotectable file")
    leftovers = [p.name for p in config.parent.iterdir()
                 if p.name.startswith(".comms-")]
    assert leftovers == [], f"temporary files leaked on the abort: {leftovers}"


def test_default_contract_still_installs_when_temp_hardening_fails(
        config, monkeypatch):
    """The legacy path keeps installing and reporting the window."""
    import file_security
    target = str(config)
    config.write_text('{"gmail": "old@x.com"}', encoding="utf-8")

    def harden(path, *a, **k):
        if os.path.abspath(path) != os.path.abspath(target):
            return (False, "")
        return (True, "chmod")

    monkeypatch.setattr(file_security, "harden_file", harden)
    ok = comms_agent._save_json(target, {"gmail": "a@b.co"})
    assert ok is True, "the shared default contract changed for other callers"
    assert json.loads(config.read_text(encoding="utf-8")) == {"gmail": "a@b.co"}


def test_gmail_setup_cannot_claim_success_when_hardening_fails(
        config, monkeypatch):
    """
    F2 end-to-end: if the config cannot be protected, Gmail setup must fail the
    whole transaction - not store the credential and report a secure success.
    """
    import file_security
    setup = pytest.importorskip("setup_gmail_keyring")
    config.write_text('{"gmail": "old@b.co", "keep": 1}', encoding="utf-8")
    monkeypatch.setattr(file_security, "harden_file", lambda *a, **k: (False, ""))
    facts = {"write_config": True, "config_path": str(config),
             "fingerprint": setup._fingerprint(str(config)),
             "config": json.loads(config.read_text(encoding="utf-8")),
             "address_source": "config"}
    with pytest.raises(OSError):
        setup._apply_config(facts, "boss@gmail.com")


def test_strict_write_aborts_before_replace_when_windows_acl_fails(
        config, monkeypatch):
    """
    WINDOWS PERMISSION FIX - strict F2 integration.

    A real Windows ACL failure (icacls returns non-zero) must make the strict
    save abort BEFORE ``os.replace``: the previous destination bytes survive,
    no temporary file is left behind, and no success value is returned.

    The platform is simulated by patching only ``file_security.is_windows`` and
    ``file_security.subprocess.run``; ``monkeypatch`` restores both, so no
    global platform state leaks into other tests. This proves the control flow,
    NOT that Windows ACLs behave this way in reality.
    """
    import file_security
    target = str(config)
    config.write_text('{"gmail": "old@x.com", "keep": 1}', encoding="utf-8")
    before = config.read_bytes()

    replaced = []
    real_replace = comms_agent.os.replace

    def recording_replace(src, dst, *a, **k):
        replaced.append((src, dst))
        return real_replace(src, dst, *a, **k)

    def failing_icacls(argv, **kwargs):
        return type("R", (), {"returncode": 1})()

    # Simulate Windows: icacls fails, but chmod would succeed. Before the fix
    # this combination reported success and the file was installed.
    monkeypatch.setattr(file_security, "is_windows", lambda: True)
    monkeypatch.setattr(file_security.subprocess, "run", failing_icacls)
    monkeypatch.setattr(file_security.os, "chmod", lambda *a, **k: None)
    monkeypatch.setattr(comms_agent.os, "replace", recording_replace)

    ok = comms_agent._save_json(target, {"gmail": "a@b.co"},
                                strict_protection=True)

    assert ok is False, "strict mode reported success on a failed Windows ACL"
    assert replaced == [], (
        f"os.replace ran despite the ACL failure: {replaced}")
    assert config.read_bytes() == before, (
        "the previous destination bytes were not preserved")
    leftovers = [p.name for p in config.parent.iterdir()
                 if p.name.startswith(".comms-")]
    assert leftovers == [], f"temporary files leaked: {leftovers}"


def test_atomic_write_preserves_unrelated_configuration(config):
    original = {"gmail": "old@b.co",
                "wa_call_names": ["Pinkesh"],
                "wa_call_button_offsets": {"voice": [1, 2]},
                "nested": {"keep": [1, 2, 3]}}
    config.write_text(json.dumps(original), encoding="utf-8")

    original["gmail"] = "new@b.co"
    assert comms_agent._save_json(str(config), original) is True

    assert json.loads(config.read_text(encoding="utf-8")) == original


def test_config_lock_is_reentrant_for_the_same_thread(config):
    """
    `_apply_config()` holds the lock and calls `_save_json()`, which takes it
    again. flock is per open file description, so a naive re-lock deadlocks -
    this proves the nesting is handled.
    """
    path = str(config)
    with comms_agent._config_lock(path):
        with comms_agent._config_lock(path):
            assert comms_agent._save_json(path, {"gmail": "a@b.co"}) is True
    assert json.loads(config.read_text(encoding="utf-8")) == {"gmail": "a@b.co"}


def test_save_json_callers_all_still_work(config, tmp_path):
    """_save_json is shared by calendar and contacts - both must still round-trip."""
    calendar = tmp_path / "calendar.json"
    contacts = tmp_path / "contacts.json"
    import comms_agent as ca
    original_calendar, original_contacts = ca.CALENDAR_PATH, ca.CONTACTS_PATH
    ca.CALENDAR_PATH, ca.CONTACTS_PATH = str(calendar), str(contacts)
    try:
        assert ca._save_json(str(calendar), {"events": []}) is True
        assert ca._save_json(str(contacts), {"Ravi": {"phone": "9876543210"}}) is True
        assert json.loads(calendar.read_text(encoding="utf-8")) == {"events": []}
        assert json.loads(contacts.read_text(encoding="utf-8")) == {
            "Ravi": {"phone": "9876543210"}}
    finally:
        ca.CALENDAR_PATH, ca.CONTACTS_PATH = original_calendar, original_contacts


def test_stale_fingerprint_is_detected_under_the_lock(config, monkeypatch):
    """
    The fingerprint check must still refuse a file that changed after
    validation - now with the check and the write inside one critical section.
    """
    config.write_text('{"gmail": "old@b.co"}', encoding="utf-8")
    facts = setup._preflight_config(str(config), "new@b.co", True, "")
    # someone edits the file after the preflight
    config.write_text('{"gmail": "theirs@b.co"}', encoding="utf-8")

    with pytest.raises(setup.ConfigChanged):
        setup._apply_config(facts, "new@b.co")

    assert json.loads(config.read_text(encoding="utf-8"))["gmail"] == "theirs@b.co"


# ---------------------------------------------------------------------------
# STAGE 7 - probe entry safety
# ---------------------------------------------------------------------------
class RecordingBackend:
    """WinVault-shaped backend that records every call and can fail on demand."""

    def __init__(self, fail_set=False, fail_get=False, fail_delete=False):
        self.store = {}
        self.calls = []
        self.fail_set = fail_set
        self.fail_get = fail_get
        self.fail_delete = fail_delete

    def set_password(self, service, username, password):
        self.calls.append(("set", service, username))
        if self.fail_set:
            raise RuntimeError("set refused")
        self.store[(service, username)] = password

    def get_password(self, service, username):
        self.calls.append(("get", service, username))
        if self.fail_get:
            raise RuntimeError("get refused")
        return self.store.get((service, username))

    def delete_password(self, service, username):
        self.calls.append(("delete", service, username))
        if self.fail_delete:
            raise RuntimeError("delete refused")
        self.store.pop((service, username), None)


RecordingBackend.__module__ = "keyring.backends.Windows"
RecordingBackend.__name__ = "WinVaultKeyring"


@pytest.fixture
def recording_backend(monkeypatch):
    setup.register_windows_backend_standin(RecordingBackend)
    backend = RecordingBackend()
    module = types.SimpleNamespace(
        get_keyring=lambda: backend,
        set_password=backend.set_password,
        get_password=backend.get_password,
        delete_password=backend.delete_password,
    )
    yield backend, module
    setup.register_windows_backend_standin(None)


def test_probe_account_is_unique_per_run():
    """A fixed probe name would collide between concurrent runs."""
    names = {setup.probe_account() for _ in range(200)}
    assert len(names) == 200
    assert all(n.startswith(setup.PROBE_USER) for n in names)


def test_probe_leaves_nothing_behind(recording_backend):
    backend, module = recording_backend
    ok, why = setup.backend_works(module, platform="linux")
    assert ok is True, why
    assert backend.store == {}, f"probe residue: {list(backend.store)}"


def test_probe_does_not_touch_an_existing_entry_under_the_old_name(
        recording_backend):
    """
    A user could already have an entry under the historical fixed probe name.
    The probe must not read, overwrite or delete it.
    """
    backend, module = recording_backend
    reserved = (setup.SERVICE, setup.PROBE_USER)
    backend.store[reserved] = "do-not-touch"

    ok, _why = setup.backend_works(module, platform="linux")

    assert ok is True
    assert backend.store[reserved] == "do-not-touch", \
        "the probe clobbered a pre-existing entry"


def test_probe_write_failure_is_reported(monkeypatch):
    setup.register_windows_backend_standin(RecordingBackend)
    backend = RecordingBackend(fail_set=True)
    module = types.SimpleNamespace(
        get_keyring=lambda: backend,
        set_password=backend.set_password,
        get_password=backend.get_password,
        delete_password=backend.delete_password,
    )
    ok, why = setup.backend_works(module, platform="linux")
    setup.register_windows_backend_standin(None)

    assert ok is False
    assert "RuntimeError" in why
    assert backend.store == {}


def test_probe_read_failure_is_reported(monkeypatch):
    setup.register_windows_backend_standin(RecordingBackend)
    backend = RecordingBackend(fail_get=True)
    module = types.SimpleNamespace(
        get_keyring=lambda: backend,
        set_password=backend.set_password,
        get_password=backend.get_password,
        delete_password=backend.delete_password,
    )
    ok, why = setup.backend_works(module, platform="linux")
    setup.register_windows_backend_standin(None)

    assert ok is False
    assert "RuntimeError" in why


def test_probe_delete_failure_is_not_reported_as_clean(monkeypatch):
    """
    Stage 7: if the canary cannot be removed, the probe must FAIL. Claiming a
    clean probe while a canary may remain stored is the dishonesty this
    requirement removes.
    """
    setup.register_windows_backend_standin(RecordingBackend)
    backend = RecordingBackend(fail_delete=True)
    module = types.SimpleNamespace(
        get_keyring=lambda: backend,
        set_password=backend.set_password,
        get_password=backend.get_password,
        delete_password=backend.delete_password,
    )
    ok, why = setup.backend_works(module, platform="linux")
    setup.register_windows_backend_standin(None)

    assert ok is False, "a probe that could not clean up must not report success"
    assert "could not be" in why.lower()
    assert SECRET not in why
    # and it really did leave something behind - the message is telling the truth
    assert any(k[1].startswith(setup.PROBE_USER) for k in backend.store), \
        "test precondition: the canary should still be stored"


def test_probe_canary_never_appears_in_the_message(recording_backend):
    backend, module = recording_backend
    ok, why = setup.backend_works(module, platform="linux")
    assert ok is True
    written = [p for (s, u), p in backend.store.items()]
    assert written == []
    assert why == ""


def test_repeated_probe_invocations_leave_no_residue(recording_backend):
    backend, module = recording_backend
    for _ in range(5):
        ok, why = setup.backend_works(module, platform="linux")
        assert ok is True, why
    assert backend.store == {}


# ---------------------------------------------------------------------------
# STAGE 6a - IMAP exception redaction
# ---------------------------------------------------------------------------
class FakeIMAP:
    """
    Minimal IMAP4_SSL stand-in with lifecycle recording.

    ``fail_at`` selects which operation raises, so cleanup can be asserted on
    every failure path rather than only on the happy one.
    """

    instances = []

    def __init__(self, fail_at=None, raise_text=""):
        self.fail_at = fail_at
        self.raise_text = raise_text
        self.logged_out = False
        self.closed = False
        type(self).instances.append(self)

    def _maybe_fail(self, step):
        if self.fail_at == step:
            raise RuntimeError(self.raise_text or (step + " failed"))

    def login(self, user, password):
        self._maybe_fail("login")

    def select(self, mailbox="inbox"):
        self._maybe_fail("select")
        return "OK", [b"1"]

    def search(self, charset, criteria):
        self._maybe_fail("search")
        return "OK", [b"1 2 3"]

    def fetch(self, mid, spec):
        self._maybe_fail("fetch")
        return "OK", [(b"1", b"From: a@b.co\r\nSubject: hi\r\n\r\nbody")]

    def logout(self):
        self.logged_out = True
        self._maybe_fail("logout")
        return "BYE"

    def close(self):
        self.closed = True


@pytest.fixture
def imap(monkeypatch):
    FakeIMAP.instances = []
    holder = {}

    def factory(host, port):
        instance = holder["next"]()
        return instance

    imap_module = types.SimpleNamespace(IMAP4_SSL=factory)
    monkeypatch.setitem(sys.modules, "imaplib", imap_module)
    monkeypatch.setattr(comms_agent, "get_email_credentials",
                        lambda: ("me@example.com", SECRET, "keyring"))
    return holder


def _use(holder, **kwargs):
    holder["next"] = lambda: FakeIMAP(**kwargs)
    return holder


@pytest.mark.parametrize("leak_template", [
    "AUTH failed for user=me@example.com pw=fakeapppass12345",
    "AUTH failed pw=fake appp ass1 2345",
    "authentication failed: fakeapppass12345",
    "connection reset while sending fakeapppass12345",
])
def test_imap_exceptions_never_contain_the_password(imap, leak_template):
    """
    Stage 6a: every exception returned to the caller is redacted.

    The templates cover the shapes an underlying library may produce: the value
    bare, the value in Google's spaced display form, and both wrapped in
    authentication/connection error text.
    """
    _use(imap, fail_at="login", raise_text=leak_template)
    out = comms_agent.read_email({"n": 1})

    assert "fakeapppass12345" not in out, f"password leaked: {out}"
    assert "fake appp ass1 2345" not in out, f"spaced password leaked: {out}"
    assert "Read email fail" in out or "setup" in out.lower()


def test_imap_successful_read_returns_subjects(imap):
    _use(imap)
    out = comms_agent.read_email({"n": 1})
    assert "Inbox ke latest" in out


@pytest.mark.parametrize("fail_at", ["login", "select", "search", "fetch"])
def test_imap_connection_is_closed_on_every_failure_path(imap, fail_at):
    """
    Stage 6b: the connection closes on success AND on every failure path.
    """
    _use(imap, fail_at=fail_at)
    comms_agent.read_email({"n": 1})

    instance = FakeIMAP.instances[-1]
    assert instance.logged_out or instance.closed, (
        f"the IMAP connection was left open after a {fail_at} failure")


def test_imap_connection_is_closed_on_success(imap):
    _use(imap)
    comms_agent.read_email({"n": 1})
    assert FakeIMAP.instances[-1].logged_out is True


def test_imap_logout_failure_still_falls_back_to_close(imap):
    """If logout() itself fails, close() is attempted so nothing leaks."""
    _use(imap, fail_at="logout")
    comms_agent.read_email({"n": 1})
    instance = FakeIMAP.instances[-1]
    assert instance.logged_out is True
    assert instance.closed is True, "a failed logout must fall back to close()"


def test_imap_early_return_still_closes(imap):
    """The 'search returned not-OK' path returns early - it must still close."""
    _use(imap)

    class NotOkIMAP(FakeIMAP):
        def search(self, charset, criteria):
            return "NO", [b""]

    imap["next"] = lambda: NotOkIMAP()
    out = comms_agent.read_email({"n": 1})

    assert out == "Inbox read fail."
    assert FakeIMAP.instances[-1].logged_out is True


# ---------------------------------------------------------------------------
# STAGE 9 - documentation must match the real CLI
# ---------------------------------------------------------------------------
def test_readme_documents_only_flags_that_exist():
    """
    Every `python setup_gmail_keyring.py --flag` in the README must be a real
    flag, and the README must not advertise a comms_agent.py CLI that does not
    exist.
    """
    import re
    readme = (ROOT / "README.md").read_text(encoding="utf-8")

    documented = set(re.findall(r"python setup_gmail_keyring\.py\s+(--[a-z-]+)",
                                readme))
    parser_flags = set(re.findall(r'"(--[a-z-]+)"',
                                  (ROOT / "setup_gmail_keyring.py").read_text(
                                      encoding="utf-8")))

    assert documented, "the README documents no setup commands at all"
    unknown = documented - parser_flags
    assert unknown == set(), f"README documents flags that do not exist: {unknown}"


def test_readme_does_not_advertise_a_comms_agent_test_auth_command():
    """
    `python comms_agent.py` has no argparse at all; documenting `--test-auth`
    against it would send users to a command that does not work.
    """
    readme = (ROOT / "README.md").read_text(encoding="utf-8")

    # A warning that names the invalid command is fine; an instruction to run
    # it is not. Only occurrences inside an explicit "not supported" note are
    # acceptable.
    for line in readme.splitlines():
        if "comms_agent.py --" not in line:
            continue
        assert ("not** a supported command" in line
                or "not a supported command" in line), (
            f"the README advertises a comms_agent.py flag: {line!r}")

    # comms_agent.py legitimately *mentions* --test-auth, but only inside the
    # hint text that tells the user to run the setup script. It must never
    # parse that flag itself.
    source = (ROOT / "comms_agent.py").read_text(encoding="utf-8")
    assert "argparse" not in source, (
        "comms_agent.py must not grow a command-line parser")
    assert "__main__" in source            # its debug block still exists
    main_block = source[source.index('if __name__ == "__main__":'):]
    assert "--test-auth" not in main_block, (
        "the comms_agent.py entry point must not handle --test-auth")
    # and every mention is inside the setup-script instruction
    for line in source.splitlines():
        if "--test-auth" in line:
            assert "setup_gmail_keyring.py" in line, (
                f"a --test-auth mention does not point at the setup script: {line!r}")


def test_readme_explains_the_single_setup_path():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    lowered = readme.lower()
    # The concepts Stage 9 requires the documentation to carry.
    for phrase in ("one setup path", "hidden", "credential manager",
                   "environment", "ignored", "replacing a credential",
                   "--check", "--test-auth"):
        assert phrase in lowered, f"README does not explain: {phrase}"


def test_example_config_matches_production_behaviour():
    """
    comms_config.example.json must not advertise anything the code does not do:
    the address is read, the password is not.
    """
    example = json.loads((ROOT / "comms_config.example.json").read_text(
        encoding="utf-8"))
    assert example["app_password"] == "", "the example must not carry a password"
    assert "never read from here" in example["_comment"].lower()
    # The production reader really ignores that key.
    source = (ROOT / "comms_agent.py").read_text(encoding="utf-8")
    assert '_legacy_plaintext_present' in source


# ---------------------------------------------------------------------------
# Coverage added after mutation testing exposed three weak spots
# ---------------------------------------------------------------------------
def test_pin_backend_refuses_an_impostor_on_its_own():
    """
    Stage 4 / finding from mutation testing M2.

    ``pin_backend()`` has its own Windows type check, and so does
    ``backend_is_acceptable()``. Removing either one alone is not detected,
    because the other still refuses. That is a genuinely redundant pair - but it
    means neither control has a test that isolates it.

    This test isolates the PIN: it asserts that pin_backend() itself refuses an
    impostor, so deleting the pin's check fails here even though the transaction
    as a whole would still be safe.
    """
    Evil = type("WinVaultKeyring", (), {"__module__": "evil_backends"})
    store, reason = setup.pin_backend(
        types.SimpleNamespace(get_keyring=lambda: Evil()), platform="win32")

    assert store is None, "the pin accepted an impostor backend"
    assert "WinVaultKeyring" in reason


def test_pin_backend_refuses_a_spoofed_module_on_its_own():
    """Same isolation for the spoofed-``__module__`` impostor."""
    Spoofed = type("WinVaultKeyring", (), {"__module__": "keyring.backends.Windows"})
    store, reason = setup.pin_backend(
        types.SimpleNamespace(get_keyring=lambda: Spoofed()), platform="win32")
    assert store is None, "the pin accepted a class with a spoofed __module__"


def test_probe_detects_a_silently_ignored_delete():
    """
    Stage 7 / finding from mutation testing M7.

    The earlier test used a delete that RAISES, which a separate
    `delete_raised` branch also catches - so removing the residue check went
    unnoticed. This backend accepts the delete call, returns normally, and
    simply does not remove anything: the only way to notice is to read the entry
    back. That is exactly what the residue check is for, and this test fails if
    the check is removed.
    """
    class SilentDeleteBackend(RecordingBackend):
        """Deletion is accepted and ignored - no exception, no effect."""

        def delete_password(self, service, username):
            self.calls.append(("delete", service, username))
            return None           # pretends to succeed, deletes nothing

    SilentDeleteBackend.__module__ = "keyring.backends.Windows"
    SilentDeleteBackend.__name__ = "WinVaultKeyring"
    setup.register_windows_backend_standin(SilentDeleteBackend)
    backend = SilentDeleteBackend()
    module = types.SimpleNamespace(
        get_keyring=lambda: backend,
        set_password=backend.set_password,
        get_password=backend.get_password,
        delete_password=backend.delete_password,
    )
    ok, why = setup.backend_works(module, platform="linux")
    setup.register_windows_backend_standin(None)

    assert ok is False, "a probe whose cleanup silently failed must not pass"
    assert "could not be removed" in why.lower()
    # It really did leave the canary behind.
    assert any(k[1].startswith(setup.PROBE_USER) for k in backend.store)


# ===========================================================================
# BATCH C - F3: bounded cross-process locking
#
# These exercise the lock logic through controlled mocks. They are NOT proof
# that Windows process exclusion works - only a real two-process run on
# Windows can show that (see the manual checklist in the report).
# ===========================================================================
def test_f3_lock_acquisition_is_bounded_not_indefinite(monkeypatch, tmp_path):
    """
    The old code called flock(LOCK_EX) with no timeout. A holder that died or
    was descheduled blocked every other NOVA process forever. Acquisition must
    give up after a bounded wait and say so.
    """
    lock_path = str(tmp_path / "cfg.json.lock")

    def never_locks(handle):
        return False

    monkeypatch.setattr(comms_agent, "_try_lock_handle", never_locks)
    started = time.monotonic()
    handle, error = comms_agent._acquire_config_lock(lock_path, timeout=0.15,
                                                    interval=0.01)
    elapsed = time.monotonic() - started

    assert handle is None, "a lock that never becomes available was reported held"
    assert "could not be acquired within" in error
    assert elapsed < 2.0, f"acquisition was not bounded (took {elapsed:.2f}s)"


def test_f3_strict_lock_fails_closed_on_timeout(monkeypatch, tmp_path):
    """A strict caller must raise, never proceed without the lock."""
    target = tmp_path / "comms_config.json"
    monkeypatch.setattr(comms_agent, "_try_lock_handle", lambda h: False)
    monkeypatch.setattr(comms_agent, "LOCK_TIMEOUT", 0.05)
    monkeypatch.setattr(comms_agent, "LOCK_RETRY_INTERVAL", 0.01)

    with pytest.raises(comms_agent.ConfigLockTimeout):
        with comms_agent._config_lock(str(target), strict=True):
            pytest.fail("the body must not run without the required lock")


def test_f3_non_strict_lock_preserves_best_effort_behaviour(monkeypatch,
                                                           tmp_path):
    """Unrelated callers keep working when the lock cannot be taken."""
    target = tmp_path / "comms_config.json"
    monkeypatch.setattr(comms_agent, "_try_lock_handle", lambda h: False)
    monkeypatch.setattr(comms_agent, "LOCK_TIMEOUT", 0.05)
    monkeypatch.setattr(comms_agent, "LOCK_RETRY_INTERVAL", 0.01)

    ran = []
    with comms_agent._config_lock(str(target)):
        ran.append(True)
    assert ran == [True], "the default (non-strict) lock stopped blocking writes"


def test_f3_lock_is_released_on_success(monkeypatch, tmp_path):
    """Every successful acquisition is released."""
    target = tmp_path / "comms_config.json"
    released = []
    monkeypatch.setattr(comms_agent, "_try_lock_handle", lambda h: True)
    monkeypatch.setattr(comms_agent, "_unlock_handle",
                        lambda h: released.append(h))

    with comms_agent._config_lock(str(target), strict=True):
        pass
    assert released, "the lock was never released"


def test_f3_lock_is_released_when_the_body_raises(monkeypatch, tmp_path):
    """An exception inside the critical section must still release the lock."""
    target = tmp_path / "comms_config.json"
    released = []
    monkeypatch.setattr(comms_agent, "_try_lock_handle", lambda h: True)
    monkeypatch.setattr(comms_agent, "_unlock_handle",
                        lambda h: released.append(h))

    with pytest.raises(ValueError):
        with comms_agent._config_lock(str(target), strict=True):
            raise ValueError("boom")
    assert released, "the lock leaked when the body raised"


def test_f3_recovers_after_a_timeout(monkeypatch, tmp_path):
    """After a timeout the lock can still be taken once contention clears."""
    target = tmp_path / "comms_config.json"
    state = {"available": False}
    monkeypatch.setattr(comms_agent, "_try_lock_handle",
                        lambda h: state["available"])
    monkeypatch.setattr(comms_agent, "LOCK_TIMEOUT", 0.05)
    monkeypatch.setattr(comms_agent, "LOCK_RETRY_INTERVAL", 0.01)

    with pytest.raises(comms_agent.ConfigLockTimeout):
        with comms_agent._config_lock(str(target), strict=True):
            pass

    state["available"] = True
    ran = []
    with comms_agent._config_lock(str(target), strict=True):
        ran.append(True)
    assert ran == [True], "the lock stayed unusable after contention cleared"


def test_f3_same_thread_reentrancy_still_works(monkeypatch, tmp_path):
    """
    _apply_config holds the lock and calls _save_json, which takes it again.
    Re-entry must not deadlock and must not re-acquire a second descriptor.
    """
    target = tmp_path / "comms_config.json"
    acquisitions = []
    monkeypatch.setattr(comms_agent, "_try_lock_handle",
                        lambda h: acquisitions.append(h) or True)

    with comms_agent._config_lock(str(target), strict=True):
        with comms_agent._config_lock(str(target), strict=True):
            pass
    assert len(acquisitions) == 1, (
        f"nested lock re-acquired {len(acquisitions)} times; it must be skipped")


def test_f3_windows_path_uses_msvcrt(monkeypatch, tmp_path):
    """
    With no fcntl (Windows), the lock must go through msvcrt.locking rather
    than silently doing nothing. Mocked: this proves the branch is taken, not
    that Windows actually excludes another process.
    """
    calls = []

    class FakeMsvcrt:
        LK_NBLCK = 2
        LK_UNLCK = 0

        @staticmethod
        def locking(fd, mode, length):
            calls.append(mode)

    monkeypatch.setattr(comms_agent, "_fcntl", None)
    monkeypatch.setattr(comms_agent, "_msvcrt", FakeMsvcrt)

    lock_file = tmp_path / "cfg.lock"
    lock_file.write_text("\0", encoding="utf-8")
    with open(lock_file, "r+") as handle:
        assert comms_agent._try_lock_handle(handle) is True
        comms_agent._unlock_handle(handle)
    assert calls == [FakeMsvcrt.LK_NBLCK, FakeMsvcrt.LK_UNLCK], (
        f"the Windows lock path did not use msvcrt.locking: {calls}")


def test_f3_msvcrt_contention_is_retried_then_times_out(monkeypatch, tmp_path):
    """msvcrt raising (lock held elsewhere) is retried, then bounded out."""
    lock_path = str(tmp_path / "cfg.json.lock")
    attempts = []

    class BusyMsvcrt:
        LK_NBLCK = 2
        LK_UNLCK = 0

        @staticmethod
        def locking(fd, mode, length):
            attempts.append(mode)
            raise OSError("errno 13: the process cannot access the file")

    monkeypatch.setattr(comms_agent, "_fcntl", None)
    monkeypatch.setattr(comms_agent, "_msvcrt", BusyMsvcrt)
    handle, error = comms_agent._acquire_config_lock(lock_path, timeout=0.12,
                                                    interval=0.01)
    assert handle is None
    assert len(attempts) > 1, "contention was not retried"
    assert "could not be acquired within" in error


def test_f3_gmail_write_fails_closed_when_lock_unavailable(monkeypatch,
                                                          tmp_path):
    """A Gmail config write must not proceed without the required lock."""
    config = tmp_path / "comms_config.json"
    config.write_text('{"gmail": "old@x.com"}', encoding="utf-8")
    before = config.read_bytes()
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(config))
    monkeypatch.setattr(comms_agent, "_try_lock_handle", lambda h: False)
    monkeypatch.setattr(comms_agent, "LOCK_TIMEOUT", 0.05)
    monkeypatch.setattr(comms_agent, "LOCK_RETRY_INTERVAL", 0.01)

    setup = pytest.importorskip("setup_gmail_keyring")
    facts = {"write_config": True, "config_path": str(config),
             "fingerprint": setup._fingerprint(str(config)),
             "config": json.loads(config.read_text(encoding="utf-8")),
             "address_source": "config"}
    with pytest.raises(comms_agent.ConfigLockTimeout):
        setup._apply_config(facts, "boss@gmail.com")
    assert config.read_bytes() == before, "the config was written without a lock"
