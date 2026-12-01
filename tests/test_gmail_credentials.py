"""SEC-04: Gmail credentials must not be required in plaintext config."""
import json
import pathlib
import sys
import types

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

import comms_agent


REPO = pathlib.Path(__file__).resolve().parent.parent
SECRET = "abcd efgh ijkl mnop"


@pytest.fixture
def empty_config(tmp_path, monkeypatch):
    cfg = tmp_path / "comms_config.json"
    cfg.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(comms_agent, "CONFIG_PATH", str(cfg))
    monkeypatch.setattr(comms_agent, "CONTACTS_PATH", str(tmp_path / "contacts.json"))
    for key in (comms_agent.ENV_EMAIL_KEYS + comms_agent.ENV_PASSWORD_KEYS):
        monkeypatch.delenv(key, raising=False)
    # no OS keyring in tests
    monkeypatch.setattr(comms_agent, "_keyring_module", lambda: None)
    return cfg


def test_missing_credentials(empty_config):
    email, password, source = comms_agent.get_email_credentials()
    assert source == "missing"
    assert password == ""
    out = comms_agent.send_email({"to": "a@b.co", "body": "hi"})
    low = out.lower()
    assert "secure setup" in low, out
    assert "setup_gmail_keyring.py" in out
    assert "novA_gmail_app_password".lower() in low


def test_env_credentials_take_priority(empty_config, monkeypatch):
    empty_config.write_text(json.dumps({"gmail": "file@example.com",
                                        "app_password": "file-password"}), encoding="utf-8")
    monkeypatch.setenv("NOVA_GMAIL_ADDRESS", "env@example.com")
    monkeypatch.setenv("NOVA_GMAIL_APP_PASSWORD", SECRET)
    email, password, source = comms_agent.get_email_credentials()
    assert (email, password, source) == ("env@example.com",
                                         SECRET.replace(" ", ""), "env")


def test_password_spaces_are_stripped(empty_config, monkeypatch):
    monkeypatch.setenv("NOVA_GMAIL_ADDRESS", "env@example.com")
    monkeypatch.setenv("NOVA_GMAIL_APP_PASSWORD", "aaaa bbbb cccc dddd")
    _, password, _ = comms_agent.get_email_credentials()
    assert password == "aaaabbbbccccdddd"


def test_legacy_plaintext_config_password_is_ignored(empty_config):
    """
    Phase 1B Issue 1: a plaintext app_password must never authenticate.

    The address is still read (it is not a secret), but the password is not
    returned, the source is "missing", and the file is left byte-for-byte.
    """
    import warnings
    empty_config.write_text(json.dumps({"gmail": "old@example.com",
                                        "app_password": "legacypass1234"}),
                            encoding="utf-8")
    before = empty_config.read_bytes()
    comms_agent._reset_plaintext_warning()
    email, password, source = comms_agent.get_email_credentials()
    assert email == "old@example.com"
    assert password == ""
    assert source == "missing"
    assert empty_config.read_bytes() == before, "legacy key must not be deleted"


def test_keyring_used_when_env_absent(empty_config, monkeypatch):
    empty_config.write_text(json.dumps({"gmail": "kr@example.com"}), encoding="utf-8")

    class FakeKeyring:
        @staticmethod
        def get_password(service, user):
            assert service == comms_agent.KEYRING_SERVICE
            assert user == "kr@example.com"
            return "keyringpass"

    monkeypatch.setattr(comms_agent, "_keyring_module", lambda: FakeKeyring)
    email, password, source = comms_agent.get_email_credentials()
    assert (email, password, source) == ("kr@example.com", "keyringpass", "keyring")


def test_invalid_config_json_is_safe(empty_config):
    empty_config.write_text("{not json", encoding="utf-8")
    email, password, source = comms_agent.get_email_credentials()
    assert source == "missing"
    assert password == ""


