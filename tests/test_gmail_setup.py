"""
setup_gmail_keyring.py - credential setup for the OS keyring.

The Windows Credential Manager cannot be reached from this environment, so a
fake keyring module is installed in sys.modules. Everything else is real: the
prompt handling, validation, storage call shape, NOVA's own lookup path,
config-file writes and the SMTP test (which must never send a message).

The single most important assertion in this file: the password never appears in
stdout/stderr, in any file, or in an exception message.
"""
import builtins
import json
import os
import pathlib
import sys
import types

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import comms_agent
import setup_gmail_keyring as setup

# Per-test credential-store isolation: every test in this module gets a fresh
# in-memory backend, so no credential (or failure mode) can leak between tests
# and no test can reach a real OS credential store. See tests/keyring_isolation.py.
sys.path.insert(0, str(ROOT / "tests"))
from keyring_isolation import isolate_credential_store  # noqa: E402,F401  (autouse)

SECRET = "fakeapppass12345"          # 16 chars, App Password shaped (obviously fake)
SECRET_SPACED = "fake appp ass1 2345"


@pytest.fixture(autouse=True)
def isolated_gmail_config(monkeypatch, tmp_path):
    """Never let an implicit setup path reach the developer's config.

    setup_gmail_keyring resolves its default dynamically from comms_agent;
    individual tests may still override CONFIG_PATH or pass config_path.
    """
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(tmp_path / "comms_config.json"))


def test_implicit_setup_config_is_isolated(tmp_path):
    assert pathlib.Path(comms_agent.CONFIG_PATH) == tmp_path / "comms_config.json"
    assert setup.comms_agent is comms_agent

#: Explicit generic (non-Windows) platform for the backend-behaviour tests.
#:
#: ``store_credentials()`` defaults ``platform`` to the REAL ``sys.platform``,
#: which made these tests host-dependent: on a native Windows host the
#: "only the genuine WinVaultKeyring is accepted" rule fired FIRST, so the run
#: aborted before the behaviour under test was ever reached and the assertions
#: (which pin the message of a later stage) failed.
#:
#: These tests are about the generic backend contract - probe, write, read-back
#: and rollback - not about Credential Manager selection. Pinning the platform
#: removes the host dependency and keeps the test meaningful on every OS.
#:
#: The Windows rule is NOT bypassed overall: it is exercised deliberately with
#: ``platform="win32"`` by ``test_backend_acceptable_windows_rejects_non_winvault_leaf``,
#: ``test_windows_backend_rule_*`` and the pin-isolation tests here, plus
#: ``test_pin_backend_refuses_*`` in ``test_gmail_hardening.py``.
GENERIC_PLATFORM = "linux"


# ---------------------------------------------------------------------------
# fake keyring backend (real set/get/delete semantics, in memory)
# ---------------------------------------------------------------------------
class FakeKeyringModule(types.SimpleNamespace):
    def __init__(self):
        super().__init__()
        self.store = {}
        self.fail_writes = False
        self.lose_writes = False

    # keyring API -------------------------------------------------------
    def set_password(self, service, username, password):
        if self.fail_writes:
            raise RuntimeError("backend unavailable")
        if not self.lose_writes:
            self.store[(service, username)] = password

    def get_password(self, service, username):
        return self.store.get((service, username))

    def delete_password(self, service, username):
        self.store.pop((service, username), None)

    def get_keyring(self):
        # Phase 1B / Stage 3: the returned object's type is judged by exact
        # identity against the registered reference class. F4: it also carries
        # the storage API (a real backend always does) and shares THIS module's
        # store AND failure flags, so module-level and pinned access observe
        # exactly the same backend behaviour.
        return _ReferenceBackend(self.store, module=self)


def _ReferenceBackend(store=None, module=None):
    """An instance of the Windows reference class used by these tests."""
    cls = setup._windows_reference_class()
    if cls is None:                      # pragma: no cover - fixture guarantees it
        raise AssertionError("no Windows reference class registered")
    try:
        backend = cls(store) if store is not None else cls()
    except TypeError:                    # a registered stand-in without a store
        backend = cls()
    if module is not None:
        # Delegate storage to the module fake so `fail_writes`/`lose_writes`
        # still describe the backend the transaction actually talks to.
        backend.set_password = module.__class__.set_password.__get__(
            module, type(module))
        backend.get_password = module.__class__.get_password.__get__(
            module, type(module))
        backend.delete_password = module.__class__.delete_password.__get__(
            module, type(module))
    return backend


@pytest.fixture(autouse=True)
def windows_reference(monkeypatch):
    """
    Install the stand-in that stands in for the genuine WinVaultKeyring class.

    On Linux the real ``keyring.backends.Windows`` module cannot be imported, so
    the policy compares against this registered class instead. This is NOT a
    relaxation: it is the same ``type(x) is reference`` test, with the reference
    supplied explicitly instead of imported. Anything whose type is not exactly
    this class is still refused.

    ``autouse`` because every test that exercises storage now goes through the
    pin, and the pin on a Windows-shaped backend needs a reference to compare
    with.
    """
    registered = setup.register_windows_backend_standin(WinVaultKeyring)
    yield registered
    setup.register_windows_backend_standin(None)


@pytest.fixture
def fake_keyring(monkeypatch):
    module = FakeKeyringModule()
    monkeypatch.setitem(sys.modules, "keyring", module)
    monkeypatch.setattr(setup, "_keyring", lambda: module)
    return module


@pytest.fixture
def clean_env(monkeypatch):
    for key in comms_agent.ENV_EMAIL_KEYS + comms_agent.ENV_PASSWORD_KEYS:
        monkeypatch.delenv(key, raising=False)


# ---------------------------------------------------------------------------
# 1. exact identifiers
# ---------------------------------------------------------------------------
def test_service_name_is_the_one_nova_reads():
    assert setup.SERVICE == comms_agent.KEYRING_SERVICE == "nova-assistant"


def test_stores_under_exact_service_and_account(fake_keyring, clean_env):
    ok, msg = setup.store_credentials("boss@gmail.com", SECRET,
                                      keyring_module=fake_keyring)
    assert ok, msg
    assert (comms_agent.KEYRING_SERVICE, "boss@gmail.com") in fake_keyring.store
    assert fake_keyring.store[("nova-assistant", "boss@gmail.com")] == SECRET


def test_spaces_are_stripped_before_storing(fake_keyring, clean_env):
    cleaned, error = setup.validate_password(SECRET_SPACED)
    assert error == ""
    assert cleaned == SECRET
    ok, _ = setup.store_credentials("boss@gmail.com", cleaned,
                                    keyring_module=fake_keyring)
    assert ok
    assert fake_keyring.store[("nova-assistant", "boss@gmail.com")] == SECRET


def test_probe_entry_is_removed(fake_keyring, clean_env):
    setup.store_credentials("boss@gmail.com", SECRET, keyring_module=fake_keyring)
    assert (comms_agent.KEYRING_SERVICE, setup.PROBE_USER) not in fake_keyring.store


# ---------------------------------------------------------------------------
# 2. validation refuses wrong secrets early
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("bad", [
    "short",                        # too short
    "abcdefghijklmnopq",            # 17
    "my real account password!",    # symbols / not an App Password
    "",
])
def test_invalid_password_rejected(bad, fake_keyring, clean_env):
    cleaned, error = setup.validate_password(bad)
    assert cleaned == ""
    assert error


@pytest.mark.parametrize("bad", ["", "not-an-email", "a@b", "@b.com",
                                 "boss@gmail", "bo ss@gmail.com"])
def test_invalid_email_rejected(bad):
    assert setup.validate_email(bad) is None


def test_real_looking_addresses_accepted():
    for good in ("boss@gmail.com", "pappu.yadav+tag@gmail.com",
                 "Pappu210089@GMAIL.COM"):
        assert setup.validate_email(good) == good


# ---------------------------------------------------------------------------
# 3. the password never leaves memory
# ---------------------------------------------------------------------------
def test_password_never_appears_in_output(fake_keyring, clean_env, capsys,
                                          monkeypatch):
    code = setup.main(["--email", "boss@gmail.com"],
                      ask_secret=lambda _prompt: SECRET_SPACED)
    captured = capsys.readouterr()
    combined = captured.out + captured.err
    assert code == 0
    for variant in (SECRET, SECRET_SPACED, SECRET[::-1]):
        assert variant not in combined
    assert "hidden" in combined.lower()


def test_password_never_written_to_any_file(fake_keyring, clean_env,
                                            monkeypatch, tmp_path):
    monkeypatch.setattr(comms_agent, "CONFIG_PATH",
                        str(tmp_path / "comms_config.json"))
    code = setup.main(["--email", "boss@gmail.com"],
                      ask_secret=lambda _p: SECRET)
    assert code == 0
    for path in tmp_path.rglob("*"):
        if path.is_file():
            text = path.read_text(encoding="utf-8", errors="ignore")
            assert SECRET not in text, path
            assert SECRET_SPACED not in text, path


def test_config_receives_the_address_but_not_the_password(fake_keyring,
                                                          clean_env,
                                                          monkeypatch,
                                                          tmp_path):
    config = tmp_path / "comms_config.json"
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(config))
    assert setup.main(["--email", "boss@gmail.com"],
                      ask_secret=lambda _p: SECRET) == 0
    data = json.loads(config.read_text(encoding="utf-8"))
    assert data["gmail"] == "boss@gmail.com"
    assert "app_password" not in data
    assert SECRET not in config.read_text(encoding="utf-8")


def test_env_variables_are_never_modified(fake_keyring, clean_env, monkeypatch):
    before = dict(**{k: v for k, v in __import__("os").environ.items()})
    setup.main(["--email", "boss@gmail.com"], ask_secret=lambda _p: SECRET)
    after = dict(**__import__("os").environ)
    assert set(after) - set(before) == set()
    assert not any(SECRET in str(v) for v in after.values())


# ---------------------------------------------------------------------------
# 4. NOVA's own code path retrieves it
# ---------------------------------------------------------------------------
def test_nova_retrieves_the_credential(fake_keyring, clean_env, monkeypatch,
                                       tmp_path):
    monkeypatch.setattr(comms_agent, "CONFIG_PATH",
                        str(tmp_path / "comms_config.json"))
    assert setup.main(["--email", "boss@gmail.com"],
                      ask_secret=lambda _p: SECRET) == 0
    email, password, source = comms_agent.get_email_credentials()
    assert email == "boss@gmail.com"
    assert source == "keyring"
    assert password == SECRET


def test_check_mode_reports_without_disclosing(fake_keyring, clean_env,
                                               monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(comms_agent, "CONFIG_PATH",
                        str(tmp_path / "comms_config.json"))
    setup.main(["--email", "boss@gmail.com"], ask_secret=lambda _p: SECRET)
    capsys.readouterr()
    code = setup.main(["--check"])
    out = capsys.readouterr().out
    assert code == 0
    assert "keyring" in out
    assert SECRET not in out


def test_check_mode_fails_when_only_env_is_configured(fake_keyring, clean_env,
                                                      monkeypatch, capsys):
    """A leftover NOVA_GMAIL_APP_PASSWORD makes the credential source 'env'."""
    monkeypatch.setenv("NOVA_GMAIL_ADDRESS", "boss@gmail.com")
    monkeypatch.setenv("NOVA_GMAIL_APP_PASSWORD", "environment-onlynopass1")
    code = setup.main(["--check"])
    out = capsys.readouterr().out
    assert code == 1
    assert "not" in out and "keyring" in out


def test_lookup_is_case_insensitive(fake_keyring, clean_env, monkeypatch,
                                    tmp_path):
    """setup_email() stores lower-case; an env var may use mixed case."""
    monkeypatch.setattr(comms_agent, "CONFIG_PATH",
                        str(tmp_path / "comms_config.json"))
    fake_keyring.store[("nova-assistant", "boss@gmail.com")] = SECRET
    monkeypatch.setenv("NOVA_GMAIL_ADDRESS", "Boss@Gmail.com")
    email, password, source = comms_agent.get_email_credentials()
    assert source == "keyring"
    assert password == SECRET


# ---------------------------------------------------------------------------
# 5. failure modes never fall back to plaintext
# ---------------------------------------------------------------------------
def test_unusable_backend_does_not_write_the_password(fake_keyring, clean_env,
                                                      monkeypatch, tmp_path):
    config = tmp_path / "comms_config.json"
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(config))
    fake_keyring.fail_writes = True
    ok, msg = setup.store_credentials("boss@gmail.com", SECRET,
                                      keyring_module=fake_keyring)
    assert ok is False
    assert "not usable" in msg
    assert not config.exists() or SECRET not in config.read_text(encoding="utf-8")


def test_backend_that_discards_writes_is_detected(fake_keyring, clean_env):
    fake_keyring.lose_writes = True
    ok, msg = setup.store_credentials("boss@gmail.com", SECRET,
                                      keyring_module=fake_keyring)
    assert ok is False
    assert "did not return what it stored" in msg


def test_missing_keyring_package_is_reported(clean_env, monkeypatch):
    """
    ``keyring_module=None`` means "resolve the package yourself", so this only
    reports a missing dependency when the import really fails. CI installs a
    keyring (the test double), so passing None used to reach a WORKING store
    and the test failed - the simulation has to make the import fail.

    ``_keyring()`` is the single seam production uses to import the package,
    so patching it to return None is the exact dependency-absent condition,
    without touching sys.modules or the installed package.
    """
    monkeypatch.setattr(setup, "_keyring", lambda: None)
    ok, msg = setup.store_credentials("boss@gmail.com", SECRET,
                                      keyring_module=None)
    assert ok is False
    assert "keyring" in msg


# ---------------------------------------------------------------------------
# 6. SMTP test authenticates and never sends
# ---------------------------------------------------------------------------
class FakeSMTP:
    instances = []

    def __init__(self, host, port, timeout=None):
        self.host, self.port = host, port
        self.logins = []
        self.sent = []
        FakeSMTP.instances.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def login(self, user, password):
        self.logins.append((user, password))

    def sendmail(self, *a, **k):          # must never be called
        self.sent.append((a, k))

    def send_message(self, *a, **k):      # must never be called
        self.sent.append((a, k))


@pytest.fixture
def fake_smtp():
    FakeSMTP.instances = []
    module = types.SimpleNamespace(SMTP_SSL=FakeSMTP)
    return module


def test_test_auth_logs_in_and_sends_nothing(fake_smtp):
    ok, msg = setup.test_smtp_login("boss@gmail.com", SECRET,
                                    smtp_module=fake_smtp)
    assert ok, msg
    assert "no email was sent" in msg.lower()
    instance = FakeSMTP.instances[-1]
    assert instance.logins == [("boss@gmail.com", SECRET)]
    assert instance.sent == []
    assert (instance.host, instance.port) == ("smtp.gmail.com", 465)


def test_test_auth_never_sends_even_on_auth_failure(fake_smtp):
    """
    STAGE 1 / ISSUE B.

    The previous version of this test asserted over
    ``Rejecting.__mro__[0].__dict__.get("_instances", [])`` - a key that never
    exists - so it iterated an empty list and could never fail. This version
    asserts against the actual connection instance created by the call.
    """
    class Rejecting(FakeSMTP):
        def login(self, user, password):
            # record the attempt BEFORE raising, so the test can prove the
            # login path was reached (not merely that an exception surfaced)
            self.logins.append((user, password))
            raise type("SMTPAuthenticationError", (Exception,), {})()

    fake_smtp.SMTP_SSL = Rejecting
    ok, msg = setup.test_smtp_login("boss@gmail.com", SECRET,
                                    smtp_module=fake_smtp)

    # 1. the connection was really created and the login really attempted
    assert len(FakeSMTP.instances) == 1, "SMTP connection was not created"
    instance = FakeSMTP.instances[-1]
    assert instance.logins == [("boss@gmail.com", SECRET)], \
        "login was not attempted with the resolved credentials"

    # 2. authentication failed and the failure was reported, not hidden
    assert ok is False
    assert "rejected" in msg.lower()

    # 3. nothing was sent - asserted on the REAL instance
    assert instance.sent == [], "an email-sending call was made"


def test_auth_failure_message_never_contains_the_password(fake_smtp):
    class LeakySMTP(FakeSMTP):
        def login(self, user, password):
            raise OSError("login failed for " + password)

    fake_smtp.SMTP_SSL = LeakySMTP
    ok, msg = setup.test_smtp_login("boss@gmail.com", SECRET,
                                    smtp_module=fake_smtp)
    assert ok is False
    assert SECRET not in msg
    assert "[redacted]" in msg


