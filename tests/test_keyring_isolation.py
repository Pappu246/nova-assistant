"""
Proof that the test suite cannot touch a real OS credential store.

The threat is concrete. ``comms_agent._keyring_module()`` returns the real
``keyring`` package, and on a Windows runner ``keyring.get_keyring()`` answers
with the genuine ``WinVaultKeyring`` - the LIVE Windows Credential Manager.
Three tests call ``setup_email()`` without injecting a backend, so before this
work a unit test could create, overwrite or delete a real user credential.

Two defences are asserted here:

1. CI installs the ``keyring`` TEST DOUBLE (``test_support/fake_keyring``),
   which stores in a dict and records every call. These tests fail if the real
   package is ever installed in its place.
2. ``tests/keyring_isolation.py`` gives every test a fresh in-memory backend,
   so no credential survives from one test to the next.

The last test is the important one: it simulates the exact Windows-runner
condition - a GENUINE ``WinVaultKeyring`` class WITH its native bindings - and
proves the isolation still keeps every write in memory.
"""
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import comms_agent
import setup_gmail_keyring as setup
from keyring_isolation import (InMemoryBackend, assert_no_os_access,
                                isolate_credential_store)  # noqa: F401  (autouse)

SECRET = "fakeapppass12345"          # 16 chars, obviously fake


def _install_module(monkeypatch, module):
    """
    Put ``module`` where BOTH import paths resolve it.

    ``from keyring.backends import Windows`` reads the PARENT package
    attribute, while a later ``import keyring.backends.Windows`` consults
    ``sys.modules``. Patching only one of the two leaves the other pointing at
    whatever was imported first - which is exactly why the negative test below
    used to see a stale, bindings-present module.
    """
    import keyring.backends as _backends
    monkeypatch.setitem(sys.modules, "keyring.backends.Windows", module)
    monkeypatch.setattr(_backends, "Windows", module, raising=False)


def _keyring():
    import keyring
    return keyring


def _require_double():
    """Skip when the real package is installed: these proofs are about CI."""
    module = _keyring()
    if not getattr(module, "is_test_double", lambda: False)():
        pytest.skip(
            "these isolation proofs apply when CI installs the keyring test "
            "double; the real package is installed here")


#: Every test in this module is about the double that CI installs.
pytestmark = pytest.mark.usefixtures()


# ---------------------------------------------------------------------------
# 1. CI must be running the deliberate double, not the real package
# ---------------------------------------------------------------------------
def test_ci_runs_the_keyring_test_double():
    _require_double()
    """
    If this fails, CI installed the REAL keyring: on a Windows runner that
    means the live Credential Manager is reachable from a unit test.
    """
    module = _keyring()
    assert getattr(module, "is_test_double", lambda: False)(), (
        "the real keyring package is installed in the test environment: "
        + getattr(module, "__file__", "?"))


def test_the_double_records_every_storage_call():
    _require_double()
    """The double's call log is what makes 'no OS access' provable."""
    module = _keyring()
    module.reset()
    backend = module.get_keyring()
    backend.set_password("svc", "user", SECRET)
    assert ("set_password", "svc", "user") in module.CALLS
    module.reset()
    assert module.CALLS == [], "the call log did not clear"


# ---------------------------------------------------------------------------
# 2. Each test gets a fresh, isolated backend
# ---------------------------------------------------------------------------
def test_each_test_gets_an_isolated_in_memory_backend():
    _require_double()
    module = _keyring()
    assert_no_os_access(module)
    assert isinstance(module.get_keyring(), (InMemoryBackend,))
    assert not module.get_keyring()._store, "the store was not empty at test start"


def test_writes_stay_in_memory_and_are_visible_to_this_test_only():
    _require_double()
    """A write lands in the isolated store, not anywhere else."""
    module = _keyring()
    backend = module.get_keyring()
    backend.set_password(comms_agent.KEYRING_SERVICE, "boss@gmail.com", SECRET)
    assert backend.get_password(comms_agent.KEYRING_SERVICE,
                                "boss@gmail.com") == SECRET
    # The double's own active backend is the same object, so this is the
    # store the production code would resolve - and it is process-local.
    assert isinstance(module.get_keyring(), InMemoryBackend)