class RecordingWinVault:
    """
    A WinVaultKeyring-shaped backend with real storage and a call log.

    Phase 1B / Stage 3: setup_email() now delegates to the authoritative writer,
    which validates the backend by exact type identity. The test therefore has
    to provide a backend whose identity is the one the policy accepts - not a
    duck-typed object with a set_password method. Nothing here is stubbed out of
    the way; the whole transaction really runs.
    """

    def __init__(self):
        self.store = {}
        self.calls = []

    def set_password(self, service, username, password):
        self.calls.append(("set", service, username))
        self.store[(service, username)] = password

    def get_password(self, service, username):
        self.calls.append(("get", service, username))
        return self.store.get((service, username))

    def delete_password(self, service, username):
        self.calls.append(("delete", service, username))
        self.store.pop((service, username), None)


RecordingWinVault.__module__ = "keyring.backends.Windows"
RecordingWinVault.__name__ = "WinVaultKeyring"


@pytest.fixture
def authoritative_keyring(monkeypatch):
    """
    Install a backend the authoritative writer can actually pin.

    ``register_windows_backend_standin`` supplies the reference class the
    identity check compares against (Linux cannot import the real Windows
    module). It is the same ``type(x) is reference`` test, not a text match.
    """
    import setup_gmail_keyring as setup_module
    setup_module.register_windows_backend_standin(RecordingWinVault)

    backend = RecordingWinVault()
    module = types.SimpleNamespace(
        get_keyring=lambda: backend,
        set_password=backend.set_password,
        get_password=backend.get_password,
        delete_password=backend.delete_password,
    )
    monkeypatch.setattr(comms_agent, "_keyring_module", lambda: module)
    monkeypatch.setattr(setup_module, "_keyring", lambda: module)
    yield backend
    setup_module.register_windows_backend_standin(None)


def test_setup_email_prefers_keyring(empty_config, authoritative_keyring):
    """
    Stage 1/2: the production tool path stores through the authoritative writer.
    """
    out = comms_agent.setup_email({"email": "me@example.com",
                                   "app_password": SECRET})

    assert "setup ho gaya" in out.lower(), out
    assert authoritative_keyring.store[
        (comms_agent.KEYRING_SERVICE, "me@example.com")] == SECRET.replace(" ", "")
    cfg = json.loads(empty_config.read_text(encoding="utf-8"))
    assert cfg["gmail"] == "me@example.com"
    assert "app_password" not in cfg, "setup_email must never write plaintext"
    assert SECRET not in empty_config.read_text(encoding="utf-8")
    assert SECRET not in out


def test_setup_email_fails_safely_without_a_credential_store(empty_config):
    """
    Phase 1B Issue 1: no keyring -> fail, never write the password to disk.
    """
    before = empty_config.read_bytes()
    out = comms_agent.setup_email({"email": "me@example.com",
                                   "app_password": SECRET})

    # Refusal wording follows the authoritative writer; the substance is
    # asserted below: nothing written, no plaintext, actionable hint.
    assert "nahi hua" in out.lower() or "not installed" in out.lower()
    assert "setup_gmail_keyring.py" in out          # actionable
    # nothing at all was written - not even the address
    assert empty_config.read_bytes() == before
    assert "app_password" not in json.loads(empty_config.read_text(encoding="utf-8"))
    # and the secret is not echoed in any form
    assert SECRET not in out
    assert SECRET.replace(" ", "") not in out


def test_setup_email_validates_before_any_side_effect(empty_config,
                                                      authoritative_keyring):
    """
    Stage 1: a caller that bypasses the CLI must still be validated.

    The old setup_email() only checked "longer than 10 characters", so a
    17-character account password reached the backend. The authoritative
    validator rejects it before the pin, the probe or any write.
    """
    before = empty_config.read_bytes()
    out = comms_agent.setup_email({"email": "me@example.com",
                                   "app_password": "not-an-app-password"})

    assert "nahi hua" in out.lower() or "invalid" in out.lower()
    assert authoritative_keyring.calls == [], "a rejected input touched the backend"
    assert authoritative_keyring.store == {}
    assert empty_config.read_bytes() == before
    assert "not-an-app-password" not in out