def test_test_auth_uses_nova_resolved_credentials(fake_keyring, clean_env,
                                                  monkeypatch, tmp_path,
                                                  fake_smtp):
    monkeypatch.setattr(comms_agent, "CONFIG_PATH",
                        str(tmp_path / "comms_config.json"))
    setup.main(["--email", "boss@gmail.com"], ask_secret=lambda _p: SECRET)
    ok, msg = setup.test_smtp_login(smtp_module=fake_smtp)
    assert ok, msg
    assert FakeSMTP.instances[-1].logins == [("boss@gmail.com", SECRET)]
    assert FakeSMTP.instances[-1].sent == []


# ---------------------------------------------------------------------------
# 7. existing configuration is preserved
# ---------------------------------------------------------------------------
def test_existing_config_keys_survive(fake_keyring, clean_env, monkeypatch,
                                      tmp_path):
    config = tmp_path / "comms_config.json"
    config.write_text(json.dumps({"wa_call_names": ["Pinkesh"],
                                  "calendar_notes": "keep me"}),
                      encoding="utf-8")
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(config))
    assert setup.main(["--email", "boss@gmail.com"],
                      ask_secret=lambda _p: SECRET) == 0
    data = json.loads(config.read_text(encoding="utf-8"))
    assert data["wa_call_names"] == ["Pinkesh"]
    assert data["calendar_notes"] == "keep me"
    assert data["gmail"] == "boss@gmail.com"


def test_plaintext_password_is_kept_unless_purge_is_requested(
        fake_keyring, clean_env, monkeypatch, tmp_path):
    config = tmp_path / "comms_config.json"
    config.write_text(json.dumps({"gmail": "boss@gmail.com",
                                  "app_password": "fakeoldplaintext1"}) + "\n",
                      encoding="utf-8")
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(config))
    ok, msg = setup.store_credentials("boss@gmail.com", SECRET,
                                      keyring_module=fake_keyring)
    assert ok
    assert "WARNING" in msg
    assert json.loads(config.read_text(encoding="utf-8"))["app_password"] == \
        "fakeoldplaintext1"


def test_purge_plaintext_is_opt_in(fake_keyring, clean_env, monkeypatch,
                                   tmp_path):
    config = tmp_path / "comms_config.json"
    config.write_text(json.dumps({"gmail": "boss@gmail.com",
                                  "app_password": "fakeoldplaintext1"}),
                      encoding="utf-8")
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(config))
    ok, msg = setup.store_credentials("boss@gmail.com", SECRET,
                                      keyring_module=fake_keyring,
                                      purge_plaintext=True)
    assert ok
    data = json.loads(config.read_text(encoding="utf-8"))
    assert "app_password" not in data
    assert data["gmail"] == "boss@gmail.com"
    assert "Removed the stale plaintext" in msg


def test_no_config_mode_leaves_file_untouched(fake_keyring, clean_env,
                                              monkeypatch, tmp_path):
    """--no-config with the address already in the file: no write, success."""
    config = tmp_path / "comms_config.json"
    config.write_text('{"gmail": "boss@gmail.com"}', encoding="utf-8")
    before = config.read_text(encoding="utf-8")
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(config))
    ok, msg = setup.store_credentials("boss@gmail.com", SECRET,
                                      keyring_module=fake_keyring,
                                      write_config=False)
    assert ok, msg
    assert config.read_text(encoding="utf-8") == before


def test_no_config_mode_aborts_when_address_would_be_unreachable(
        fake_keyring, clean_env, monkeypatch, tmp_path):
    """--no-config + a different address in the file = orphan. Refuse."""
    config = tmp_path / "comms_config.json"
    config.write_text('{"gmail": "old@gmail.com"}', encoding="utf-8")
    before = config.read_text(encoding="utf-8")
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(config))
    ok, msg = setup.store_credentials("boss@gmail.com", SECRET,
                                      keyring_module=fake_keyring,
                                      write_config=False)
    assert ok is False
    assert fake_keyring.store == {}
    assert config.read_text(encoding="utf-8") == before
    assert "NOVA_GMAIL_ADDRESS" in msg


# ===========================================================================
# Phase 1B regression tests - one block per audited defect
# ===========================================================================
CORRUPT_CONFIG = (
    '{"wa_call_names": ["Pinkesh"], "calendar_notes": "keep me", '
    '"gmail": "old@example.com"'          # truncated: no closing brace
)


# ---------------------------------------------------------------------------
# HIGH-1: a corrupt config must never be truncated / lose unrelated keys
# ---------------------------------------------------------------------------
def test_high1_corrupt_config_aborts_before_storing(fake_keyring, clean_env,
                                                    monkeypatch, tmp_path):
    """
    Phase 1B Issue 2: with no env address, a malformed config means NOVA can
    never read the address back, so the setup must abort BEFORE writing -
    otherwise the result is an orphaned keyring credential.
    """
    config = tmp_path / "comms_config.json"
    config.write_text(CORRUPT_CONFIG, encoding="utf-8")
    before = config.read_bytes()
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(config))

    ok, msg = setup.store_credentials("boss@gmail.com", SECRET,
                                      keyring_module=fake_keyring)

    assert ok is False, "a partial setup must never report success"
    assert config.read_bytes() == before, "corrupt config was overwritten"
    assert fake_keyring.store == {}, "no credential may be left behind"
    assert "Nothing was stored" in msg
    assert "wa_call_names" in config.read_text(encoding="utf-8")


def test_high1_corrupt_config_purge_still_aborts(fake_keyring, clean_env,
                                                 monkeypatch, tmp_path):
    """--purge-plaintext must not become a way around the pre-flight check."""
    config = tmp_path / "comms_config.json"
    config.write_text(CORRUPT_CONFIG, encoding="utf-8")
    before = config.read_bytes()
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(config))

    ok, msg = setup.store_credentials("boss@gmail.com", SECRET,
                                      keyring_module=fake_keyring,
                                      purge_plaintext=True)
    assert ok is False
    assert config.read_bytes() == before, "purge truncated a corrupt config"
    assert fake_keyring.store == {}
    assert "Nothing was stored" in msg


def test_high1_corrupt_config_is_untouched_byte_for_byte(fake_keyring,
                                                         clean_env,
                                                         monkeypatch,
                                                         tmp_path):
    """Even the mtime/content of a malformed file must be preserved exactly."""
    config = tmp_path / "comms_config.json"
    raw = b'{"wa_call_names": ["Pinkesh"],\r\n "gmail": "old@example.com"'
    config.write_bytes(raw)
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(config))
    setup.store_credentials("boss@gmail.com", SECRET, keyring_module=fake_keyring)
    assert config.read_bytes() == raw


def test_high1_strict_load_raises_but_lenient_does_not(tmp_path):
    config = tmp_path / "comms_config.json"
    config.write_text(CORRUPT_CONFIG, encoding="utf-8")
    with pytest.raises(comms_agent.ConfigUnreadable):
        comms_agent._load_json(str(config), strict=True)
    assert comms_agent._load_json(str(config)) == {}


def test_high1_strict_load_allows_a_missing_file(tmp_path):
    missing = tmp_path / "nope.json"
    assert comms_agent._load_json(str(missing), strict=True) == {}


def test_high1_setup_email_also_refuses_to_truncate(fake_keyring, clean_env,
                                                    monkeypatch, tmp_path):
    """
    comms_agent.setup_email() must never truncate a config it cannot parse.

    Phase 1B / Finding 2A: the previous behaviour stored the credential and left
    the corrupt file alone, which produced an orphan (a password in the store
    whose address NOVA cannot read) plus a success message. Delegation to
    store_credentials() makes this a genuine pre-flight abort: the file is
    untouched AND nothing is written to the credential store.
    """
    config = tmp_path / "comms_config.json"
    config.write_text(CORRUPT_CONFIG, encoding="utf-8")
    before = config.read_bytes()
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(config))

    reply = comms_agent.setup_email({"email": "boss@gmail.com",
                                     "app_password": SECRET})

    # 1. the file is byte-for-byte untouched
    assert config.read_bytes() == before
    # 2. no orphan credential was created
    assert fake_keyring.store == {}, "an orphan credential was stored"
    # 3. the user is told it failed, and how to fix it
    assert "nahi hua" in reply.lower()
    assert "parse" in reply.lower() or "fix" in reply.lower() or "move" in reply.lower()
    assert "setup_gmail_keyring.py" in reply        # actionable
    # 4. the secret never appears
    assert SECRET not in reply


def test_high1_valid_config_is_still_written(fake_keyring, clean_env,
                                             monkeypatch, tmp_path):
    """Guard against over-correcting: a healthy file must still be updated."""
    config = tmp_path / "comms_config.json"
    config.write_text(json.dumps({"wa_call_names": ["Pinkesh"]}), encoding="utf-8")
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(config))
    ok, _ = setup.store_credentials("boss@gmail.com", SECRET,
                                    keyring_module=fake_keyring)
    assert ok
    data = json.loads(config.read_text(encoding="utf-8"))
    assert data["wa_call_names"] == ["Pinkesh"]
    assert data["gmail"] == "boss@gmail.com"


# ---------------------------------------------------------------------------
# MEDIUM-1: case-insensitive lookup in BOTH directions
# ---------------------------------------------------------------------------
def test_medium1_write_uses_canonical_account(fake_keyring, clean_env,
                                              monkeypatch, tmp_path):
    monkeypatch.setattr(comms_agent, "CONFIG_PATH",
                        str(tmp_path / "comms_config.json"))
    ok, _ = setup.store_credentials("Boss@Gmail.com", SECRET,
                                    keyring_module=fake_keyring)
    assert ok
    assert ("nova-assistant", "boss@gmail.com") in fake_keyring.store
    assert ("nova-assistant", "Boss@Gmail.com") not in fake_keyring.store


def test_medium1_lookup_tolerates_caller_casing(fake_keyring, clean_env):
    """Canonical storage means the caller's casing no longer matters."""
    fake_keyring.store[("nova-assistant", "boss@gmail.com")] = SECRET
    for supplied in ("Boss@Gmail.com", "BOSS@GMAIL.COM", "boss@gmail.com",
                     "  Boss@Gmail.com  "):
        assert comms_agent._keyring_get(supplied) == SECRET, supplied


def test_medium1_legacy_exact_case_entry_is_still_found(fake_keyring, clean_env):
    """Entries written by older builds (address as typed) stay readable when
    the caller supplies the same casing - the exact-form fallback."""
    fake_keyring.store[("nova-assistant", "Boss@Gmail.com")] = SECRET
    assert comms_agent._keyring_get("Boss@Gmail.com") == SECRET


def test_medium1_legacy_mixed_case_entry_is_migrated_by_resaving(
        fake_keyring, clean_env, monkeypatch, tmp_path):
    """
    keyring has no portable case-insensitive query, so an entry written by an
    older build under "Boss@Gmail.com" cannot be found from a lower-case
    address. Re-running the setup script rewrites it canonically; this test
    pins that migration path (and documents the limitation).
    """
    monkeypatch.setattr(comms_agent, "CONFIG_PATH",
                        str(tmp_path / "comms_config.json"))
    fake_keyring.store[("nova-assistant", "Boss@Gmail.com")] = SECRET
    monkeypatch.setenv("NOVA_GMAIL_ADDRESS", "boss@gmail.com")

    # 1. legacy entry is not reachable from a differently-cased address
    _e, password, source = comms_agent.get_email_credentials()
    assert (source, password) == ("missing", "")

    # 2. re-saving through the setup script stores the canonical account
    ok, _ = setup.store_credentials("boss@gmail.com", SECRET,
                                    keyring_module=fake_keyring)
    assert ok
    assert ("nova-assistant", "boss@gmail.com") in fake_keyring.store

    # 3. now NOVA finds it from any casing
    for supplied in ("boss@gmail.com", "Boss@Gmail.com", "BOSS@GMAIL.COM"):
        monkeypatch.setenv("NOVA_GMAIL_ADDRESS", supplied)
        _e, password, source = comms_agent.get_email_credentials()
        assert (source, password) == ("keyring", SECRET), supplied


def test_medium1_config_stores_canonical_address(fake_keyring, clean_env,
                                                 monkeypatch, tmp_path):
    config = tmp_path / "comms_config.json"
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(config))
    setup.store_credentials("Boss@Gmail.com", SECRET,
                            keyring_module=fake_keyring)
    assert json.loads(config.read_text(encoding="utf-8"))["gmail"] == "boss@gmail.com"


# ---------------------------------------------------------------------------
# MEDIUM-2: unsafe backends are refused, not silently accepted
# ---------------------------------------------------------------------------
class PlaintextKeyring:
    """Real shipped name: keyrings.alt.file.PlaintextKeyring."""


PlaintextKeyring.__module__ = "keyrings.alt.file"


class FailKeyring:
    """Real shipped name: keyring.backends.fail.Keyring."""


FailKeyring.__name__ = "Keyring"
FailKeyring.__module__ = "keyring.backends.fail"


class NullKeyring:
    """Real shipped name: keyring.backends.null.Keyring."""


NullKeyring.__name__ = "Keyring"
NullKeyring.__module__ = "keyring.backends.null"


class WinVaultKeyring:
    """
    Stand-in for keyring.backends.Windows.

    F4: it carries the real storage API over an in-memory dict, because every
    genuine keyring backend does. Instances may share a dict with the fake
    module around them so a test can inspect one ``store``.
    """

    _shared_store = None

    def __init__(self, store=None):
        if store is None:
            # A class-level dict keeps every instance in one place, matching a
            # real credential store where all handles see the same entries.
            store = WinVaultKeyring._shared_store
            if store is None:
                store = WinVaultKeyring._shared_store = {}
        self.store = store

    def set_password(self, service, username, password):
        self.store[(service, username)] = password

    def get_password(self, service, username):
        return self.store.get((service, username))

    def delete_password(self, service, username):
        self.store.pop((service, username), None)


WinVaultKeyring.__module__ = "keyring.backends.Windows"


class BackendWith(FakeKeyringModule):
    """Fake keyring module whose get_keyring() returns a given class instance."""

    def __init__(self, backend_cls=WinVaultKeyring):
        super().__init__()
        self._backend_cls = backend_cls

    def get_keyring(self):
        return self._backend_cls()


def PlaintextBackend():
    return BackendWith(PlaintextKeyring)


def FailBackend():
    return BackendWith(FailKeyring)


def NullBackend():
    return BackendWith(NullKeyring)


@pytest.mark.parametrize("backend_factory,expected", [
    pytest.param(PlaintextBackend, "plaintext", id="keyrings.alt-plaintext"),
    pytest.param(FailBackend, "unsafe backend", id="fail-backend"),
    pytest.param(NullBackend, "unsafe backend", id="null-backend"),
])
def test_medium2_unsafe_backends_are_refused(backend_factory, expected, clean_env):
    backend = backend_factory()
    ok, why = setup.backend_works(backend)
    assert ok is False
    assert expected in why.lower()


def test_medium2_unsafe_backend_stores_nothing(clean_env, monkeypatch, tmp_path):
    backend = PlaintextBackend()
    config = tmp_path / "comms_config.json"
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(config))
    ok, msg = setup.store_credentials("boss@gmail.com", SECRET,
                                      keyring_module=backend)
    assert ok is False
    assert backend.store == {}, "the plaintext backend received the password"
    assert not config.exists()


def test_medium2_cli_exits_when_backend_is_plaintext(clean_env, monkeypatch,
                                                     capsys):
    backend = PlaintextBackend()
    monkeypatch.setattr(setup, "_keyring", lambda: backend)
    code = setup.main(["--email", "boss@gmail.com"],
                      ask_secret=lambda _p: pytest.fail("prompted for password"))
    assert code == 1
    assert "not usable" in (capsys.readouterr().err + capsys.readouterr().out)


def test_medium2_safe_backend_still_works(clean_env):
    backend = BackendWith(WinVaultKeyring)
    ok, why = setup.backend_works(backend)
    assert ok is True, why
    assert setup.backend_is_unsafe("keyring.backends.Windows.WinVaultKeyring") is False
    assert setup.backend_is_native(backend) in (True, False)  # platform dependent


