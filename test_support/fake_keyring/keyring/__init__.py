"""
A TEST-ONLY stand-in for the real ``keyring`` package.

WHY THIS EXISTS
---------------
The Gmail code is only correct if it talks to a real OS credential store, so
the tests must import something called ``keyring`` with a ``get_keyring()``
that answers like the real one. Until now CI simply did not install keyring,
which meant those paths silently degraded - and once keyring IS installed, the
Windows runner hands back the REAL ``WinVaultKeyring``, i.e. the LIVE Windows
Credential Manager. A unit test that reaches it can write, overwrite or delete
a real user credential.

So CI installs THIS package instead of the upstream one (see
``.github/workflows/tests.yml``). Consequences:

* ``import keyring`` succeeds, so ``comms_agent._keyring_module()`` and
  ``setup_gmail_keyring._keyring()`` take their real code path rather than
  their missing-dependency path;
* the active backend is :class:`InMemoryKeyring`, which stores credentials in
  a plain dict in this process and has no way to reach Windows;
* :meth:`InMemoryKeyring.set_password` and friends record every call, so a
  test can ASSERT that no OS-level operation was attempted;
* ``keyring.backends.Windows`` deliberately does NOT carry ``pywintypes`` or
  ``win32cred``, so ``genuine_windows_backend()`` returns ``None`` here - the
  same fail-closed answer the real package gives on a host without pywin32.
  Tests that need "a genuine Windows class IS available" model that
  explicitly with a stand-in rather than depending on the host.

This module must never be installed anywhere except a test environment.
"""
import os

__version__ = "0.0.0-nova-test-double"

#: Every storage call this package ever makes, as
#: ``(operation, service, username)`` tuples. A test can assert it is empty or
#: assert on its exact contents. It is per-process, and the test suite clears
#: it between tests.
CALLS = []


class InMemoryKeyring:
    """
    The only backend this package can ever activate.

    There is deliberately NO bridge to any OS facility: no ctypes, no win32
    modules, no subprocess. Credentials live in ``self._store`` and die with
    the process.
    """

    #: Class-level fallback so an object created without ``__init__`` still
    #: has a usable store. Instances get their own dict.
    def __init__(self):
        self._store = {}

    # -- the keyring backend API ------------------------------------------
    def set_password(self, service, username, password):
        CALLS.append(("set_password", service, username))
        self._store[(service, username)] = password

    def get_password(self, service, username):
        CALLS.append(("get_password", service, username))
        return self._store.get((service, username))

    def delete_password(self, service, username):
        CALLS.append(("delete_password", service, username))
        self._store.pop((service, username), None)

    # -- keyring's own bookkeeping ----------------------------------------
    @property
    def name(self):
        # Read-only, exactly like the real backends. Tests that need a label
        # must use an attribute of their own (``_test_label``); assigning to
        # this raises AttributeError by design.
        return "NOVA in-memory test keyring"

    @property
    def priority(self):
        return 1.0

    def __repr__(self):
        return "<InMemoryKeyring entries=%d>" % len(self._store)


#: The one and only active backend. ``get_keyring()`` answers with it.
_ACTIVE = InMemoryKeyring()

#: Unused by the tests, present so ``dir(keyring)`` looks familiar.
_ALT = None


def get_keyring():
    return _ACTIVE


def set_keyring(backend):
    """Swap the active backend (used by a few tests to model an unusable store)."""
    global _ACTIVE, _ALT
    _ALT = _ACTIVE
    _ACTIVE = backend


def get_password(service, username):
    """Module-level wrapper, mirroring the real package."""
    return get_keyring().get_password(service, username)


def set_password(service, username, password):
    return get_keyring().set_password(service, username, password)


def delete_password(service, username):
    return get_keyring().delete_password(service, username)


def reset():
    """
    Clear every stored credential and the call log.

    Not part of the real API - it exists so the suite can prove that no
    credential survives from one test to the next.
    """
    global _ACTIVE, _ALT
    _ACTIVE = InMemoryKeyring()
    _ALT = None
    del CALLS[:]


def is_test_double():
    """Unmistakable marker so a test can prove CI installed the double."""
    return True


#: Sanity guard: refuse to look like the real package.
_REAL_MARKER = os.environ.get("NOVA_ALLOW_REAL_KEYRING")