def test_setup_email_does_not_claim_success_when_env_password_wins(
        empty_config, authoritative_keyring, monkeypatch):
    """
    Stage 1: an environment password outranks the credential store.

    The run must not claim the supplied password was saved to the keyring, must
    name the source NOVA will actually use, and must not write anything.
    """
    monkeypatch.setenv("NOVA_GMAIL_APP_PASSWORD", "environmentpassword1")
    before = empty_config.read_bytes()

    out = comms_agent.setup_email({"email": "me@example.com",
                                   "app_password": SECRET})

    lowered = out.lower()
    assert "setup ho gaya" not in lowered, "an env-backed run must not read as saved"
    assert "save" in lowered or "nahi" in lowered
    assert "nova_gmail_app_password" in lowered, "the winning source must be named"
    # Assert the DEDICATED env-branch wording, not just any refusal: without
    # this the test also passed when the branch was deleted, because a later
    # step happened to refuse for a different reason. Mutation M9 caught that.
    assert "priority" in lowered or "wahi use hoga" in lowered, (
        "setup_email must explain that the environment source wins, in its own "
        f"branch - got: {out!r}")
    assert "keyring entry nahi" in lowered or "keyring mein bhi nahi" in lowered, (
        "setup_email must state plainly that nothing was stored in the keyring")
    assert "keyring" in lowered
    # the recommended recovery must be present
    assert "setup_gmail_keyring.py" in lowered
    # nothing was stored and nothing was written
    assert authoritative_keyring.store == {}
    assert empty_config.read_bytes() == before
    assert SECRET not in out


def test_setup_email_preserves_previous_credential_when_config_write_fails(
        empty_config, authoritative_keyring, monkeypatch):
    """
    Stage 2 / Finding 2E: the most damaging sub-defect.

    A routine re-run whose config write fails used to overwrite a working
    credential and leave the old value unrecoverable. The transaction must roll
    back to the previous credential and refuse to report success.
    """
    account = (comms_agent.KEYRING_SERVICE, "me@example.com")
    authoritative_keyring.store[account] = "previousvalidpwd1"
    authoritative_keyring.calls.clear()

    monkeypatch.setattr(comms_agent, "_save_json", lambda *a, **k: False)

    out = comms_agent.setup_email({"email": "me@example.com",
                                   "app_password": SECRET})

    assert "nahi hua" in out.lower(), out
    assert authoritative_keyring.store[account] == "previousvalidpwd1", \
        "the previously working credential was destroyed"
    assert SECRET not in out


def test_setup_email_refuses_when_environment_address_differs(
        empty_config, authoritative_keyring, monkeypatch):
    """
    Stage 2 / Finding 2F: a credential filed under an address NOVA will never
    resolve is an orphan. The writer must refuse instead of creating one.
    """
    monkeypatch.setenv("NOVA_GMAIL_ADDRESS", "env@example.com")

    out = comms_agent.setup_email({"email": "typed@example.com",
                                   "app_password": SECRET})

    assert "nahi hua" in out.lower()
    assert authoritative_keyring.store == {}, "an orphan credential was created"
    assert SECRET not in out


def test_setup_email_preserves_other_config_keys(empty_config):
    empty_config.write_text(json.dumps({"wa_call_names": ["Pinkesh"],
                                        "wa_call_button_offsets": {"voice": [1, 2]}}),
                            encoding="utf-8")
    comms_agent.setup_email({"email": "me@example.com", "app_password": SECRET})
    cfg = json.loads(empty_config.read_text(encoding="utf-8"))
    assert cfg["wa_call_names"] == ["Pinkesh"]
    assert cfg["wa_call_button_offsets"] == {"voice": [1, 2]}


def test_redaction_handles_spacing_variants(empty_config):
    for variant in (SECRET, SECRET.replace(" ", "")):
        out = comms_agent.redact_secrets("boom " + variant, SECRET)
        assert variant not in out
        assert "[redacted]" in out