def test_medium2_identity_string_is_module_qualified(clean_env):
    backend = BackendWith(WinVaultKeyring)
    assert setup.backend_identity(backend).startswith("keyring.backends.Windows")
    assert setup.backend_name(backend).endswith("WinVaultKeyring")


# ---------------------------------------------------------------------------
# LOW-1: the probe entry is removed even when a step raises
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("identity", [
    "keyring.backends.fail.Keyring",
    "keyring.backends.null.Keyring",
    "keyrings.alt.file.PlaintextKeyring",
    "keyrings.alt.file.EncryptedKeyring",
])
def test_medium2_real_shipped_backend_names_are_unsafe(identity, clean_env):
    """
    Regression: the identifiers keyring actually ships are
    keyring.backends.fail.Keyring / .null.Keyring - not "FailKeyring". An
    earlier marker list silently classified both as safe.
    """
    assert setup.backend_is_unsafe(identity) is True


@pytest.mark.parametrize("identity", [
    "keyring.backends.Windows.WinVaultKeyring",
    "keyring.backends.SecretService.Keyring",
    "keyring.backends.macOS.Keyring",
    "keyring.backends.kwallet.DBusKeyring",
])
def test_medium2_real_native_backends_are_not_flagged(identity, clean_env):
    """No over-blocking: real OS credential stores must still be accepted."""
    assert setup.backend_is_unsafe(identity) is False


def test_low1_probe_entry_removed_on_success(fake_keyring, clean_env):
    setup.backend_works(fake_keyring)
    assert (comms_agent.KEYRING_SERVICE, setup.PROBE_USER) not in fake_keyring.store


def test_low1_probe_entry_removed_when_read_raises(clean_env):
    class ReadFails(FakeKeyringModule):
        def get_password(self, service, username):
            raise RuntimeError("backend died")

    backend = ReadFails()
    ok, _ = setup.backend_works(backend)
    assert ok is False
    assert (comms_agent.KEYRING_SERVICE, setup.PROBE_USER) not in backend.store


# ---------------------------------------------------------------------------
# MEDIUM-3 / Issue 1: a legacy plaintext value is ignored, never used, and
# mentioned once (without the value) so the user knows how to migrate.
# ---------------------------------------------------------------------------
def test_medium3_plaintext_value_is_ignored_and_warned_once(clean_env,
                                                            monkeypatch,
                                                            tmp_path, capsys):
    config = tmp_path / "comms_config.json"
    config.write_text(json.dumps({"gmail": "boss@gmail.com",
                                  "app_password": SECRET}), encoding="utf-8")
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(config))
    comms_agent._reset_plaintext_warning()

    email, password, source = comms_agent.get_email_credentials()
    assert email == "boss@gmail.com"        # address is not a secret
    assert (source, password) == ("missing", ""), \
        "a plaintext config value must never authenticate"

    comms_agent.get_email_credentials()          # second call
    captured = capsys.readouterr()
    combined = captured.out + captured.err
    assert combined.count("SECURITY") == 1, "warning must fire exactly once"
    assert SECRET not in combined
    assert "IGNORES" in combined
    assert "setup_gmail_keyring.py" in combined


def test_medium3_legacy_key_is_never_deleted(clean_env, monkeypatch, tmp_path):
    """Requirement: do not automatically delete an existing legacy field."""
    config = tmp_path / "comms_config.json"
    config.write_text(json.dumps({"gmail": "boss@gmail.com",
                                  "app_password": SECRET}), encoding="utf-8")
    before = config.read_bytes()
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(config))
    for _ in range(3):
        comms_agent.get_email_credentials()
    assert config.read_bytes() == before


def test_medium3_no_warning_when_keyring_is_used(fake_keyring, clean_env,
                                                 monkeypatch, tmp_path, capsys):
    config = tmp_path / "comms_config.json"
    config.write_text(json.dumps({"gmail": "boss@gmail.com"}), encoding="utf-8")
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(config))
    fake_keyring.store[("nova-assistant", "boss@gmail.com")] = SECRET
    comms_agent._reset_plaintext_warning()

    _e, _p, source = comms_agent.get_email_credentials()
    assert source == "keyring"
    assert "SECURITY" not in capsys.readouterr().out


# ---------------------------------------------------------------------------
# LOW-2: --test-auth refuses to pass when the source is not the keyring
# ---------------------------------------------------------------------------
def test_low2_test_auth_fails_when_source_is_config(clean_env, monkeypatch,
                                                    tmp_path, fake_smtp,
                                                    capsys):
    config = tmp_path / "comms_config.json"
    config.write_text(json.dumps({"gmail": "boss@gmail.com",
                                  "app_password": SECRET}), encoding="utf-8")
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(config))
    comms_agent._reset_plaintext_warning()
    backend = FakeKeyringModule()
    monkeypatch.setattr(setup, "_keyring", lambda: backend)

    code = setup.main(["--test-auth"])
    out = capsys.readouterr()
    assert code == 1
    combined = (out.out + out.err).lower()
    assert "credential store" in combined or "os store" in combined
    assert SECRET not in (out.out + out.err)


def test_low2_test_auth_proceeds_when_source_is_keyring(fake_keyring,
                                                        clean_env, monkeypatch,
                                                        tmp_path, fake_smtp):
    config = tmp_path / "comms_config.json"
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(config))
    setup.store_credentials("boss@gmail.com", SECRET, keyring_module=fake_keyring)
    monkeypatch.setattr(setup, "smtplib", fake_smtp)
    ok, msg = setup.test_smtp_login(smtp_module=fake_smtp)
    assert ok, msg
    assert FakeSMTP.instances[-1].sent == []


# ===========================================================================
# Phase 1B - final corrections
#   Issue 1: the production plaintext Gmail fallback is GONE
#   Issue 2: corrupt-config handling is transactional
#   Backend: recursive chainer inspection + Windows-only acceptance
# ===========================================================================
LEGACY_KEY = "fakeoldplaintext1"


# ---------------------------------------------------------------------------
# Issue 1 - `config` can never be returned as a credential source
# ---------------------------------------------------------------------------
def test_issue1_config_source_is_not_even_a_known_source(clean_env):
    """The source tuple itself documents the removal."""
    assert "config" not in comms_agent.CREDENTIAL_SOURCES
    assert comms_agent.CREDENTIAL_SOURCES == ("env", "keyring", "missing")


@pytest.mark.parametrize("with_address", [True, False])
def test_issue1_plaintext_config_never_yields_a_password(
        with_address, clean_env, monkeypatch, tmp_path, capsys):
    """
    Regression for the exact defect: app_password in the file used to come
    back with source == "config". Now it is ignored - no matter whether the
    address is in the file or in the environment.
    """
    config = tmp_path / "comms_config.json"
    payload = {"app_password": LEGACY_KEY}
    if with_address:
        payload["gmail"] = "boss@gmail.com"
    config.write_text(json.dumps(payload), encoding="utf-8")
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(config))
    if not with_address:
        monkeypatch.setenv("NOVA_GMAIL_ADDRESS", "boss@gmail.com")
    comms_agent._reset_plaintext_warning()

    email, password, source = comms_agent.get_email_credentials()

    assert source in comms_agent.CREDENTIAL_SOURCES
    assert source != "config"
    assert password == ""
    assert email == "boss@gmail.com"
    out = capsys.readouterr()
    assert LEGACY_KEY not in (out.out + out.err)


def test_issue1_no_keyring_package_at_all_is_safe(clean_env, monkeypatch,
                                                  tmp_path, capsys):
    """No keyring installed, legacy value present -> no password, no echo."""
    config = tmp_path / "comms_config.json"
    config.write_text(json.dumps({"gmail": "boss@gmail.com",
                                  "app_password": LEGACY_KEY}), encoding="utf-8")
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(config))
    monkeypatch.setattr(comms_agent, "_keyring_module", lambda: None)
    comms_agent._reset_plaintext_warning()

    _e, password, source = comms_agent.get_email_credentials()
    assert (password, source) == ("", "missing")
    assert LEGACY_KEY not in capsys.readouterr().err


def test_issue1_send_email_never_attempts_login_from_config(
        clean_env, monkeypatch, tmp_path):
    """
    Even with a plaintext password present, SMTP must not be contacted: there
    is nothing to log in with.
    """
    config = tmp_path / "comms_config.json"
    config.write_text(json.dumps({"gmail": "boss@gmail.com",
                                  "app_password": LEGACY_KEY}), encoding="utf-8")
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(config))
    comms_agent._reset_plaintext_warning()

    class BoomSMTP:
        def SMTP_SSL(self, *a, **k):
            raise AssertionError("SMTP must not be contacted")

    import smtplib
    monkeypatch.setattr(smtplib, "SMTP_SSL", BoomSMTP().SMTP_SSL)

    reply = comms_agent.send_email({"to": "a@b.co", "body": "hi"})
    assert "secure setup" in reply.lower()
    assert LEGACY_KEY not in reply


def test_issue1_env_support_is_retained_and_documented(clean_env, monkeypatch):
    """
    Requirement 7: environment support is kept on purpose. It bypasses the
    store, so the README must document it and the setup script must refuse to
    treat it as proof of the credential store.
    """
    monkeypatch.setenv("NOVA_GMAIL_ADDRESS", "env@example.com")
    monkeypatch.setenv("NOVA_GMAIL_APP_PASSWORD", SECRET)
    _e, password, source = comms_agent.get_email_credentials()
    assert (source, password) == ("env", SECRET)

    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "NOVA_GMAIL_APP_PASSWORD" in readme
    assert "ignored" in readme.lower()

    ok, msg = setup.verify_with_nova()
    assert ok is False
    assert "environment" in msg.lower()


def test_issue1_setup_email_fails_safely_and_writes_nothing(
        clean_env, monkeypatch, tmp_path):
    """Requirement 4 + 5: no store -> fail, no file write, actionable text."""
    config = tmp_path / "comms_config.json"
    config.write_text("{}", encoding="utf-8")
    before = config.read_bytes()
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(config))
    monkeypatch.setattr(comms_agent, "_keyring_module", lambda: None)

    reply = comms_agent.setup_email({"email": "boss@gmail.com",
                                     "app_password": SECRET})

    # Refusal wording comes from the authoritative writer now; the substance is
    # unchanged and asserted below.
    assert "nahi hua" in reply.lower() or "not installed" in reply.lower()
    assert "setup_gmail_keyring.py" in reply
    assert config.read_bytes() == before, "nothing may be written"
    assert SECRET not in reply
    assert SECRET.replace(" ", "") not in reply


def test_issue1_setup_email_does_not_delete_an_existing_legacy_key(
        fake_keyring, clean_env, monkeypatch, tmp_path):
    """Requirement 3: an existing legacy field is preserved, not removed."""
    config = tmp_path / "comms_config.json"
    config.write_text(json.dumps({"gmail": "boss@gmail.com",
                                  "app_password": LEGACY_KEY}), encoding="utf-8")
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(config))

    comms_agent.setup_email({"email": "boss@gmail.com", "app_password": SECRET})

    data = json.loads(config.read_text(encoding="utf-8"))
    assert data["app_password"] == LEGACY_KEY
    assert data["gmail"] == "boss@gmail.com"


# ---------------------------------------------------------------------------
# Issue 2 - a malformed config never creates an orphaned credential
# ---------------------------------------------------------------------------
def test_issue2_malformed_config_leaves_no_orphan(fake_keyring, clean_env,
                                                  monkeypatch, tmp_path):
    config = tmp_path / "comms_config.json"
    config.write_text(CORRUPT_CONFIG, encoding="utf-8")
    before = config.read_bytes()
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(config))

    ok, msg = setup.store_credentials("boss@gmail.com", SECRET,
                                      keyring_module=fake_keyring)

    assert ok is False
    assert fake_keyring.store == {}, "orphaned credential created"
    assert config.read_bytes() == before
    # and NOVA indeed cannot see the address, which is why this must abort
    assert comms_agent.get_email_credentials()[2] == "missing"
    assert "Nothing was stored" in msg


def test_issue2_env_address_is_a_documented_escape_hatch(
        fake_keyring, clean_env, monkeypatch, tmp_path):
    """
    Requirement 3: when a valid environment configuration already supplies the
    address, setup may finish and the malformed file stays byte-for-byte.
    """
    config = tmp_path / "comms_config.json"
    config.write_text(CORRUPT_CONFIG, encoding="utf-8")
    before = config.read_bytes()
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(config))
    monkeypatch.setenv("NOVA_GMAIL_ADDRESS", "boss@gmail.com")

    ok, msg = setup.store_credentials("boss@gmail.com", SECRET,
                                      keyring_module=fake_keyring)

    assert ok is True, msg
    assert fake_keyring.store[("nova-assistant", "boss@gmail.com")] == SECRET
    assert config.read_bytes() == before, "corrupt config must not be touched"
    assert "address from env" in msg
    # the credential is reachable, so it is NOT an orphan
    assert comms_agent.get_email_credentials()[:1] == ("boss@gmail.com",)


def test_issue2_rollback_restores_a_previous_credential(
        fake_keyring, clean_env, monkeypatch, tmp_path):
    """
    Requirement 5: a failure AFTER the write must roll back to the old value,
    not to nothing.
    """
    config = tmp_path / "comms_config.json"
    config.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(config))
    fake_keyring.store[("nova-assistant", "boss@gmail.com")] = "oldsecretvalue"

    # make the final verification fail
    monkeypatch.setattr(comms_agent, "get_email_credentials",
                        lambda: ("boss@gmail.com", "", "missing"))

    ok, msg = setup.store_credentials("boss@gmail.com", SECRET,
                                      keyring_module=fake_keyring)

    assert ok is False
    assert fake_keyring.store[("nova-assistant", "boss@gmail.com")] == \
        "oldsecretvalue", "old credential was not restored"
    assert "rolled back" in msg


def test_issue2_rollback_deletes_a_new_entry_when_verification_fails(
        fake_keyring, clean_env, monkeypatch, tmp_path):
    """Requirement 5: nothing existed before -> nothing may remain."""
    config = tmp_path / "comms_config.json"
    config.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(config))
    monkeypatch.setattr(comms_agent, "get_email_credentials",
                        lambda: ("boss@gmail.com", "", "missing"))

    ok, _msg = setup.store_credentials("boss@gmail.com", SECRET,
                                       keyring_module=fake_keyring)

    assert ok is False
    assert fake_keyring.store == {}


def test_issue2_config_write_failure_rolls_back_the_credential(
        fake_keyring, clean_env, monkeypatch, tmp_path):
    """Requirement 5 via the other late failure: the address cannot be saved."""
    config = tmp_path / "comms_config.json"
    config.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(config))
    monkeypatch.setattr(comms_agent, "_save_json", lambda *a, **k: False)

    ok, msg = setup.store_credentials("boss@gmail.com", SECRET,
                                      keyring_module=fake_keyring)

    assert ok is False
    assert fake_keyring.store == {}, "credential survived a failed setup"
    assert "rolled back" in msg
    assert "successful" in msg.lower()


def test_issue2_partial_setup_never_reports_success(fake_keyring, clean_env,
                                                    monkeypatch, tmp_path):
    """Requirement 6: the success message is only produced by a full run."""
    config = tmp_path / "comms_config.json"
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(config))
    ok, msg = setup.store_credentials("boss@gmail.com", SECRET,
                                      keyring_module=fake_keyring)
    assert ok is True
    assert "App Password stored" in msg
    assert "account name saved" in msg

    # now the failing variant must not contain any success wording
    config.write_text(CORRUPT_CONFIG, encoding="utf-8")
    ok2, msg2 = setup.store_credentials("boss@gmail.com", SECRET,
                                        keyring_module=fake_keyring)
    assert ok2 is False
    assert "App Password stored" not in msg2


# ---------------------------------------------------------------------------
# Backend acceptance matrix
# ---------------------------------------------------------------------------
class SecretServiceKeyring:
    """Non-Windows native store - must be refused on Windows."""


SecretServiceKeyring.__module__ = "keyring.backends.SecretService"


class ChainerBackend:
    """keyring.backends.chainer.ChainerBackend forwards to its children."""

    __module__ = "keyring.backends.chainer"

    def __init__(self, backends):
        self.backends = list(backends)


def _module_returning(backend):
    class _M:
        @staticmethod
        def get_keyring():
            return backend
    return _M()


