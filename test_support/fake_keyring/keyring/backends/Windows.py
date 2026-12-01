"""
Test double for ``keyring.backends.Windows``.

This is the security-critical one, so its behaviour is deliberate:

* the class is named ``WinVaultKeyring`` and lives at the real module path, so
  identity strings and ``__module__`` checks behave exactly as in production;
* ``pywintypes`` and ``win32cred`` are NOT defined, which is what the real
  package looks like on a host without pywin32. ``setup_gmail_keyring.
  _windows_bindings_present()`` therefore returns False,
  ``genuine_windows_backend()`` returns None, and every Windows check fails
  CLOSED instead of trusting a class it cannot use;
* the class cannot reach the Credential Manager even if something did
  instantiate it: the storage methods raise ``TestDoubleError``.

Raising rather than silently no-op'ing matters: if a test ever routes a real
credential write here, that is a test bug and it should be loud, not quietly
absorbed.

Tests that need "a genuine Windows class IS available" do not loosen this
module. They register an explicit stand-in (see
``setup.register_windows_backend_standin``) or install a fake module with
bindings for the duration of one test - which keeps the distinction between
"the class imports" and "the backend can actually work" visible.
"""


class TestDoubleError(RuntimeError):
    """A test attempted to use the OS credential store for real."""


class WinVaultKeyring:
    """Shaped like the real class; deliberately unusable."""

    @property
    def name(self):
        # Read-only, exactly like the real backend. Assigning to it raises
        # AttributeError - which is the trap this double exists to preserve.
        return "Windows WinVaultKeyring (TEST DOUBLE - no OS access)"

    @property
    def priority(self):
        # The real class raises here when pywin32 is missing. Keeping the
        # attribute readable is fine because no bindings are exposed either,
        # so genuine_windows_backend() already answered None.
        return 5.0

    def set_password(self, service, username, password):
        raise TestDoubleError(
            "a test tried to write to the real Windows Credential Manager")

    def get_password(self, service, username):
        raise TestDoubleError(
            "a test tried to read the real Windows Credential Manager")

    def delete_password(self, service, username):
        raise TestDoubleError(
            "a test tried to delete from the real Windows Credential Manager")


# NOTE: pywintypes / win32cred are intentionally absent.
# See the module docstring: their absence is what makes the Windows policy
# fail closed, and it is the condition the negative tests assert on.