def test_auth_error_mentions_source_not_secret(empty_config, monkeypatch):
    monkeypatch.setenv("NOVA_GMAIL_ADDRESS", "me@example.com")
    monkeypatch.setenv("NOVA_GMAIL_APP_PASSWORD", SECRET)

    import smtplib

    def boom(*a, **k):
        raise smtplib.SMTPAuthenticationError(535, b"bad credentials")

    monkeypatch.setattr(smtplib, "SMTP_SSL", boom)
    out = comms_agent.send_email({"to": "a@b.co", "body": "hi"})
    assert "login fail" in out.lower()
    assert "env" in out.lower()
    assert SECRET.replace(" ", "") not in out


def test_secret_files_are_gitignored():
    ignored = (REPO / ".gitignore").read_text(encoding="utf-8-sig")
    assert "comms_config.json" in ignored
    assert ".env" in ignored


def test_example_config_does_not_advertise_a_plaintext_password():
    """
    Stage 4: the example file used to invite users to fill in app_password with
    a "plaintext fallback" that no longer exists. Its guidance must match the
    code's real behaviour.
    """
    example = json.loads((REPO / "comms_config.example.json").read_text(encoding="utf-8"))
    comment = example.get("_comment", "").lower()
    assert "ignored" in comment or "never read" in comment
    assert "plaintext fallback" not in comment
    assert example.get("app_password", "") == ""


def test_no_secret_in_example_config():
    example = json.loads((REPO / "comms_config.example.json").read_text(encoding="utf-8"))
    assert "your_email@gmail.com" in str(example.get("gmail", ""))
    assert example.get("app_password", "") == "", "example must not carry a fake secret"


def test_comms_agent_does_not_print_credentials():
    src = (REPO / "comms_agent.py").read_text(encoding="utf-8")
    for line in src.splitlines():
        low = line.strip().lower()
        if low.startswith("print") or "_wa_print(" in low:
            assert "app_password" not in low, "possible credential log: " + line
            assert "cfg.get(\"app_password\")" not in low


# ===========================================================================
# BATCH D - F8: no instructions to persist an App Password in the environment
# ===========================================================================
def _readme_text():
    root = pathlib.Path(__file__).resolve().parent.parent
    return (root / "README.md").read_text(encoding="utf-8")


def test_f8_readme_does_not_tell_users_to_setx_the_app_password():
    """
    `setx NOVA_GMAIL_APP_PASSWORD` writes the secret into the user's persistent
    environment (registry), readable by anything running as that user and
    inherited by child processes - strictly weaker than Credential Manager.
    """
    text = _readme_text()
    lowered = text.lower()
    assert "setx nova_gmail_app_password" not in lowered, (
        "the README still instructs users to persist the App Password with setx")
    # No `setx` at all on a line that mentions the password variable.
    for line in text.splitlines():
        if "nova_gmail_app_password" in line.lower():
            assert "setx" not in line.lower(), (
                f"README line still uses setx for the App Password: {line!r}")


def test_f8_readme_still_recommends_credential_manager():
    """Removing the setx guidance must not remove the recommended path."""
    lowered = _readme_text().lower()
    assert "credential manager" in lowered
    assert "keyring" in lowered


def test_f8_readme_does_not_present_env_as_equivalent_to_credential_manager():
    # Strip markdown emphasis/newlines so the assertion is about meaning, not
    # formatting.
    plain = " ".join(_readme_text().replace("*", " ").split()).lower()
    assert "not equivalent" in plain, (
        "the README must not present the environment as equivalent to the "
        "credential store")


# ===========================================================================
# BATCH D - F9: the broad *.npy ignore rule is gone
# ===========================================================================
def test_f9_gitignore_has_no_broad_npy_rule():
    root = pathlib.Path(__file__).resolve().parent.parent
    lines = [ln.strip() for ln in (root / ".gitignore").read_text(
        encoding="utf-8").splitlines()]
    assert "*.npy" not in lines, (
        "the blanket *.npy rule is back; it hides legitimate NumPy artifacts")
    assert "boss_voice.npy" in lines, (
        "the specific voice-profile rule must be kept")
    assert "*.npy.tmp-*" in lines, "the migration temp rule must be kept"