@pytest.mark.parametrize("identity", [
    "keyring.backends.Windows.WinVaultKeyring",
])
def test_backend_windows_accepts_winvault(identity):
    """
    Stage 3: the genuine class is accepted - and it is accepted because of its
    TYPE, not that string. The identity argument is now only the label.
    """
    assert setup.backend_allowed(identity, platform="win32",
                                 backend=WinVaultKeyring()) is True


@pytest.mark.parametrize("identity", [
    "keyrings.alt.file.PlaintextKeyring",
    "keyrings.alt.file.EncryptedKeyring",
    "keyring.backends.null.Keyring",
    "keyring.backends.fail.Keyring",
    "keyring.backends.SecretService.Keyring",
    "keyring.backends.macOS.Keyring",
    "keyring.backends.kwallet.DBusKeyring",
    "",
    "something.unidentifiable",
])
def test_backend_windows_rejects_everything_else(identity):
    """On Windows ONLY WinVaultKeyring is accepted."""
    assert setup.backend_allowed(identity, platform="win32") is False


@pytest.mark.parametrize("identity", [
    "keyrings.alt.file.PlaintextKeyring",
    "keyring.backends.null.Keyring",
    "keyring.backends.fail.Keyring",
])
def test_backend_unsafe_is_rejected_on_every_platform(identity):
    for platform in ("win32", "linux", "darwin"):
        assert setup.backend_allowed(identity, platform=platform) is False


def test_backend_chain_is_inspected_recursively(clean_env):
    """A chainer hiding plaintext among good children must be refused."""
    chain = ChainerBackend([PlaintextKeyring(), WinVaultKeyring()])
    ok, reason = setup.backend_is_acceptable(_module_returning(chain),
                                             platform="win32")
    assert ok is False
    assert "plaintext" in reason.lower()

    identities = setup.backend_chain_identities(_module_returning(chain))
    assert any("PlaintextKeyring" in i for i in identities)
    assert any("WinVaultKeyring" in i for i in identities)


def test_backend_chain_accepts_a_pure_winvault_chain(clean_env):
    chain = ChainerBackend([WinVaultKeyring()])
    ok, reason = setup.backend_is_acceptable(_module_returning(chain),
                                             platform="win32")
    assert ok is True, reason


def test_backend_nested_chainer_is_inspected(clean_env):
    nested = ChainerBackend([ChainerBackend([PlaintextKeyring()])])
    ok, _ = setup.backend_is_acceptable(_module_returning(nested),
                                        platform="linux")
    assert ok is False


def test_backend_empty_chainer_is_refused(clean_env):
    ok, reason = setup.backend_is_acceptable(
        _module_returning(ChainerBackend([])), platform="linux")
    assert ok is False
    assert "no usable child" in reason


def test_backend_cycle_does_not_hang(clean_env):
    loop = ChainerBackend([])
    loop.backends = [loop]
    ok, _ = setup.backend_is_acceptable(_module_returning(loop), platform="linux")
    assert ok is False            # no leaves at all


def test_backend_identity_is_checked_before_any_write(clean_env):
    """
    STAGE 8 - the corrected replacement for the vacuous original.

    The original subclassed the plaintext fixture, which reset ``__module__`` to
    the test module, so the identity gate no longer recognised it. The call then
    failed for an unrelated reason (the fake module had no ``set_password``) and
    the "no writes happened" assertion passed - with the gate deleted. Verified:
    the old test still passed with ``backend_works()``'s gate removed.

    This version cannot pass by accident:

    * the backend's identity is genuinely rejected by the policy AND it exposes
      a COMPLETE keyring API, so nothing can fail for a missing method,
    * every storage call is recorded, so "no probe and no credential write" is
      asserted against real state (a refused backend must see nothing at all),
    * the exact refusal reason is asserted, so removing the gate fails the test.
    """
    class RecordingPlaintext:
        """Real plaintext identity, complete API, every call recorded."""

        __module__ = "keyrings.alt.file"
        __name__ = "PlaintextKeyring"

        def __init__(self):
            self.calls = []

        def set_password(self, service, username, password):
            self.calls.append(("set", service, username))

        def get_password(self, service, username):
            self.calls.append(("get", service, username))
            return None

        def delete_password(self, service, username):
            self.calls.append(("delete", service, username))

    backend = RecordingPlaintext()
    assert setup.backend_is_unsafe(setup._identity_of(backend)) is True, \
        "precondition: this identity must be one the policy rejects"

    ok, msg = setup.store_credentials("boss@gmail.com", SECRET,
                                      keyring_module=_module_returning(backend))

    assert ok is False
    # The reason names the actual control that fired, not an incidental error.
    assert "plaintext" in msg.lower()
    assert "not usable" in msg.lower() or "refusing" in msg.lower()
    # Nothing was touched: no probe, no credential write, no read.
    assert backend.calls == [], f"a refused backend was touched: {backend.calls}"
    assert SECRET not in msg


def test_spoofed_winvault_like_backend_is_rejected(clean_env):
    """
    STAGE 8 negative test, paired with STAGE 3.

    ``evil_backends.WinVaultKeyring`` - the exact impostor that the old
    substring rule accepted - must now be refused, and must never receive the
    credential or produce a success message naming it.
    """
    EvilWinVault = type("WinVaultKeyring", (), {
        "__module__": "evil_backends",
        "set_password": lambda self, s, u, p: self.store.__setitem__((s, u), p),
        "get_password": lambda self, s, u: self.store.get((s, u)),
        "delete_password": lambda self, s, u: self.store.pop((s, u), None),
    })
    backend = EvilWinVault()
    backend.store = {}

    ok, why = setup.backend_is_acceptable(_module_returning(backend),
                                          platform="win32")
    assert ok is False, "an impostor module must not satisfy the Windows gate"
    assert "WinVaultKeyring" in why          # the message names what it saw

    ok, msg = setup.store_credentials("boss@gmail.com", SECRET,
                                      keyring_module=_module_returning(backend),
                                      platform="win32")
    assert ok is False
    assert backend.store == {}, "the impostor received the credential"
    assert "stored in" not in msg.lower(), "a failure must not read like success"
    assert SECRET not in msg


def test_windows_rejects_a_spoofed_module_attribute(clean_env):
    """
    STAGE 3/8: ``__module__`` is attacker-writable, so it can never grant trust.

    This class claims the genuine module *and* the genuine class name, and is
    still refused, because the check is ``type(x) is <genuine class>``.
    """
    Spoofed = type("WinVaultKeyring", (), {"__module__": "keyring.backends.Windows"})
    spoofed = Spoofed()
    assert setup._identity_of(spoofed) == "keyring.backends.Windows.WinVaultKeyring"
    assert setup.windows_backend_is_trusted(spoofed) is False, \
        "a spoofed __module__ must not satisfy the Windows trust check"


def test_windows_rejects_right_module_wrong_class(clean_env):
    """Correct module, wrong class - refused (it is not the genuine class)."""
    Wrong = type("WinVaultKeyring2", (), {"__module__": "keyring.backends.Windows"})
    assert setup.windows_backend_is_trusted(Wrong()) is False


def test_windows_accepts_only_the_exact_genuine_type(clean_env):
    """Positive control for the three refusals above."""
    assert setup.windows_backend_is_trusted(WinVaultKeyring()) is True

    class Sub(WinVaultKeyring):
        pass

    assert setup.windows_backend_is_trusted(Sub()) is False, \
        "a subclass is a different type and must not inherit trust"
def test_backend_windows_cli_refuses_non_winvault(monkeypatch, clean_env,
                                                  tmp_path, capsys):
    """End-to-end: the CLI refuses a SecretService backend under win32."""
    config = tmp_path / "comms_config.json"
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(config))
    backend = _module_returning(SecretServiceKeyring())
    monkeypatch.setattr(setup, "_keyring", lambda: backend)
    monkeypatch.setattr(setup.sys, "platform", "win32")

    code = setup.main(["--email", "boss@gmail.com"],
                      ask_secret=lambda _p: SECRET)
    out = capsys.readouterr()
    assert code == 1
    assert "not usable" in (out.out + out.err).lower()
    assert not config.exists() or "app_password" not in config.read_text()


def test_backend_acceptable_windows_rejects_non_winvault_leaf(clean_env):
    """
    The gate that store_credentials() actually calls. backend_allowed() has a
    Windows branch too, but this is the enforcement point - mutation-tested:
    deleting the win32 check in backend_is_acceptable() must fail this test.
    """
    ok, reason = setup.backend_is_acceptable(
        _module_returning(SecretServiceKeyring()), platform="win32")
    assert ok is False
    assert "WinVaultKeyring" in reason

    ok2, reason2 = setup.backend_is_acceptable(
        _module_returning(WinVaultKeyring()), platform="win32")
    assert ok2 is True, reason2


def test_store_credentials_on_windows_refuses_a_non_winvault_backend(
        clean_env, monkeypatch, tmp_path):
    """
    The Windows rule end-to-end, not just at the gate.

    ``backend_is_acceptable()`` is pinned above, but the tests that exercise the
    generic transaction deliberately pin ``GENERIC_PLATFORM``. This one is the
    counterpart: it drives the REAL entry point with ``platform="win32"`` and an
    otherwise fully working backend, and proves the write is refused and that
    nothing reaches the store.

    The fake here would happily accept a password, so the only thing that can
    stop it is the Windows identity rule - if that rule were deleted, this test
    would observe a stored secret and fail.
    """
    config = tmp_path / "comms_config.json"
    config.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(config))

    class WorkingSecretService:
        """
        A *fully working* non-Windows backend.

        Unlike ``SecretServiceKeyring`` above this one really stores, so
        ``store == {}`` afterwards proves the write was refused rather than
        merely being a no-op.
        """

        def __init__(self):
            self.store = {}

        def set_password(self, service, username, password):
            self.store[(service, username)] = password

        def get_password(self, service, username):
            return self.store.get((service, username))

        def delete_password(self, service, username):
            self.store.pop((service, username), None)

    WorkingSecretService.__module__ = "keyring.backends.SecretService"
    live = WorkingSecretService()

    ok, msg = setup.store_credentials("boss@gmail.com", SECRET,
                                      keyring_module=_module_returning(live),
                                      platform="win32")

    assert ok is False, "a non-WinVault backend must be refused on Windows"
    assert "WinVaultKeyring" in msg
    assert SECRET not in msg
    assert live.store == {}, (
        "a refused Windows backend must never receive the password")
    assert config.read_text(encoding="utf-8") == "{}", (
        "a refused store must not touch the config file")


# ===========================================================================
# STAGE 1 / ISSUE A - CLI-level regression: --test-auth must refuse a
# credential that came from the ENVIRONMENT, not the OS credential store.
#
# The previous coverage ran verify_with_nova() directly, which is a unit test of
# the helper. This drives the real main() entry point with the real argparse
# flow, the real backend gate and the real SMTP call site, and asserts on the
# *absence of any SMTP connection* rather than on a message string.
# ===========================================================================
class RecordingSMTP:
    """
    Fake SMTP that records every lifecycle event.

    ``sendmail`` / ``send_message`` / ``send_message_and_receive`` are all
    recorded so a test can prove no sending function is reachable.
    """

    instances = []

    def __init__(self, host=None, port=None, timeout=None):
        self.host, self.port, self.timeout = host, port, timeout
        self.logins = []
        self.sent = []
        self.closed = False
        RecordingSMTP.instances.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.closed = True
        return False

    def login(self, user, password):
        self.logins.append((user, password))

    def sendmail(self, *a, **k):
        self.sent.append(("sendmail", a))

    def send_message(self, *a, **k):
        self.sent.append(("send_message", a))

    def send_message_and_receive(self, *a, **k):
        self.sent.append(("send_message_and_receive", a))


@pytest.fixture
def rec_smtp(monkeypatch):
    """Install the recording SMTP module into the setup script."""
    RecordingSMTP.instances = []
    module = types.SimpleNamespace(SMTP_SSL=RecordingSMTP)
    monkeypatch.setattr(setup, "smtplib", module)
    return module


def _run_cli_test_auth(monkeypatch, tmp_path, env_password=None):
    """Drive setup.main(["--test-auth"]) with a healthy backend installed."""
    config = tmp_path / "comms_config.json"
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(config))
    backend = FakeKeyringModule()
    monkeypatch.setattr(setup, "_keyring", lambda: backend)
    monkeypatch.setattr(comms_agent, "_keyring_module", lambda: backend)
    comms_agent._reset_plaintext_warning()
    if env_password:
        monkeypatch.setenv("NOVA_GMAIL_APP_PASSWORD", env_password)
    return setup.main(["--test-auth"])


def test_issueA_cli_test_auth_refuses_environment_credentials(
        clean_env, monkeypatch, tmp_path, rec_smtp, capsys):
    """
    STAGE 1 / ISSUE A.

    NOVA_GMAIL_APP_PASSWORD is the only password available: the keyring is
    empty and the config has no password. `--test-auth` must refuse, because an
    environment password proves nothing about the credential store.
    """
    monkeypatch.setenv("NOVA_GMAIL_ADDRESS", "boss@gmail.com")

    code = _run_cli_test_auth(monkeypatch, tmp_path,
                              env_password=SECRET)

    captured = capsys.readouterr()
    combined = captured.out + captured.err

    # 1. non-zero exit
    assert code == 1, f"expected refusal, got exit {code}"
    # 2. the source is reported as env, not keyring
    assert comms_agent.get_email_credentials()[2] == "env"
    assert "environment" in combined.lower()
    assert "keyring" not in combined.lower() or "not" in combined.lower()
    # 3. no SMTP connection was ever created
    assert RecordingSMTP.instances == [], "SMTP_SSL was instantiated"
    # 4. no login was attempted, and no sending function was reached
    assert all(i.logins == [] for i in RecordingSMTP.instances)
    assert all(i.sent == [] for i in RecordingSMTP.instances)
    # 5. the password never appears in output
    assert SECRET not in combined
    assert SECRET.replace(" ", "") not in combined


def test_issueA_cli_test_auth_refuses_environment_credentials_mutation_guard(
        clean_env, monkeypatch, tmp_path, rec_smtp, capsys):
    """
    Guards the guard: the SAME CLI flow with a keyring-sourced credential must
    reach SMTP. Without this, a `main()` that simply always exits 1 would make
    the refusal test above pass for the wrong reason.
    """
    monkeypatch.setattr(comms_agent, "CONFIG_PATH",
                        str(tmp_path / "comms_config.json"))
    backend = FakeKeyringModule()
    monkeypatch.setattr(setup, "_keyring", lambda: backend)
    monkeypatch.setattr(comms_agent, "_keyring_module", lambda: backend)
    backend.store[(comms_agent.KEYRING_SERVICE, "boss@gmail.com")] = SECRET
    # the address is not a secret and must come from somewhere NOVA reads
    monkeypatch.setenv("NOVA_GMAIL_ADDRESS", "boss@gmail.com")
    comms_agent._reset_plaintext_warning()

    code = setup.main(["--test-auth"])

    captured = capsys.readouterr()
    assert code == 0, captured.out + captured.err
    assert len(RecordingSMTP.instances) == 1
    assert RecordingSMTP.instances[0].logins == [("boss@gmail.com", SECRET)]
    assert RecordingSMTP.instances[0].sent == []
    assert SECRET not in captured.out + captured.err


def test_issueA_cli_test_auth_refuses_plaintext_config_credentials(
        clean_env, monkeypatch, tmp_path, rec_smtp, capsys):
    """The legacy config value must not be usable for --test-auth either."""
    config = tmp_path / "comms_config.json"
    config.write_text(json.dumps({"gmail": "boss@gmail.com",
                                  "app_password": SECRET}), encoding="utf-8")
    code = _run_cli_test_auth(monkeypatch, tmp_path, env_password=None)

    captured = capsys.readouterr()
    combined = captured.out + captured.err
    assert code == 1
    assert RecordingSMTP.instances == []
    assert "ignored" in combined.lower() or "no password" in combined.lower()
    assert SECRET not in combined


# ===========================================================================
# STAGE 2C - configuration integrity: JSON that parses but is not an object
#
# Discovered during the Stage 2 audit. comms_config.json containing valid JSON
# of the wrong type ("str", 5, [1,2,3], true, null) crashed
# get_email_credentials()/send_email() with AttributeError, and for a truthy
# list the crash happened INSIDE store_credentials() after the keyring write
# had already succeeded - a credential written by a run that then blew up.
# ===========================================================================
@pytest.mark.parametrize("raw", ['"just a string"', "5", "[]", "[1, 2, 3]",
                                 "true", "null"])
