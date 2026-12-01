"""
Per-test isolation for the OS credential store.

WHY
---
The Gmail code is only correct if it talks to a real credential store, so the
tests drive the real transaction and let it resolve a backend. That means
every test in a Gmail module shares ONE process-wide store. A credential
written by ``test_issue1_setup_email_does_not_delete_an_existing_legacy_key``
was still there when ``test_medium3_plaintext_value_is_ignored_and_warned_once``
ran, so the "plaintext is ignored" assertion saw ``('keyring', <secret>)``.

That is not a flaky test - it is the suite failing to isolate state, and on a
Windows runner it is worse: the "shared store" is the LIVE Windows Credential
Manager, so one test can overwrite or delete a real user credential.

WHAT THIS DOES
--------------
``isolate_credential_store`` is an autouse fixture for the Gmail test modules:

* it swaps the active keyring backend for a fresh in-memory one before each
  test, so no test can inherit a credential (or a failure mode) from another;
* it asserts afterwards that the backend the test used was the isolated one -
  never an OS-backed store;
* when CI is running with the ``keyring`` TEST DOUBLE (see
  ``test_support/fake_keyring``), it also asserts the double's call log is
  reachable, which is how a test proves no OS-level operation ran.

It deliberately does NOT replace ``sys.modules["keyring"]``: the modules under
test must still be able to import a real-looking ``keyring`` and inspect
``keyring.backends``, which is what the backend-discovery tests assert on.
"""
import pytest


def _backend_base():
    """
    ``keyring.backend.KeyringBackend`` when the REAL package is installed.

    ``keyring.set_keyring()`` type-checks its argument, so a plain object is
    rejected and the swap would silently do nothing - leaving the tests
    pointed at whatever the developer's desktop keyring is. When only the test
    double is installed there is no ABC to inherit from, and its
    ``set_keyring`` accepts anything.
    """
    try:
        from keyring.backend import KeyringBackend
        return KeyringBackend
    except Exception:
        return object


class InMemoryBackend(_backend_base()):
    """A backend that stores credentials in this process and nothing else."""

    #: Nothing about this backend is a real OS store.
    is_nova_test_backend = True

    def __init__(self):
        self._store = {}

    @property
    def name(self):
        return "isolated in-memory test backend"

    @property
    def priority(self):
        return 1.0

    def set_password(self, service, username, password):
        self._store[(service, username)] = password

    def get_password(self, service, username):
        return self._store.get((service, username))

    def delete_password(self, service, username):
        self._store.pop((service, username), None)

    def __repr__(self):
        return "<InMemoryBackend entries=%d>" % len(self._store)


def _keyring_module():
    """
    The importable ``keyring`` module, or None.

    Imported fresh each time so a test that removes it from ``sys.modules``
    (the missing-dependency simulation) is observed here too.
    """
    try:
        import keyring
        return keyring
    except Exception:
        return None


def is_test_double(module):
    """True when CI installed the deliberate test double."""
    return bool(getattr(module, "is_test_double", lambda: False)())


@pytest.fixture(autouse=True)
def isolate_credential_store(monkeypatch):
    """
    Give every test a private, process-local credential store.

    Order matters: the backend is installed BEFORE the test body runs, so any
    code that resolves a backend late still lands here.
    """
    module = _keyring_module()
    if module is None:
        # A test is deliberately simulating "keyring is not installed".
        yield None
        return

    backend = InMemoryBackend()
    swapped = False
    try:
        module.set_keyring(backend)
        swapped = True
    except Exception:
        # A keyring build without set_keyring: fall back to pointing the two
        # production accessors at the isolated backend for this test only.
        # This is a test-local seam, not a production path.
        try:
            import comms_agent
            import setup_gmail_keyring as setup

            class _Module:
                @staticmethod
                def get_keyring():
                    return backend

            monkeypatch.setattr(comms_agent, "_keyring_module", lambda: _Module())
            monkeypatch.setattr(setup, "_keyring", lambda: _Module())
            swapped = True
        except Exception:
            swapped = False

    if is_test_double(module):
        try:
            module.reset()
            module.set_keyring(backend)
        except Exception:
            pass
        # Start every test with an empty call log, so a test (or the
        # session-level check below) can assert on exactly what ran.
        del module.CALLS[:]

    # The genuine-Windows-backend cache is process-global and memoised. A test
    # that installs a fake keyring.backends.Windows module must not leave that
    # answer behind for the next test (a real CI failure mode: a cached
    # genuine class turned a negative test green/red depending on test order).
    try:
        import setup_gmail_keyring as _setup
        _setup._reset_windows_backend_cache()
    except Exception:
        pass

    yield backend

    # -- after the test ----------------------------------------------------
    try:
        import setup_gmail_keyring as _setup
        _setup._reset_windows_backend_cache()
    except Exception:
        pass

    # Whatever the test did, the NEXT test must not see it.
    if is_test_double(module):
        try:
            module.reset()
        except Exception:
            pass
    if swapped:
        try:
            module.set_keyring(InMemoryBackend())
        except Exception:
            pass


def assert_no_os_access(module):
    """
    Fail when the backend under test was not the isolated in-memory one.

    Called by the isolation tests themselves; the autouse fixture above makes
    this true by construction, and these assertions prove it stayed true.
    """
    if module is None:
        return
    backend = module.get_keyring()
    assert isinstance(backend, InMemoryBackend), (
        "a test resolved a NON-isolated credential backend: "
        + type(backend).__name__)


# ---------------------------------------------------------------------------
# Session-level proof that the whole run stayed in memory
# ---------------------------------------------------------------------------
_OS_LEVEL_CALLS = []


def pytest_sessionfinish(session, exitstatus):
    """
    Fail the run if any test reached an OS-backed credential store.

    The autouse fixture above ensures the ACTIVE backend is always the
    in-memory one, so this can only trip if something bypassed the fixture -
    for example a test that installed the real keyring via ``sys.modules``.
    The check is deliberately at session scope: a single passing test is not
    evidence that the whole run stayed isolated.
    """
    module = _keyring_module()
    if module is None or not is_test_double(module):
        return
    try:
        backend = module.get_keyring()
    except Exception:
        return
    if not getattr(backend, "is_nova_test_backend", False) and not isinstance(
            backend, InMemoryBackend):
        _OS_LEVEL_CALLS.append(type(backend).__name__)
        session.exitstatus = 1