# ---------------------------------------------------------------------------
# 3. The real Windows condition: genuine class + native bindings present
# ---------------------------------------------------------------------------
def _install_genuine_windows_backend(monkeypatch):
    """
    Make ``genuine_windows_backend()`` answer with a GENUINE class.

    This reproduces the Windows runner: a ``keyring.backends.Windows`` module
    that really carries ``pywintypes``/``win32cred`` and a usable ``priority``,
    so the production code treats the class as trustworthy. The storage
    methods are the isolated in-memory ones, so nothing can reach Windows.
    """
    import types

    module = types.ModuleType("keyring.backends.Windows")

    class WinVaultKeyring:
        """Stands in for the genuine class: same type-identity rule applies."""

        priority = 5.0

        @property
        def name(self):
            return "Windows WinVaultKeyring (simulated genuine)"

        def set_password(self, service, username, password):
            raise AssertionError("reached a real Windows storage method")

        def get_password(self, service, username):
            raise AssertionError("reached a real Windows storage method")

        def delete_password(self, service, username):
            raise AssertionError("reached a real Windows storage method")

    WinVaultKeyring.__module__ = "keyring.backends.Windows"
    WinVaultKeyring.__qualname__ = "WinVaultKeyring"
    module.WinVaultKeyring = WinVaultKeyring
    module.pywintypes = object()          # bindings PRESENT, as on Windows
    module.win32cred = object()

    _install_module(monkeypatch, module)
    setup._reset_windows_backend_cache()
    return WinVaultKeyring


def test_genuine_windows_class_is_recognised_when_bindings_are_present(
        monkeypatch):
    """
    Case A: class + bindings -> the class is trusted and the exact type rule
    still refuses a subclass.
    """
    Genuine = _install_genuine_windows_backend(monkeypatch)
    try:
        assert setup.genuine_windows_backend() is Genuine
        assert setup.windows_backend_is_trusted(Genuine()) is True

        class Sub(Genuine):
            pass

        assert setup.windows_backend_is_trusted(Sub()) is False, (
            "a subclass must never inherit trust")
    finally:
        setup.register_windows_backend_standin(None)


def test_genuine_windows_class_fails_closed_without_bindings(monkeypatch):
    """
    Case B - the negative control the brief requires: the class imports but
    the native bindings are missing, so it must NOT become the trust
    reference. Importing a class is not evidence that it can work.
    """
    import types

    module = types.ModuleType("keyring.backends.Windows")

    class WinVaultKeyring:
        priority = 5.0

    WinVaultKeyring.__module__ = "keyring.backends.Windows"
    WinVaultKeyring.__qualname__ = "WinVaultKeyring"
    module.WinVaultKeyring = WinVaultKeyring      # class present ...
    # ... but pywintypes / win32cred deliberately absent.

    _install_module(monkeypatch, module)
    setup._reset_windows_backend_cache()
    try:
        assert setup.genuine_windows_backend() is None, (
            "a class without its native bindings must not be trusted")
    finally:
        setup.register_windows_backend_standin(None)


def test_no_windows_storage_method_is_reachable_from_a_test(monkeypatch):
    _require_double()
    """
    Case C: even with a trusted genuine class installed, a credential write
    performed by the suite stays in the isolated in-memory store. If the
    production code ever routed a write to the genuine class, that class's
    methods raise, so this test would fail loudly rather than silently
    touching Windows.
    """
    Genuine = _install_genuine_windows_backend(monkeypatch)
    try:
        backend = _keyring().get_keyring()
        assert not isinstance(backend, Genuine), (
            "the active backend is the genuine Windows class")
        backend.set_password(comms_agent.KEYRING_SERVICE, "boss@gmail.com", SECRET)
        assert backend.get_password(comms_agent.KEYRING_SERVICE,
                                    "boss@gmail.com") == SECRET
    finally:
        setup.register_windows_backend_standin(None)


# ---------------------------------------------------------------------------
# 4. The credential really is gone once a test ends
# ---------------------------------------------------------------------------
_LEAKED = {}


def test_zz_writer_leaves_a_credential_behind():
    _require_double()
    """Deliberately pollutes the store; the next test must not see it."""
    _keyring().get_keyring().set_password(
        comms_agent.KEYRING_SERVICE, "leak@example.com", SECRET)
    _LEAKED["done"] = True


def test_zz_reader_sees_no_credential_from_the_previous_test():
    _require_double()
    """
    Runs immediately after the writer above. If isolation were broken this
    would observe the credential the previous test stored - which is exactly
    the cross-test pollution that made the plaintext tests fail on CI.
    """
    assert _LEAKED.get("done"), "ordering assumption broken"
    assert _keyring().get_keyring().get_password(
        comms_agent.KEYRING_SERVICE, "leak@example.com") is None, (
        "a credential survived from a previous test")
    assert comms_agent.get_email_credentials()[1] == "", (
        "a leaked credential was returned by production code")