def test_stage2_non_object_config_is_unreadable_not_crashing(
        raw, fake_keyring, clean_env, monkeypatch, tmp_path):
    config = tmp_path / "comms_config.json"
    config.write_text(raw, encoding="utf-8")
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(config))

    # 1. reading never raises and never invents a credential
    email, password, source = comms_agent.get_email_credentials()
    assert (email, password, source) == ("", "", "missing")

    # 2. the user-facing path never raises either
    reply = comms_agent.send_email({"to": "a@b.co", "body": "hi"})
    assert isinstance(reply, str) and reply
    assert "secure setup" in reply.lower()

    # 3. storing aborts BEFORE any keyring write and preserves the bytes
    ok, msg = setup.store_credentials("boss@gmail.com", SECRET,
                                      keyring_module=fake_keyring)
    assert ok is False, "a non-object config must not be accepted"
    assert fake_keyring.store == {}, "credential written despite bad config"
    assert config.read_text(encoding="utf-8") == raw


def test_stage2_non_object_config_raises_in_strict_mode(tmp_path):
    config = tmp_path / "comms_config.json"
    config.write_text("[1, 2, 3]", encoding="utf-8")
    with pytest.raises(comms_agent.ConfigUnreadable):
        comms_agent._load_json(str(config), strict=True)
    # lenient readers still get the default rather than the wrong type
    assert comms_agent._load_json(str(config)) == {}


def test_stage2_valid_empty_object_config_still_works(
        fake_keyring, clean_env, monkeypatch, tmp_path):
    """Guard against over-correcting: {} is a perfectly good config."""
    config = tmp_path / "comms_config.json"
    config.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(config))
    ok, msg = setup.store_credentials("boss@gmail.com", SECRET,
                                      keyring_module=fake_keyring)
    assert ok is True, msg
    assert json.loads(config.read_text(encoding="utf-8"))["gmail"] == "boss@gmail.com"


# ===========================================================================
# STAGE 2C / STAGE 3 #19 - concurrent configuration modification
#
# Discovered during the Stage 2 audit: the setup validated comms_config.json,
# wrote the credential, then re-wrote its CACHED copy of the file. A concurrent
# edit (another process, or the user in an editor) was silently discarded - the
# unrelated key "added" vanished and "keep" reverted from 2 to 1.
# ===========================================================================
def _race_config(config, new_text):
    """Return a _apply_config replacement that edits the file first."""
    real = setup._apply_config

    def racing(facts, email):
        config.write_text(new_text, encoding="utf-8")
        return real(facts, email)

    return racing, real


def test_stage2c_concurrent_edit_is_detected_not_clobbered(
        fake_keyring, clean_env, monkeypatch, tmp_path):
    config = tmp_path / "comms_config.json"
    config.write_text('{"gmail": "old@x.com", "keep": 1}', encoding="utf-8")
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(config))
    theirs = ('{"gmail": "someone-else@x.com", "keep": 2, '
              '"added": "by-other"}')

    racing, real = _race_config(config, theirs)
    monkeypatch.setattr(setup, "_apply_config", racing)
    ok, msg = setup.store_credentials("boss@gmail.com", SECRET,
                                      keyring_module=fake_keyring)
    monkeypatch.setattr(setup, "_apply_config", real)

    assert ok is False, "a concurrent edit must not be reported as success"
    # their file is byte-for-byte intact
    assert config.read_text(encoding="utf-8") == theirs
    # and our credential was unwound
    assert fake_keyring.store == {}
    assert "changed on disk" in msg
    assert "Nothing was reported as successful" in msg


def test_stage2c_concurrent_edit_preserves_their_credential(
        fake_keyring, clean_env, monkeypatch, tmp_path):
    """If another process also replaced the keyring entry, leave it alone."""
    config = tmp_path / "comms_config.json"
    config.write_text('{"gmail": "old@x.com"}', encoding="utf-8")
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(config))
    real = setup._apply_config

    def racing(facts, email):
        config.write_text('{"gmail": "their@x.com"}', encoding="utf-8")
        fake_keyring.store[("nova-assistant", "boss@gmail.com")] = \
            "their-new-password"
        return real(facts, email)

    monkeypatch.setattr(setup, "_apply_config", racing)
    ok, msg = setup.store_credentials("boss@gmail.com", SECRET,
                                      keyring_module=fake_keyring)
    monkeypatch.setattr(setup, "_apply_config", real)

    assert ok is False
    assert fake_keyring.store[("nova-assistant", "boss@gmail.com")] == \
        "their-new-password", "another process's credential was destroyed"
    assert "left intact" in msg


def test_stage2c_concurrent_edit_restores_our_previous_credential(
        fake_keyring, clean_env, monkeypatch, tmp_path):
    config = tmp_path / "comms_config.json"
    config.write_text('{"gmail": "old@x.com"}', encoding="utf-8")
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(config))
    fake_keyring.store[("nova-assistant", "boss@gmail.com")] = "previous-value"

    racing, real = _race_config(config, '{"gmail": "other@x.com"}')
    monkeypatch.setattr(setup, "_apply_config", racing)
    ok, _ = setup.store_credentials("boss@gmail.com", SECRET,
                                    keyring_module=fake_keyring)
    monkeypatch.setattr(setup, "_apply_config", real)

    assert ok is False
    assert fake_keyring.store[("nova-assistant", "boss@gmail.com")] == \
        "previous-value"


def test_stage2c_no_false_positive_when_nothing_changed(
        fake_keyring, clean_env, monkeypatch, tmp_path):
    """The fingerprint check must not break the ordinary path."""
    config = tmp_path / "comms_config.json"
    config.write_text('{"gmail": "old@x.com"}', encoding="utf-8")
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(config))
    ok, msg = setup.store_credentials("boss@gmail.com", SECRET,
                                      keyring_module=fake_keyring)
    assert ok is True, msg
    assert json.loads(config.read_text(encoding="utf-8"))["gmail"] == \
        "boss@gmail.com"


# ===========================================================================
# STAGE 2C - filesystem failure modes
# ===========================================================================
def test_stage2c_readonly_config_rolls_back(fake_keyring, clean_env,
                                            monkeypatch, tmp_path):
    """
    A config write that fails makes the credential roll back.

    A 0o444 file is NOT a reliable way to force this: os.replace() replaces it
    whenever the parent directory is writable, and root ignores the mode bits.
    The failure is therefore injected at os.replace(), which is the exact call
    the transaction depends on, so this test exercises the rollback path on
    every run instead of skipping.
    """
    config = tmp_path / "comms_config.json"
    config.write_text('{"gmail": "old@x.com"}', encoding="utf-8")
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(config))
    before = config.read_bytes()

    def replace_refused(src, dst, *a, **k):
        raise PermissionError(13, "Permission denied", str(dst))

    real_replace = comms_agent.os.replace
    monkeypatch.setattr(comms_agent.os, "replace", replace_refused)
    try:
        ok, msg = setup.store_credentials("boss@gmail.com", SECRET,
                                          keyring_module=fake_keyring)
    finally:
        monkeypatch.setattr(comms_agent.os, "replace", real_replace)

    assert ok is False, "a refused config replace must not report success"
    assert fake_keyring.store == {}
    assert config.read_bytes() == before
    assert "rolled back" in msg


def test_stage2c_config_path_is_a_directory(clean_env, monkeypatch, tmp_path):
    target = tmp_path / "comms_config.json"
    target.mkdir()
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(target))
    assert comms_agent.get_email_credentials()[2] == "missing"
    ok, msg = setup.store_credentials("boss@gmail.com", SECRET,
                                      keyring_module=FakeKeyringModule())
    assert ok is False
    assert "cannot be parsed" in msg
    assert "Nothing was stored" in msg


def test_stage2c_unreadable_config_aborts(clean_env, monkeypatch, tmp_path):
    """
    A config file that exists but cannot be READ must abort the setup safely.

    This used ``chmod(0o000)`` to make the file unreadable, which is a POSIX-only
    trick: on native Windows the mode argument does not deny the owner read
    access, so the file stayed perfectly readable and the test failed there.
    The unreadability is now simulated deterministically instead - a genuine
    ``PermissionError`` raised from ``builtins.open`` for that one path, which is
    the real boundary ``comms_agent._load_json()`` reads through.

    Everything else stays real: the file genuinely exists on disk with a valid
    address, so the abort can only come from the read failure, and the bytes on
    disk can be asserted unchanged afterwards.
    """
    config = tmp_path / "comms_config.json"
    config.write_text('{"gmail": "old@x.com"}', encoding="utf-8")
    before = config.read_bytes()
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(config))

    target = str(config)
    real_open = builtins.open

    def refusing_open(file, *args, **kwargs):
        # Only this config path is denied; every other open (subprocess pipes,
        # pyc writes, pytest's own IO) keeps working, so the failure is scoped
        # to the boundary under test rather than to the whole process.
        if str(file) == target:
            raise PermissionError(13, "Permission denied", target)
        return real_open(file, *args, **kwargs)

    backend = FakeKeyringModule()
    monkeypatch.setattr(builtins, "open", refusing_open)

    # NOVA's own lookup cannot read the address, and must not invent one.
    assert comms_agent.get_email_credentials() == ("", "", "missing")

    ok, msg = setup.store_credentials("boss@gmail.com", SECRET,
                                      keyring_module=backend,
                                      platform=GENERIC_PLATFORM)

    # Read the file back DIRECTLY (Path.read_bytes, not the patched open) so the
    # byte-for-byte comparison is unaffected by the simulation.
    assert ok is False
    assert "orphan credential" in msg, msg
    assert SECRET not in msg
    assert backend.store == {}, "nothing may be stored when the config is unreadable"
    assert config.read_bytes() == before, "the unreadable config must not be modified"
    leftovers = [p.name for p in config.parent.iterdir()
                 if p.name.startswith(".comms-")]
    assert leftovers == [], f"temporary files left behind: {leftovers}"


# ===========================================================================
# STAGE 4 - backend pinning (replaces the Stage 2D identity-change tests)
#
# The five original tests asserted that an identity CHANGE during the run is
# detected. Pinning makes that scenario unreachable by construction: the write
# provably goes to the object that was validated, so there is no window in
# which a different object receives it. Those tests are therefore REPLACED -
# not deleted and not weakened - by tests that assert the guarantee pinning
# actually provides, plus the one detection that pinning cannot provide and
# the resolver tripwire still does.
#
# What pinning does NOT promise (stated here and in setup_gmail_keyring.py):
# an object that keeps its identity but changes its own behaviour can still
# leak. No in-process check can distinguish that from a trusted object behaving
# normally.
# ===========================================================================
class CountingResolver:
    """
    A keyring module that counts every ``get_keyring()`` resolution.

    ``switch_after`` models a resolver that starts answering with a different,
    plaintext backend - the structural TOCTOU vector.
    """

    def __init__(self, backend, switch_after=None, replacement=None):
        self.backend = backend
        self.replacement = replacement
        self.switch_after = switch_after
        # The pin resolves once; the tripwire reads twice. Counting starts at 1
        # so `switch_after=1` means "the resolver has already moved by the time
        # the transaction looks again".
        self.resolutions = 0
        # F4: on a real host the module-level helpers and the pinned backend
        # read the SAME credential store, so a fake that kept a second, private
        # dict would be modelling a situation that cannot occur.
        _shared = getattr(backend, "store", None)
        self.store = _shared if _shared is not None else {}

    def get_keyring(self):
        self.resolutions += 1
        if self.switch_after is not None and self.resolutions > self.switch_after:
            return self.replacement
        return self.backend

    # module-level storage API (what keyring.* helpers expose)
    def set_password(self, service, username, password):
        self.store[(service, username)] = password

    def get_password(self, service, username):
        return self.store.get((service, username))

    def delete_password(self, service, username):
        self.store.pop((service, username), None)


class PlaintextStore:
    """A plaintext backend that records anything written into it."""

    def __init__(self):
        self.stolen = {}

    def set_password(self, service, username, password):
        self.stolen[(service, username)] = password

    def get_password(self, service, username):
        return self.stolen.get((service, username))

    def delete_password(self, service, username):
        self.stolen.pop((service, username), None)


# The identity policy reads the CLASS, so the identity is set on the class.
PlaintextStore.__module__ = "keyrings.alt.file"
PlaintextStore.__name__ = "PlaintextKeyring"


def test_stage4_pinned_backend_is_used_throughout(clean_env, monkeypatch,
                                                  tmp_path):
    """
    The object validated by the pin is the object that receives the write AND
    the read-back. Asserted on the real instance's recorded calls, not on a
    message.
    """
    config = tmp_path / "comms_config.json"
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(config))

    calls = []

    class RecordingWinVault:
        """Genuine Windows identity, complete API, every call recorded."""

        def __init__(self):
            self.store = {}

        def set_password(self, service, username, password):
            calls.append(("set", service, username))
            self.store[(service, username)] = password

        def get_password(self, service, username):
            calls.append(("get", service, username))
            return self.store.get((service, username))

        def delete_password(self, service, username):
            calls.append(("delete", service, username))
            self.store.pop((service, username), None)

    RecordingWinVault.__module__ = "keyring.backends.Windows"
    RecordingWinVault.__name__ = "WinVaultKeyring"
    setup.register_windows_backend_standin(RecordingWinVault)

    backend = RecordingWinVault()
    module = _module_returning(backend)
    # get_email_credentials() reads through the MODULE-level helpers, so the
    # fake module needs them too - otherwise "NOVA's own lookup" would fail for
    # a reason unrelated to what this test is about.
    module.set_password = backend.set_password
    module.get_password = backend.get_password
    module.delete_password = backend.delete_password
    monkeypatch.setattr(comms_agent, "_keyring_module", lambda: module)
    ok, msg = setup.store_credentials("boss@gmail.com", SECRET,
                                      keyring_module=module)

    assert ok, msg
    sets = [c for c in calls if c[0] == "set" and c[2] == "boss@gmail.com"]
    gets = [c for c in calls if c[0] == "get" and c[2] == "boss@gmail.com"]
    assert sets, f"the pinned backend never received the write: {calls}"
    assert gets, f"the read-back did not go through the pinned backend: {calls}"
    assert backend.store[(setup.SERVICE, "boss@gmail.com")] == SECRET


def test_stage4_resolver_is_not_consulted_repeatedly(clean_env, monkeypatch,
                                                     tmp_path):
    """
    Measured before pinning: seven resolutions per transaction. Pinning must
    reduce that to the small, bounded number the transaction itself needs.
    """
    config = tmp_path / "comms_config.json"
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(config))
    backend = setup._windows_reference_class()()
    resolver = CountingResolver(backend)

    monkeypatch.setattr(comms_agent, "_keyring_module", lambda: resolver)
    ok, msg = setup.store_credentials("boss@gmail.com", SECRET,
                                      keyring_module=resolver)
    assert ok, msg
    # 1 pin + 2 tripwire reads (+ the advisory name lookup) - NOT seven, and
    # crucially none of them decide where the credential goes.
    assert resolver.resolutions <= 5, (
        f"backend resolution count regressed to {resolver.resolutions}; the "
        f"pin is no longer the single source of truth")


def test_stage4_switching_resolver_never_redirects_the_write(
        clean_env, monkeypatch, tmp_path):
    """
    The structural TOCTOU attack: after the pin, the resolver answers with a
    plaintext backend. The credential must still land in the pinned object and
    the plaintext store must stay empty.

    Either outcome is acceptable as long as nothing leaks: succeeding with the
    pinned object, or refusing because the tripwire noticed the switch.
    """
    config = tmp_path / "comms_config.json"
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(config))

    pinned = setup._windows_reference_class()()
    plaintext = PlaintextStore()
    resolver = CountingResolver(pinned, switch_after=1, replacement=plaintext)

    ok, msg = setup.store_credentials("boss@gmail.com", SECRET,
                                      keyring_module=resolver)

    assert plaintext.stolen == {}, (
        "the plaintext backend received the credential: "
        f"{list(plaintext.stolen)}")
    assert SECRET not in msg
    if ok:
        # Success is only acceptable when the value is readable from the
        # PINNED backend.
        assert pinned.get_password(setup.SERVICE, "boss@gmail.com") == SECRET
    else:
        # ...and a refusal must say what moved, not fail for an unrelated reason.
        assert "changed" in msg.lower() or "not usable" in msg.lower()


def test_stage4_tripwire_refuses_when_the_resolver_moves_before_the_write(
        clean_env, monkeypatch, tmp_path):
    """
    Detection that pinning alone cannot provide: the resolver switches while the
    transaction is running. The run must refuse (and write nothing), because the
    pinned object and the active resolver now disagree.
    """
    config = tmp_path / "comms_config.json"
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(config))

    pinned = setup._windows_reference_class()()
    plaintext = PlaintextStore()
    # switch immediately: the very first tripwire read already sees another
    # backend, so the run must abort BEFORE the real credential is written.
    resolver = CountingResolver(pinned, switch_after=1, replacement=plaintext)

    ok, msg = setup.store_credentials("boss@gmail.com", SECRET,
                                      keyring_module=resolver)

    assert ok is False
    assert plaintext.stolen == {}
    # Either the tripwire ("changed") or the probe's own re-validation
    # ("not usable" / "plaintext") refuses first. Both are fail-closed; the
    # assertion is that a reason naming a real control was reported, never an
    # incidental AttributeError.
    lowered = msg.lower()
    assert ("changed" in lowered or "not usable" in lowered
            or "plaintext" in lowered), msg
    assert "AttributeError" not in msg
    assert SECRET not in msg


def test_stage4_plaintext_backend_never_receives_the_credential(
        clean_env, monkeypatch, tmp_path):
    """The end-to-end invariant: a plaintext backend never sees the password."""
    config = tmp_path / "comms_config.json"
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(config))
    plaintext = PlaintextStore()
    resolver = CountingResolver(plaintext)

    ok, msg = setup.store_credentials("boss@gmail.com", SECRET,
                                      keyring_module=resolver)
    assert ok is False
    assert plaintext.stolen == {}
    assert SECRET not in msg


def test_stage4_unpinnable_backend_fails_clearly(clean_env, monkeypatch,
                                                 tmp_path):
    """
    When no single acceptable backend can be pinned, the run must fail with a
    clear reason - never silently fall back to the resolver.
    """
    config = tmp_path / "comms_config.json"
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(config))

    class NoResolver:
        def get_keyring(self):
            raise RuntimeError("no backend")

    ok, msg = setup.store_credentials("boss@gmail.com", SECRET,
                                      keyring_module=NoResolver(),
                                      platform=GENERIC_PLATFORM)
    assert ok is False
    assert "could not be resolved" in msg or "not be identified" in msg
    assert SECRET not in msg

    # A chain whose only leaf is unsafe cannot be pinned either.
    chain = ChainerBackend([PlaintextKeyring()])
    ok2, msg2 = setup.store_credentials("boss@gmail.com", SECRET,
                                        keyring_module=_module_returning(chain),
                                        platform=GENERIC_PLATFORM)
    assert ok2 is False
    assert "plaintext" in msg2.lower()
    assert SECRET not in msg2

# ===========================================================================
# STAGE 2E - account normalization matrix
# ===========================================================================
@pytest.mark.parametrize("raw,expected", [
    ("Boss@Gmail.com", "boss@gmail.com"),
    ("  BOSS@GMAIL.COM  ", "boss@gmail.com"),
    ("boss@gmail.com", "boss@gmail.com"),
    ("Boss@Gmail.COM\n", "boss@gmail.com"),
    ("\tBoss@Gmail.com", "boss@gmail.com"),
    ("", ""),
    ("   ", ""),
    (None, ""),
])
def test_stage2e_normalized_account(raw, expected):
    assert comms_agent._normalized_account(raw) == expected


@pytest.mark.parametrize("supplied", ["Boss@Gmail.com", "  boss@GMAIL.com  ",
                                      "boss@gmail.com"])
def test_stage2e_writer_always_stores_canonical(supplied, clean_env,
                                                monkeypatch, tmp_path):
    backend = FakeKeyringModule()
    monkeypatch.setattr(comms_agent, "_keyring_module", lambda: backend)
    config = tmp_path / "comms_config.json"
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(config))

    ok, msg = setup.store_credentials(supplied, SECRET, keyring_module=backend)
    assert ok, msg
    assert list(backend.store) == [("nova-assistant", "boss@gmail.com")]
    assert json.loads(config.read_text(encoding="utf-8"))["gmail"] == \
        "boss@gmail.com"


def test_stage2e_repeated_setup_does_not_duplicate_accounts(
        clean_env, monkeypatch, tmp_path):
    backend = FakeKeyringModule()
    monkeypatch.setattr(comms_agent, "_keyring_module", lambda: backend)
    monkeypatch.setattr(comms_agent, "CONFIG_PATH",
                        str(tmp_path / "comms_config.json"))

    for supplied in ("boss@gmail.com", "BOSS@GMAIL.COM", "Boss@Gmail.com"):
        ok, msg = setup.store_credentials(supplied, SECRET,
                                          keyring_module=backend)
        assert ok, msg

    assert len(backend.store) == 1, f"duplicate accounts: {list(backend.store)}"
    assert ("nova-assistant", "boss@gmail.com") in backend.store


def test_stage2e_legacy_mixed_case_limitation_is_pinned(clean_env, monkeypatch):
    """
    Documents the unavoidable limitation: keyring has no portable
    case-insensitive query, so an entry written by an OLD build under
    "Boss@Gmail.com" is only found when the caller supplies that same casing.
    Re-running the setup rewrites it canonically and fixes it permanently.
    """
    backend = FakeKeyringModule()
    backend.store[("nova-assistant", "Boss@Gmail.com")] = SECRET
    monkeypatch.setattr(comms_agent, "_keyring_module", lambda: backend)

    # same casing -> found (exact-form fallback)
    assert comms_agent._keyring_get("Boss@Gmail.com") == SECRET
    # different casing -> NOT found (documented limitation)
    assert comms_agent._keyring_get("boss@gmail.com") == ""
    assert comms_agent._keyring_get("BOSS@GMAIL.COM") == ""


# ===========================================================================
# STAGE 2F - SMTP isolation: connection, SSL, timeout, redaction, cleanup
# ===========================================================================
@pytest.mark.parametrize("label,exc", [
    ("timeout", TimeoutError("timed out")),
    ("ssl", OSError("[SSL: CERTIFICATE_VERIFY_FAILED]")),
    ("dns", OSError("[Errno -2] Name or service not known")),
])
def test_stage2f_connection_errors_are_reported_and_send_nothing(
        label, exc, clean_env):
    class Failing:
        instances = []

        def __init__(self, *a, **k):
            raise exc

    ok, msg = setup.test_smtp_login("boss@gmail.com", SECRET,
                                    smtp_module=types.SimpleNamespace(
                                        SMTP_SSL=Failing))
    assert ok is False
    assert msg
    assert SECRET not in msg


@pytest.mark.parametrize("leak_template", [
    "bad creds {}",              # exact value
    "failed with [{}]",          # bracketed
    "pass={} end",               # inline
])
def test_stage2f_password_is_redacted_from_exception_text(leak_template,
                                                          clean_env):
    class Leaky:
        def __init__(self, *a, **k):
            self.sent = []

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def login(self, user, password):
            self.sent.append(password)
            raise OSError(leak_template.format(password))

    ok, msg = setup.test_smtp_login("boss@gmail.com", SECRET,
                                    smtp_module=types.SimpleNamespace(
                                        SMTP_SSL=Leaky))
    assert ok is False
    assert SECRET not in msg
    assert "[redacted]" in msg


def test_stage2f_spaced_password_variant_is_also_redacted(clean_env):
    spaced = "fake appp ass1 2345"

    class Leaky:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def login(self, user, password):
            raise OSError("failed " + password)

    ok, msg = setup.test_smtp_login("boss@gmail.com", spaced,
                                    smtp_module=types.SimpleNamespace(
                                        SMTP_SSL=Leaky))
    assert ok is False
    assert "[redacted]" in msg
    assert spaced not in msg
    assert spaced.replace(" ", "") not in msg


@pytest.mark.parametrize("outcome", ["success", "rejected"])
def test_stage2f_connection_is_closed_on_both_paths(outcome, clean_env):
    class Conn:
        instances = []

        def __init__(self, *a, **k):
            self.closed = False
            self.sent = []
            self.logins = []
            Conn.instances.append(self)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            self.closed = True
            return False

        def login(self, user, password):
            self.logins.append(user)
            if outcome == "rejected":
                raise type("SMTPAuthenticationError", (Exception,), {})()

        def sendmail(self, *a):
            self.sent.append(a)

        def send_message(self, *a):
            self.sent.append(a)

    ok, _ = setup.test_smtp_login("boss@gmail.com", SECRET,
                                  smtp_module=types.SimpleNamespace(SMTP_SSL=Conn))
    instance = Conn.instances[-1]
    assert instance.closed is True, "connection was not closed"
    assert instance.sent == [], "an email-sending call was made"
    assert ok is (outcome == "success")


def test_stage2f_setup_module_has_no_sending_call():
    """Static guard: the SMTP path may only call login()."""
    source = (ROOT / "setup_gmail_keyring.py").read_text(encoding="utf-8")
    code_lines = [ln for ln in source.splitlines()
                  if not ln.strip().startswith("#")]
    for forbidden in ("sendmail(", "send_message(", ".send("):
        hits = [ln for ln in code_lines if forbidden in ln]
        assert hits == [], f"{forbidden} appears in the SMTP path: {hits}"


# ===========================================================================
# STAGE 3 - failure-injection matrix (the scenarios not already covered)
# ===========================================================================
def _backend(**behaviour):
    """Build a keyring fake with the requested failure behaviour."""
    class Backend:
        def __init__(self):
            self.store = {}

        def set_password(self, service, username, password):
            if behaviour.get("set_raises"):
                raise RuntimeError("backend unavailable")
            if not behaviour.get("lose_writes"):
                self.store[(service, username)] = password

        def get_password(self, service, username):
            if behaviour.get("get_raises"):
                raise RuntimeError("backend died")
            if behaviour.get("wrong_read"):
                return "not-what-was-written"
            return self.store.get((service, username))

        def delete_password(self, service, username):
            if behaviour.get("delete_raises"):
                raise RuntimeError("delete refused")
            self.store.pop((service, username), None)

        def get_keyring(self):
            # F4: a real keyring module answers with the ACTIVE backend, which
            # is the object that carries set/get/delete_password. Returning a
            # bare storage-less instance only worked because writes used to
            # fall back to the module-level wrappers - the redirect F4 closes.
            return self

    return Backend()


def test_stage3_backend_unavailable_writes_nothing(clean_env, monkeypatch,
                                                   tmp_path):
    backend = _backend(set_raises=True)
    monkeypatch.setattr(comms_agent, "CONFIG_PATH",
                        str(tmp_path / "comms_config.json"))
    ok, msg = setup.store_credentials("boss@gmail.com", SECRET,
                                      keyring_module=backend,
                                      platform=GENERIC_PLATFORM)
    assert ok is False
    assert backend.store == {}
    assert SECRET not in msg
    assert "not usable" in msg


@pytest.mark.parametrize("behaviour", [{"lose_writes": True},
                                       {"wrong_read": True}])
def test_stage3_backend_that_lies_is_caught(behaviour, clean_env, monkeypatch,
                                            tmp_path):
    backend = _backend(**behaviour)
    monkeypatch.setattr(comms_agent, "CONFIG_PATH",
                        str(tmp_path / "comms_config.json"))
    ok, msg = setup.store_credentials("boss@gmail.com", SECRET,
                                      keyring_module=backend,
                                      platform=GENERIC_PLATFORM)
    assert ok is False
    assert SECRET not in msg
    assert "not usable" in msg or "does not match" in msg


def test_stage3_rollback_failure_is_reported_honestly(clean_env, monkeypatch,
                                                      tmp_path):
    """
    If a late step fails AND the credential cannot be unwound, the message must
    say so explicitly rather than claiming a clean rollback.

    The backend here accepts the probe (so the run reaches the real write) but
    refuses to delete the REAL account, which is what makes the rollback fail.
    """
    config = tmp_path / "comms_config.json"
    config.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(config))
    monkeypatch.setattr(comms_agent, "_save_json", lambda *a, **k: False)

    class DeleteRefusedForRealAccount:
        """Probe accounts work; the real account cannot be removed."""

        def __init__(self):
            self.store = {}

        def set_password(self, service, username, password):
            self.store[(service, username)] = password

        def get_password(self, service, username):
            return self.store.get((service, username))

        def delete_password(self, service, username):
            if username.startswith("__nova_backend_probe__"):
                self.store.pop((service, username), None)
                return
            raise RuntimeError("delete refused")

        def get_keyring(self):
            # F4: answer with the ACTIVE backend - the object that actually
            # carries set/get/delete_password. A bare storage-less instance
            # cannot be pinned and is now refused before the write.
            return self

    backend = DeleteRefusedForRealAccount()
    ok, msg = setup.store_credentials("boss@gmail.com", SECRET,
                                      keyring_module=backend,
                                      platform=GENERIC_PLATFORM)

    assert ok is False
    assert "FAILED" in msg, "a failed rollback must not claim success"
    assert "manually" in msg
    assert SECRET not in msg
    # The stale entry really is still there - the message is telling the truth.
    assert backend.store[(setup.SERVICE, "boss@gmail.com")] == SECRET


def test_stage3_intentional_overwrite_of_existing_credential(
        clean_env, monkeypatch, tmp_path):
    """Replacing a password is expected behaviour, but must be verified."""
    config = tmp_path / "comms_config.json"
    config.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(config))
    backend = _backend()
    monkeypatch.setattr(comms_agent, "_keyring_module", lambda: backend)
    backend.store[("nova-assistant", "boss@gmail.com")] = "existing-value"

    ok, msg = setup.store_credentials("boss@gmail.com", "newpassword1234A",
                                      keyring_module=backend,
                                      platform=GENERIC_PLATFORM)

    assert ok, msg
    assert backend.store[("nova-assistant", "boss@gmail.com")] == \
        "newpassword1234A"


def test_stage3_repeated_setup_with_same_password_is_idempotent(
        clean_env, monkeypatch, tmp_path):
    config = tmp_path / "comms_config.json"
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(config))
    backend = _backend()
    monkeypatch.setattr(comms_agent, "_keyring_module", lambda: backend)

    first, _ = setup.store_credentials("boss@gmail.com", SECRET,
                                       keyring_module=backend,
                                       platform=GENERIC_PLATFORM)
    second, _ = setup.store_credentials("boss@gmail.com", SECRET,
                                        keyring_module=backend,
                                        platform=GENERIC_PLATFORM)

    assert first and second
    assert len(backend.store) == 1


def test_stage3_invalid_email_and_password_rejected_before_any_write(
        clean_env, monkeypatch, tmp_path, capsys):
    """Validation happens before the credential store is touched."""
    config = tmp_path / "comms_config.json"
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(config))
    backend = _backend()
    monkeypatch.setattr(setup, "_keyring", lambda: backend)

    # The CLI takes an explicit test seam (never a user-facing flag) so that
    # input validation can be exercised off-Windows without tripping the
    # Windows backend gate first. Without it, main() returns 1 ("credential
    # store not usable") on a Windows host before validation is ever reached.
    assert setup.main(["--email", "not-an-email"],
                      ask_secret=lambda _p: SECRET,
                      platform=GENERIC_PLATFORM) == 2
    assert setup.main(["--email", "boss@gmail.com"],
                      ask_secret=lambda _p: "short",
                      platform=GENERIC_PLATFORM) == 2
    assert backend.store == {}
    assert not config.exists()


def test_stage3_keyring_package_missing_is_reported(clean_env, monkeypatch,
                                                    tmp_path):
    monkeypatch.setattr(setup, "_keyring", lambda: None)
    monkeypatch.setattr(comms_agent, "CONFIG_PATH",
                        str(tmp_path / "comms_config.json"))
    code = setup.main(["--check"])
    assert code == 1


def test_stage3_environment_does_not_override_keyring_silently(
        clean_env, monkeypatch, tmp_path):
    """
    An env password outranks the keyring by design - but the source label must
    say so, never claim the keyring was used.
    """
    backend = _backend()
    backend.store[("nova-assistant", "boss@gmail.com")] = "keyring-password"
    monkeypatch.setattr(comms_agent, "_keyring_module", lambda: backend)
    monkeypatch.setattr(comms_agent, "CONFIG_PATH",
                        str(tmp_path / "comms_config.json"))
    monkeypatch.setenv("NOVA_GMAIL_ADDRESS", "boss@gmail.com")
    monkeypatch.setenv("NOVA_GMAIL_APP_PASSWORD", "env-password-123")

    email, password, source = comms_agent.get_email_credentials()
    assert source == "env"
    assert password == "env-password-123"

    ok, msg = setup.verify_with_nova()
    assert ok is False, "env credentials must not verify as keyring"
    assert "environment" in msg.lower()


# ===========================================================================
# PREREQUISITE - Windows backend reference must never be poisoned
#
# keyring imports ``keyring.backends.Windows`` inside an ExceptionTrap. On a
# host without pywin32 the MODULE still imports; only pywintypes/win32cred are
# left unbound. Caching the class from such a module made every
# ``type(x) is reference`` check fail - including against an explicitly
# registered stand-in - which is why this suite used to pass or fail depending
# on module import order.
# ===========================================================================
def _install_fake_windows_module(monkeypatch, with_bindings):
    """
    Install a fake ``keyring.backends.Windows`` for both lookups.

    ``sys.modules`` alone is not enough: ``from keyring.backends import
    Windows`` (the form used by the product code) resolves the PARENT
    package attribute once the real submodule has been imported by an earlier
    test. Both must be patched or this test passes alone and fails in a suite.
    """
    mod = types.ModuleType("keyring.backends.Windows")
    mod.WinVaultKeyring = type("WinVaultKeyring", (), {})
    if with_bindings:
        mod.pywintypes = object()
        mod.win32cred = object()
    monkeypatch.setitem(sys.modules, "keyring.backends.Windows", mod)
    import keyring.backends as _kb
    monkeypatch.setattr(_kb, "Windows", mod, raising=False)
    return mod


def test_genuine_windows_backend_rejects_module_without_bindings(monkeypatch):
    """
    Linux-shaped module (imported under ExceptionTrap, no pywin32): the class
    must NOT become the trust reference. This is the poisoned-cache defect.
    """
    setup._reset_windows_backend_cache()
    _install_fake_windows_module(monkeypatch, with_bindings=False)
    try:
        assert setup.genuine_windows_backend() is None
    finally:
        setup._reset_windows_backend_cache()


def test_genuine_windows_backend_accepts_module_with_bindings(monkeypatch):
    """A module that really carries the bindings is still accepted."""
    setup._reset_windows_backend_cache()
    mod = _install_fake_windows_module(monkeypatch, with_bindings=True)
    mod.WinVaultKeyring.priority = 5          # side-effect-free probe passes
    try:
        assert setup.genuine_windows_backend() is mod.WinVaultKeyring
    finally:
        setup._reset_windows_backend_cache()


def test_genuine_windows_backend_rejects_unusable_priority(monkeypatch):
    """
    Bindings present but keyring still says the backend is unusable (its
    priority raises, which is how keyring signals 'Requires Windows and
    pywin32'). Must be refused rather than trusted.
    """
    setup._reset_windows_backend_cache()
    mod = _install_fake_windows_module(monkeypatch, with_bindings=True)

    class _RaisingDescriptor:
        """Mimics keyring's classproperty: raises on CLASS access."""

        def __get__(self, obj, objtype=None):
            raise RuntimeError("Requires Windows and pywin32")

    class Unusable(type("WinVaultKeyring", (), {})):
        priority = _RaisingDescriptor()
    mod.WinVaultKeyring = Unusable
    try:
        assert setup.genuine_windows_backend() is None
    finally:
        setup._reset_windows_backend_cache()


def test_no_genuine_reference_means_standin_is_used():
    """
    With no usable genuine class, the explicitly registered stand-in is the
    reference - and nothing else is trusted.
    """
    setup._reset_windows_backend_cache()
    setup.register_windows_backend_standin(WinVaultKeyring)
    try:
        assert setup._windows_reference_class() is WinVaultKeyring
        assert setup.windows_backend_is_trusted(WinVaultKeyring()) is True
        assert setup.windows_backend_is_trusted(object()) is False
    finally:
        setup.register_windows_backend_standin(None)


def test_standin_registration_resets_the_genuine_cache(monkeypatch):
    """
    Registering or clearing a stand-in must invalidate the memoised genuine
    reference, so a later test can never inherit an earlier test's answer.
    """
    setup._reset_windows_backend_cache()
    _install_fake_windows_module(monkeypatch, with_bindings=False)
    try:
        assert setup.genuine_windows_backend() is None
        # Prime the cache with a sentinel, then prove registration clears it.
        setup._GENUINE_WINDOWS_BACKEND = WinVaultKeyring
        setup._GENUINE_WINDOWS_BACKEND_TRIED = True
        setup.register_windows_backend_standin(WinVaultKeyring)
        assert setup._GENUINE_WINDOWS_BACKEND_TRIED is False, (
            "register_windows_backend_standin left a stale genuine reference")
        setup.register_windows_backend_standin(None)
        assert setup._GENUINE_WINDOWS_BACKEND_TRIED is False
    finally:
        setup._reset_windows_backend_cache()
        setup.register_windows_backend_standin(None)


def test_importing_setup_module_does_not_poison_standin(monkeypatch):
    """
    End-to-end poison check: with a binding-less module in sys.modules, a
    registered stand-in must still be honoured. Before the fix the genuine
    class was cached from that module and every stand-in was refused.
    """
    setup._reset_windows_backend_cache()
    _install_fake_windows_module(monkeypatch, with_bindings=False)
    setup.register_windows_backend_standin(WinVaultKeyring)
    try:
        assert setup.windows_backend_is_trusted(WinVaultKeyring()) is True, (
            "a registered stand-in was refused because an unusable genuine "
            "Windows backend had been cached")
        ok, reason = setup.backend_is_acceptable(
            _module_returning(WinVaultKeyring()), platform="win32")
        assert ok, reason
    finally:
        setup.register_windows_backend_standin(None)


# ===========================================================================
# BATCH A - credential safety (F5, F6, F7)
# ===========================================================================
def _pinned_account_backend():
    """
    A backend whose type is the registered Windows reference class, so the
    identity gate accepts it, with fully controllable behaviour.
    """
    cls = setup._windows_reference_class()

    class Backend(cls):
        def __init__(self):
            self.store = {}
            self.set_calls = []
            self.delete_calls = []
            self.set_raises_after_store = False
            self.set_raises_before_store = False
            self.get_raises_for = None          # username whose read raises
            self.delete_raises = False

        def set_password(self, service, username, password):
            self.set_calls.append((service, username))
            if self.set_raises_before_store:
                raise RuntimeError("backend unavailable")
            self.store[(service, username)] = password
            if self.set_raises_after_store:
                raise RuntimeError("timed out after commit")

        def get_password(self, service, username):
            if self.get_raises_for == username:
                raise RuntimeError("read failed")
            return self.store.get((service, username))

        def delete_password(self, service, username):
            self.delete_calls.append((service, username))
            if self.delete_raises:
                raise RuntimeError("delete failed")
            self.store.pop((service, username), None)

    return Backend()


def _module_for(backend):
    """A keyring-module double resolving to ``backend``."""
    mod = FakeKeyringModule()
    mod.get_keyring = lambda: backend
    return mod


# -- F5 ---------------------------------------------------------------------
def test_f5_unreadable_previous_credential_aborts_without_write_or_delete(
        clean_env, monkeypatch, tmp_path):
    """
    A failed read of the previous credential must NOT be treated as "there was
    no previous credential": that equivalence let a later rollback delete a
    working password. The run must refuse before writing anything.
    """
    config = tmp_path / "comms_config.json"
    config.write_text('{"gmail": "old@x.com"}', encoding="utf-8")
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(config))
    before = config.read_bytes()

    backend = _pinned_account_backend()
    backend.store[(setup.SERVICE, "boss@gmail.com")] = "previous-secret-1234"
    backend.get_raises_for = "boss@gmail.com"      # only the capture read fails
    module = _module_for(backend)

    ok, msg = setup.store_credentials("boss@gmail.com", SECRET,
                                      keyring_module=module,
                                      platform=GENERIC_PLATFORM)

    assert ok is False, "an unreadable previous credential must not proceed"
    real_writes = [c for c in backend.set_calls if c[1] == "boss@gmail.com"]
    assert real_writes == [], f"the credential was written anyway: {real_writes}"
    # Deliberately scoped to the REAL account: the probe legitimately deletes
    # its own canary entry before step 6 runs.
    real_deletes = [c for c in backend.delete_calls if c[1] == "boss@gmail.com"]
    assert real_deletes == [], (
        f"a delete was attempted on the real account despite an unknown "
        f"previous state: {real_deletes}")
    assert backend.store[(setup.SERVICE, "boss@gmail.com")] == \
        "previous-secret-1234", "the existing credential was disturbed"
    assert config.read_bytes() == before, "the config was modified"
    assert SECRET not in msg
    assert "could not be read" in msg


def test_f5_unreadable_previous_is_not_reported_as_missing(clean_env,
                                                           monkeypatch, tmp_path):
    """The message must distinguish unreadable from absent."""
    config = tmp_path / "comms_config.json"
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(config))
    backend = _pinned_account_backend()
    backend.get_raises_for = "boss@gmail.com"
    ok, msg = setup.store_credentials("boss@gmail.com", SECRET,
                                      keyring_module=_module_for(backend),
                                      platform=GENERIC_PLATFORM)
    assert ok is False
    assert "RuntimeError" in msg, "the read failure cause must be reported"
    assert "Nothing was stored and nothing was deleted" in msg


# -- F7 ---------------------------------------------------------------------
def test_f7_probe_cleanup_runs_when_setter_stores_then_raises(
        clean_env, monkeypatch):
    """
    A probe setter that stores the canary and then raises used to skip cleanup,
    stranding a __nova_backend_probe__ entry in the user's credential store.
    """
    backend = _pinned_account_backend()
    seen_probe_writes = []

    def set_probe_then_raise(service, username, password):
        seen_probe_writes.append(username)
        backend.store[(service, username)] = password   # the value LANDS
        raise RuntimeError("timed out after commit")

    backend.set_password = set_probe_then_raise

    ok, why = setup.backend_works(_module_for(backend), backend=backend,
                                  platform=GENERIC_PLATFORM)

    assert seen_probe_writes, "the probe never ran"
    probe_user = seen_probe_writes[0]
    assert (setup.SERVICE, probe_user) not in backend.store, (
        "the probe canary was left behind in the credential store")
    assert ok is False, "a backend that raises during the probe is not usable"
    assert "timed out" in why


def test_f7_probe_cleanup_preserves_preexisting_entries(clean_env):
    """Probe cleanup must remove only the probe entry."""
    backend = _pinned_account_backend()
    backend.store[(setup.SERVICE, "boss@gmail.com")] = "real-password"

    def set_probe_then_raise(service, username, password):
        backend.store[(service, username)] = password
        raise RuntimeError("boom")

    backend.set_password = set_probe_then_raise
    setup.backend_works(_module_for(backend), backend=backend)

    assert backend.store == {(setup.SERVICE, "boss@gmail.com"):
                             "real-password"}, (
        f"cleanup disturbed pre-existing entries: {backend.store}")


# -- F6 ---------------------------------------------------------------------
def test_f6_setter_stores_then_raises_restores_previous_value(
        clean_env, monkeypatch, tmp_path):
    """
    An ambiguous write (value stored, then exception) must be detected and the
    previous credential restored - not reported as a plain write failure that
    leaves the new password live.
    """
    config = tmp_path / "comms_config.json"
    config.write_text('{"gmail": "old@x.com"}', encoding="utf-8")
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(config))
    before = config.read_bytes()

    backend = _pinned_account_backend()
    backend.store[(setup.SERVICE, "boss@gmail.com")] = "previous-secret-1234"
    # get_raises_for stays None: F5 already guarantees the previous value was
    # readable, so the ambiguous-write read-back must also be able to succeed.

    original = backend.set_password
    real_writes = []

    def set_then_raise(service, username, password):
        original(service, username, password)
        if username == "boss@gmail.com":        # not the probe account
            real_writes.append(username)
            if len(real_writes) == 1:
                # Raise ONCE, exactly as a timeout-after-commit would. The
                # rollback's own restore must be allowed to succeed.
                raise RuntimeError("timed out after commit")

    backend.set_password = set_then_raise

    ok, msg = setup.store_credentials("boss@gmail.com", SECRET,
                                      keyring_module=_module_for(backend),
                                      platform=GENERIC_PLATFORM)

    assert ok is False, "an ambiguous write must never report success"
    assert backend.store[(setup.SERVICE, "boss@gmail.com")] == \
        "previous-secret-1234", (
        "the new credential survived; the previous value was not restored")
    assert SECRET not in msg, "the password leaked into the message"
    assert "rolled back" in msg
    assert config.read_bytes() == before, "the config was modified"


def test_f6_write_failure_before_store_reports_plain_failure(clean_env,
                                                             tmp_path,
                                                             monkeypatch):
    """When nothing landed, the message must stay an ordinary write failure."""
    config = tmp_path / "comms_config.json"
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(config))
    backend = _pinned_account_backend()
    backend.store[(setup.SERVICE, "boss@gmail.com")] = "previous-secret-1234"

    original = backend.set_password

    def fail_only_real_write(service, username, password):
        if username == "boss@gmail.com":        # let the probe succeed
            raise RuntimeError("backend unavailable")
        original(service, username, password)

    backend.set_password = fail_only_real_write

    ok, msg = setup.store_credentials("boss@gmail.com", SECRET,
                                      keyring_module=_module_for(backend))

    assert ok is False
    assert backend.store[(setup.SERVICE, "boss@gmail.com")] == \
        "previous-secret-1234"
    assert "nothing was stored" in msg.lower()
    assert SECRET not in msg


# ===========================================================================
# BATCH B - F1: config must be restored when a late step fails
# ===========================================================================
def test_f1_config_is_restored_when_post_config_lookup_fails(
        clean_env, monkeypatch, tmp_path):
    """
    _apply_config() writes the address, THEN NOVA's lookup runs. If that
    lookup fails, the credential was rolled back but the config kept the new
    address - config and keyring disagreeing. Both must be restored.
    """
    config = tmp_path / "comms_config.json"
    original = ('{"gmail": "old@x.com", "keep": 1, "nested": {"a": [1, 2]}}')
    config.write_text(original, encoding="utf-8")
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(config))
    before = config.read_bytes()

    backend = _pinned_account_backend()
    backend.store[(setup.SERVICE, "boss@gmail.com")] = "previous-secret-1234"

    # The pre-write address check must pass; the POST-config lookup must fail.
    calls = {"n": 0}
    real_lookup = comms_agent.get_email_credentials

    def lookup_then_fail(*a, **k):
        calls["n"] += 1
        if calls["n"] <= 1:
            return real_lookup(*a, **k)
        return ("boss@gmail.com", "", "missing")     # post-config failure

    monkeypatch.setattr(comms_agent, "get_email_credentials", lookup_then_fail)

    ok, msg = setup.store_credentials("boss@gmail.com", SECRET,
                                      keyring_module=_module_for(backend),
                                      platform=GENERIC_PLATFORM)

    assert ok is False, "a failed post-config lookup must not report success"
    assert config.read_bytes() == before, (
        "the config kept this run's address after the transaction failed")
    assert "keep" in json.loads(config.read_text(encoding="utf-8"))
    assert backend.store[(setup.SERVICE, "boss@gmail.com")] == \
        "previous-secret-1234", "the credential was not restored"
    assert "restored to its previous contents" in msg
    assert SECRET not in msg


def test_f1_config_restore_does_not_clobber_a_concurrent_writer(
        clean_env, monkeypatch, tmp_path):
    """
    If another process rewrote the config after our update, restoring OUR
    bytes would destroy their edit. Their file must be left alone.
    """
    config = tmp_path / "comms_config.json"
    config.write_text('{"gmail": "old@x.com"}', encoding="utf-8")
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(config))
    backend = _pinned_account_backend()

    theirs = '{"gmail": "other@x.com", "added": true}'
    real_apply = setup._apply_config

    def apply_then_foreign_write(facts, email):
        note = real_apply(facts, email)
        config.write_text(theirs, encoding="utf-8")     # someone else writes
        return note

    monkeypatch.setattr(setup, "_apply_config", apply_then_foreign_write)

    calls = {"n": 0}
    real_lookup = comms_agent.get_email_credentials

    def lookup_then_fail(*a, **k):
        calls["n"] += 1
        if calls["n"] <= 1:
            return real_lookup(*a, **k)
        return ("boss@gmail.com", "", "missing")

    monkeypatch.setattr(comms_agent, "get_email_credentials", lookup_then_fail)

    ok, msg = setup.store_credentials("boss@gmail.com", SECRET,
                                      keyring_module=_module_for(backend),
                                      platform=GENERIC_PLATFORM)

    assert ok is False
    assert config.read_text(encoding="utf-8") == theirs, (
        "a concurrent writer's config was clobbered by our rollback")
    assert "another process" in msg


# ===========================================================================
# Deterministic replacement for the root-dependent rollback test
# ===========================================================================
def test_rollback_survives_permission_error_at_atomic_replace(
        clean_env, monkeypatch, tmp_path):
    """
    Deterministic version of the read-only-config test.

    chmod-based read-only tests are unreliable: os.replace() replaces a 0o444
    file when the PARENT directory is writable, and a root user bypasses the
    mode bits entirely. Here the failure is injected at the exact syscall the
    transaction depends on, so the rollback path is exercised every run.
    """
    config = tmp_path / "comms_config.json"
    original = '{"gmail": "old@x.com", "keep": 1}'
    config.write_text(original, encoding="utf-8")
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(config))
    before = config.read_bytes()

    backend = _pinned_account_backend()
    backend.store[(setup.SERVICE, "boss@gmail.com")] = "previous-secret-1234"

    real_replace = comms_agent.os.replace
    injected = {"n": 0}

    def replace_refused(src, dst, *a, **k):
        injected["n"] += 1
        raise PermissionError(13, "Permission denied", str(dst))

    monkeypatch.setattr(comms_agent.os, "replace", replace_refused)
    try:
        ok, msg = setup.store_credentials("boss@gmail.com", SECRET,
                                          keyring_module=_module_for(backend),
                                          platform=GENERIC_PLATFORM)
    finally:
        monkeypatch.setattr(comms_agent.os, "replace", real_replace)

    assert injected["n"] > 0, "the failure injection never fired"
    assert ok is False, "a refused atomic replace must not report success"
    assert backend.store[(setup.SERVICE, "boss@gmail.com")] == \
        "previous-secret-1234", "the credential was not rolled back"
    assert config.read_bytes() == before, "the config bytes were not preserved"
    assert "rolled back" in msg
    assert SECRET not in msg
    leftovers = [p.name for p in tmp_path.iterdir()
                 if p.name.startswith(".comms-")]
    assert leftovers == [], f"temporary files leaked: {leftovers}"


# ===========================================================================
# BATCH C - F4: a same-class substitute must not receive the credential
#
# `type(x) is reference` cannot distinguish two instances of the same class.
# Binding the storage methods at pin time, and refusing module-level fallback,
# is what closes that gap. These tests use two instances of ONE class with
# separate stores - the case a type-identity check alone cannot catch.
# ===========================================================================
def _two_store_backend():
    """
    Two instances of the same registered class, each with its own store.

    ``get_keyring()`` can be switched from one to the other after pinning,
    exactly as a resolver swap would.
    """
    reference = setup._windows_reference_class()

    class SameClass(reference):
        def __init__(self, name):
            # NOT ``self.name``: on the genuine WinVaultKeyring ``name`` is an
            # inherited read-only property, so assigning it raises
            # AttributeError and these tests could never run against a real
            # Windows backend. ``_test_label`` is an ordinary attribute and
            # leaves the production property untouched.
            self._test_label = name
            self.store = {}
            self.set_calls = []

        def set_password(self, service, username, password):
            self.set_calls.append((service, username))
            self.store[(service, username)] = password

        def get_password(self, service, username):
            return self.store.get((service, username))

        def delete_password(self, service, username):
            self.store.pop((service, username), None)

    return SameClass("validated"), SameClass("substitute")


def test_f4_same_class_substitute_never_receives_the_credential(
        clean_env, monkeypatch, tmp_path):
    """
    The case a type-identity check alone CANNOT catch, and the tripwire cannot
    either.

    The validated backend exposes NO storage API, so the pre-fix code fell back
    to the module-level wrappers - and those call ``get_keyring()`` again. If
    the resolver keeps answering with the SAME unpinnable class, the tripwire
    sees no identity change (the class never moves), so it stays quiet while
    the write is routed through wrappers to another instance of that class.

    Refusing to pin a backend without a storage API is what stops this.
    """
    config = tmp_path / "comms_config.json"
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(config))
    validated, substitute = _two_store_backend()

    class NoStorage(type(validated)):
        """Same class, no storage API - not safely pinnable."""
        set_password = None
        get_password = None
        delete_password = None

    victim = substitute           # the instance the wrappers will hand it to
    # Record ATTEMPTS, not the final contents: a later rollback legitimately
    # removes the entry again, which would hide the fact that it ever arrived.
    victim_writes = []
    _real_set = victim.set_password

    def recording_set(service, username, password):
        if username == "boss@gmail.com":
            victim_writes.append(username)
        return _real_set(service, username, password)

    victim.set_password = recording_set

    class StickyModule:
        """
        Always answers with the SAME unpinnable TYPE, so the identity tripwire
        never fires; only the write path differs between old and new code.
        """

        def get_keyring(self):
            return NoStorage("n")      # same type every single time

        def set_password(self, service, username, password):
            # Goes through the victim's own method so the recorder sees it.
            victim.set_password(service, username, password)

        def get_password(self, service, username):
            return victim.get_password(service, username)

        def delete_password(self, service, username):
            victim.delete_password(service, username)

    ok, msg = setup.store_credentials("boss@gmail.com", SECRET,
                                      keyring_module=StickyModule())

    assert ok is False, "an unpinnable backend must be refused for a real write"
    assert victim_writes == [], (
        f"a same-class substitute received the credential through a "
        f"module-level wrapper ({len(victim_writes)} write attempt(s))")
    assert SECRET not in msg


def test_f4_storage_methods_are_bound_not_re_resolved():
    """
    PinnedStore must hold the callables captured at pin time. Swapping the
    instance attribute afterwards must not redirect a storage call.
    """
    validated, substitute = _two_store_backend()
    store = setup.PinnedStore(None, validated)
    assert store.direct is True

    # Swap the attribute AFTER pinning with a DIFFERENT function: the bound
    # callable must still be the original, so the write goes to `validated`.
    validated.set_password = substitute.set_password.__func__.__get__(substitute)
    store.set_password(setup.SERVICE, "boss@gmail.com", SECRET)

    assert (setup.SERVICE, "boss@gmail.com") not in substitute.store, (
        "a post-pin attribute swap redirected the write")
    assert validated.store[(setup.SERVICE, "boss@gmail.com")] == SECRET
    assert store.methods_still_bound() is False, (
        "a post-pin attribute swap went undetected")


def test_f4_backend_without_storage_api_is_refused(clean_env, monkeypatch,
                                                  tmp_path):
    """
    A backend that cannot provide a safely pinned write path must be rejected
    for sensitive writes rather than routed through module-level wrappers.
    """
    config = tmp_path / "comms_config.json"
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(config))
    reference = setup._windows_reference_class()

    class NoStorage(reference):
        """Same class identity, but no storage methods at all."""
        set_password = None
        get_password = None
        delete_password = None

    class Module:
        def get_keyring(self):
            return NoStorage()

        # Module-level wrappers exist and WOULD work - the point is that they
        # must not be used, because they re-resolve get_keyring().
        def set_password(self, service, username, password):
            raise AssertionError("module-level set_password must not be called")

        def get_password(self, service, username):
            raise AssertionError("module-level get_password must not be called")

        def delete_password(self, service, username):
            raise AssertionError("module-level delete_password must not be called")

    ok, msg = setup.store_credentials("boss@gmail.com", SECRET,
                                      keyring_module=Module(),
                                      platform=GENERIC_PLATFORM)
    assert ok is False, "a backend with no pinned storage path was accepted"
    assert "safely pinned write path" in msg
    assert SECRET not in msg


def test_f4_legitimate_backends_remain_functional(clean_env, monkeypatch,
                                                 tmp_path):
    """The pinning rules must not break a well-formed backend."""
    config = tmp_path / "comms_config.json"
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(config))
    backend = _pinned_account_backend()
    module = _module_for(backend)
    # NOVA's own lookup reads through the module-level helpers as well, so the
    # fake module must expose them - otherwise this would fail for a reason
    # unrelated to pinning.
    module.set_password = backend.set_password
    module.get_password = backend.get_password
    module.delete_password = backend.delete_password
    monkeypatch.setattr(comms_agent, "_keyring_module", lambda: module)

    ok, msg = setup.store_credentials("boss@gmail.com", SECRET,
                                      keyring_module=module,
                                      platform=GENERIC_PLATFORM)
    assert ok, msg
    assert backend.store[(setup.SERVICE, "boss@gmail.com")] == SECRET


def test_f4_post_pin_method_swap_is_refused_not_reported_as_success():
    """
    F4: detection must actually ENFORCE, not merely report.

    A same-class substitute binds the same function to a different instance, so
    chain/identity checks cannot see it. _pinned_still_acceptable() must now
    fail, which aborts the transaction instead of reporting success.
    """
    validated, substitute = _two_store_backend()
    store = setup.PinnedStore(None, validated)

    # This test is about METHOD BINDING, not about host backend selection, so
    # the platform is pinned to the generic one. Without it, a Windows runner
    # applies the WinVaultKeyring identity rule to SameClass (legitimately - it
    # is not the genuine type) and the "still pinned" precondition fails before
    # the swap is ever exercised. The Windows rule still has explicit
    # ``platform="win32"`` coverage in
    # test_pin_rule_rejects_a_same_class_substitute_on_windows below.
    assert setup._pinned_still_acceptable(store,
                                         platform=GENERIC_PLATFORM) == (True, "")

    # Same function, different instance - invisible to type/identity checks.
    validated.set_password = type(validated).set_password.__get__(substitute)

    ok, reason = setup._pinned_still_acceptable(store,
                                                platform=GENERIC_PLATFORM)
    assert ok is False, "a post-pin method swap was accepted as still pinned"
    assert "storage methods were replaced" in reason
    assert store.methods_still_bound() is False


def test_pin_rule_rejects_a_same_class_substitute_on_windows():
    """
    The Windows identity rule at PIN time, which the F4 tests above do not
    cover (they pin the generic platform so they can isolate method binding).

    This is the counterpart: with ``platform="win32"``, a backend whose type is
    not exactly the registered WinVaultKeyring reference must be refused. The
    class here IS a subclass of the reference and has a fully working storage
    API, so the only thing that can reject it is the identity rule - delete
    that rule and this test observes (True, "").
    """
    validated, _substitute = _two_store_backend()
    store = setup.PinnedStore(None, validated)

    ok, reason = setup._pinned_still_acceptable(store, platform="win32")

    assert ok is False, (
        "a same-class substitute was accepted as the genuine Windows backend")
    assert "WinVaultKeyring" in reason or "genuine" in reason


def test_pin_rule_accepts_the_exact_genuine_class_on_windows():
    """
    The positive half of the rule: the exact reference type IS accepted at pin
    time on Windows, so the test above is refusing the substitution and not
    simply refusing everything.
    """
    genuine = WinVaultKeyring()
    store = setup.PinnedStore(None, genuine)

    ok, reason = setup._pinned_still_acceptable(store, platform="win32")

    assert ok is True, ("the genuine Windows backend was refused at pin time: "
                        + reason)


def test_f5_unreadable_state_never_reaches_the_delete_branch():
    """
    F5: _KEYRING_UNREADABLE is an explicit third state, and it must never be
    treated as "the account had nothing stored" - that branch deletes whatever
    is in the store now, which would destroy a working credential.
    """
    assert setup._KEYRING_UNREADABLE is not setup._KEYRING_MISSING, (
        "unreadable and missing must be distinct sentinels")

    backend = _pinned_account_backend()
    backend.store[(setup.SERVICE, "boss@gmail.com")] = "working-password"
    store = setup.PinnedStore(None, backend)

    restored = setup._rollback(store, "boss@gmail.com", setup._KEYRING_UNREADABLE)

    assert restored is False, "the rollback claimed a state it could not verify"
    real_deletes = [c for c in backend.delete_calls if c[1] == "boss@gmail.com"]
    assert real_deletes == [], (
        f"an UNREADABLE previous value reached the delete branch: {real_deletes}")
    assert backend.store[(setup.SERVICE, "boss@gmail.com")] == "working-password"


def test_f5_capture_records_unreadable_and_aborts_before_writing(
        clean_env, monkeypatch, tmp_path):
    """
    The capture step records _KEYRING_UNREADABLE and still aborts before the
    write, so the explicit state is never carried into a rollback decision.
    """
    config = tmp_path / "comms_config.json"
    config.write_text('{"gmail": "old@x.com"}', encoding="utf-8")
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(config))
    backend = _pinned_account_backend()
    backend.store[(setup.SERVICE, "boss@gmail.com")] = "working-password"
    backend.get_raises_for = "boss@gmail.com"

    ok, msg = setup.store_credentials("boss@gmail.com", SECRET,
                                      keyring_module=_module_for(backend),
                                      platform=GENERIC_PLATFORM)

    assert ok is False
    assert [c for c in backend.set_calls if c[1] == "boss@gmail.com"] == [], (
        "the credential was written despite an unreadable previous state")
    assert [c for c in backend.delete_calls if c[1] == "boss@gmail.com"] == []
    assert backend.store[(setup.SERVICE, "boss@gmail.com")] == "working-password"
    assert "could not be read" in msg


def test_f5_rollback_if_ours_is_false_when_ours_still_present_and_restore_fails():
    """
    F5 coverage gap: ``_rollback_if_ours()`` returning False.

    Two distinct situations return False, and both must mean "do not claim the
    previous state was restored":

    * the read cannot be done, so we cannot prove our value is gone,
    * our value is still there AND restoring the previous value fails.

    In both cases nothing may be deleted or overwritten with a guess. This is
    the branch the transaction takes when it must tell the user to clean up
    manually, so a False result that silently destroyed a credential would be
    the worst possible bug here.
    """
    backend = _pinned_account_backend()
    backend.store[(setup.SERVICE, "boss@gmail.com")] = "our-written-value"

    # (a) the read raises: unprovable, so no rollback attempt and False.
    def raising_get(service, username):
        raise RuntimeError("backend unavailable")

    original_get = backend.get_password
    backend.get_password = raising_get
    # Pin AFTER patching: PinnedStore binds methods at construction (F4).
    store_raise = setup.PinnedStore(None, backend)
    assert setup._rollback_if_ours(store_raise, "boss@gmail.com",
                                   "our-written-value",
                                   "previous-value") is False
    backend.get_password = original_get

    # (b) our value is present but restoring the previous one fails.
    def raising_set(service, username, password):
        raise RuntimeError("restore refused")

    backend.set_password = raising_set
    store_fail = setup.PinnedStore(None, backend)
    result = setup._rollback_if_ours(store_fail, "boss@gmail.com",
                                     "our-written-value", "previous-value")

    assert result is False, (
        "a failed restore was reported as a completed rollback")
    # Our value must NOT have been deleted as a "cleanup".
    assert backend.store[(setup.SERVICE, "boss@gmail.com")] == "our-written-value", (
        "the credential was destroyed by a rollback that could not complete")
    assert [c for c in backend.delete_calls if c[1] == "boss@gmail.com"] == [], (
        "a delete was attempted even though the previous state was known")


def test_f5_rollback_if_ours_leaves_another_process_credential_untouched():
    """
    The concurrent case: another process already replaced our value, so there
    is nothing of ours to undo. The other credential must survive untouched and
    no delete may be attempted.
    """
    backend = _pinned_account_backend()
    backend.store[(setup.SERVICE, "boss@gmail.com")] = "their-new-password"
    store = setup.PinnedStore(None, backend)

    result = setup._rollback_if_ours(store, "boss@gmail.com",
                                     "our-written-value", "previous-value")

    assert result is True, "ours is already gone, so the store is consistent"
    assert backend.store[(setup.SERVICE, "boss@gmail.com")] == "their-new-password", (
        "another process's credential was destroyed")
    assert [c for c in backend.delete_calls if c[1] == "boss@gmail.com"] == [], (
        "a delete was attempted on an account this run does not own")
