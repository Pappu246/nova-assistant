#!/usr/bin/env python3
"""
NOVA Gmail credential setup - stores the App Password in the OS credential
store through `keyring`, using exactly the identifiers NOVA already reads.

Usage (run it on your Windows machine, in the NOVA folder):

    python setup_gmail_keyring.py              # store or update the password
    python setup_gmail_keyring.py --check      # verify NOVA can retrieve it
    python setup_gmail_keyring.py --test-auth  # SMTP login ONLY - sends nothing

Security rules this script follows:

* the App Password is read with getpass (no echo, no shell history),
* it is compared and stored in memory only, then written to the OS credential
  store (Windows Credential Manager) - never to a file, a log, or the screen,
* verification uses hmac.compare_digest and prints only a status word,
* there is no plaintext fallback: if the credential store is unusable the
  script fails instead of writing comms_config.json,
* --test-auth performs an SMTP login and nothing else: no message is sent.

The password is never echoed by this file, and no value of it appears below.
"""
import argparse
import getpass
import hashlib
import hmac
import os
import re
import secrets
import smtplib
import sys
import pathlib
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import comms_agent                      # noqa: E402  (KEYRING_SERVICE lives here)

SERVICE = comms_agent.KEYRING_SERVICE   # "nova-assistant" - never hard-coded here
SMTP_HOST = "smtp.gmail.com"
SMTP_PORT = 465
PROBE_USER = "__nova_backend_probe__"

_EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]{1,64}@[A-Za-z0-9.\-]{1,190}\.[A-Za-z]{2,24}$")


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def _keyring():
    """Import keyring lazily so a missing package gives a clear message."""
    try:
        import keyring
        return keyring
    except Exception:
        return None


def normalize_password(raw):
    """
    Google shows the App Password as four groups of four: "abcd efgh ijkl mnop".
    The stored value must be the 16 characters without spaces - that is what
    NOVA passes to smtplib.
    """
    return str(raw or "").replace(" ", "").strip()


def validate_email(email):
    email = str(email or "").strip()
    if not _EMAIL_RE.match(email):
        return None
    return email


def validate_password(raw):
    """
    Reject anything that is not a 16-character Google App Password.

    This is a safety net against pasting the real account password by mistake.
    Returns (cleaned, error_message).
    """
    cleaned = normalize_password(raw)
    if not cleaned:
        return "", "empty password"
    if len(cleaned) != 16:
        return "", ("that is " + str(len(cleaned)) + " characters; a Google App "
                    "Password is exactly 16 (shown as 4 groups of 4)")
    if not cleaned.isalnum():
        return "", ("App Passwords contain only letters and digits; this looks "
                    "like a normal account password - use an App Password")
    return cleaned, ""


# Backends that either cannot work or store the secret as PLAINTEXT on disk.
# A round-trip check alone accepts a plaintext backend, so the identity has to
# be inspected as well (MEDIUM-2).
UNSAFE_BACKEND_MARKERS = (
    # real shipped class names: keyring.backends.fail.Keyring, .null.Keyring
    "keyring.backends.fail",
    "keyring.backends.null",
    "failkeyring",
    "nullkeyring",
    # keyrings.alt ships PlaintextKeyring / EncryptedKeyring (both on disk)
    "keyrings.alt",
    "plaintextkeyring",
    "encryptedkeyring",
    "plaintext",
)
#: The module and class a Windows backend must BE.
#: Kept for messages and for the advisory helper; trust is decided by type
#: identity, never by these strings (Finding 5: a substring test over
#: "module.ClassName" accepted ``evil_backends.WinVaultKeyring`` and even
#: ``attacker.NotWinVaultKeyringAtAll``).
WINDOWS_SAFE_PAIR = ("keyring.backends.Windows", "WinVaultKeyring")

#: Cache for the genuinely imported Windows backend class.
_GENUINE_WINDOWS_BACKEND = None
_GENUINE_WINDOWS_BACKEND_TRIED = False

#: Stand-in used where the real class cannot be imported (Linux CI, tests).
#: Only consulted when the genuine class is unavailable, and only via an
#: explicit registration - never inferred from a class name.
_WINDOWS_BACKEND_STANDIN = None


def register_windows_backend_standin(cls):
    """
    Register the class to compare against when the real Windows backend cannot
    be imported (non-Windows host, or a test injecting a double).

    This exists so the Windows policy is fully testable off-Windows WITHOUT
    falling back to string matching. It must only ever be called by tests or by
    a host that genuinely does not have the Windows module.

    Passing ``None`` unregisters. Registration and unregistration both reset
    the genuine-backend cache, so a test can never leave a memoised reference
    behind that changes the answer for a later test.
    """
    global _WINDOWS_BACKEND_STANDIN
    _WINDOWS_BACKEND_STANDIN = cls
    _reset_windows_backend_cache()
    return cls


def _reset_windows_backend_cache():
    """
    Forget the memoised genuine Windows backend.

    Exists so caches cannot outlive the condition that produced them. Called by
    ``register_windows_backend_standin()`` and available to tests that need to
    re-evaluate the host after patching ``sys.modules``.
    """
    global _GENUINE_WINDOWS_BACKEND, _GENUINE_WINDOWS_BACKEND_TRIED
    _GENUINE_WINDOWS_BACKEND = None
    _GENUINE_WINDOWS_BACKEND_TRIED = False


def _windows_bindings_present(module):
    """
    True only when ``module`` actually carries the Win32 bindings it calls.

    ``keyring`` imports ``keyring.backends.Windows`` inside an ``ExceptionTrap``.
    On a host without pywin32 the MODULE still imports cleanly - only
    ``pywintypes``/``win32cred`` are left unbound. Accepting the class from such
    a module poisons the cache with a reference that can never work: every
    ``type(x) is reference`` comparison then fails, including comparisons with
    an explicitly registered stand-in, and the NameError surfaces later as
    "the OS credential store is not usable".
    """
    return all(hasattr(module, name) for name in ("pywintypes", "win32cred"))


def genuine_windows_backend():
    """
    Return the real ``keyring.backends.Windows.WinVaultKeyring`` class, or None.

    ``None`` means "no genuinely usable Windows Credential Manager backend on
    this host" - which covers three different situations, all handled the same
    way: the platform is not Windows; the module cannot be imported; or the
    module imported but its Win32 bindings are missing (the common Linux case,
    because keyring traps the ImportError).

    Imported lazily: on some hosts ``keyring.backends.Windows`` raises at
    import, so a module-level import would make this whole file unimportable.

    ASSUMPTION, stated explicitly: the security of this comparison rests on the
    integrity of the installed ``keyring`` package and of Python's import path.
    If an attacker can place a module *earlier* on ``sys.path`` that shadows
    ``keyring.backends.Windows``, the imported "genuine" class is theirs. This
    check therefore protects against a *rogue backend object* (the realistic
    failure: a plugin, a chainer leaf, or code that returns a look-alike), not
    against an attacker who already controls module resolution. No in-process
    check can defend against that.
    """
    global _GENUINE_WINDOWS_BACKEND, _GENUINE_WINDOWS_BACKEND_TRIED
    if _GENUINE_WINDOWS_BACKEND_TRIED:
        return _GENUINE_WINDOWS_BACKEND

    _GENUINE_WINDOWS_BACKEND_TRIED = True
    _GENUINE_WINDOWS_BACKEND = None
    try:
        from keyring.backends import Windows as _windows_backend
    except Exception:
        return None

    candidate = getattr(_windows_backend, "WinVaultKeyring", None)
    if candidate is None:
        return None
    if not _windows_bindings_present(_windows_backend):
        # Module imported under keyring's ExceptionTrap with missing bindings:
        # the class is unusable, so it must never become the trust reference.
        return None
    # Side-effect-free usability probe: keyring raises from ``priority`` when
    # the platform bindings are absent, so this catches a future release that
    # stops exposing the names checked above. Reading a class attribute does
    # not touch the credential store, so this is safe on a real Windows host.
    try:
        candidate.priority
    except Exception:
        return None

    _GENUINE_WINDOWS_BACKEND = candidate
    return _GENUINE_WINDOWS_BACKEND


def _windows_reference_class():
    """The class a Windows backend must BE: the real one, else a stand-in."""
    genuine = genuine_windows_backend()
    if genuine is not None:
        return genuine
    return _WINDOWS_BACKEND_STANDIN


def windows_backend_is_trusted(backend):
    """
    True only for the genuine Windows Credential Manager backend class.

    Uses ``type(backend) is reference`` - exact type identity. ``__module__``
    and ``__name__`` are attributes a class can set to anything, so they are
    recorded for the error message only and never used to *grant* trust.

    Fails closed: when no reference class is available (not Windows and no
    stand-in registered), nothing is trusted.
    """
    reference = _windows_reference_class()
    if reference is None:
        return False
    try:
        return type(backend) is reference
    except Exception:
        return False


def _identity_pair(obj):
    """``(module, ClassName)`` for one object, or ``("", "")``."""
    try:
        cls = obj.__class__
        return ((getattr(cls, "__module__", "") or ""), getattr(cls, "__name__", ""))
    except Exception:
        return ("", "")


def _pair_text(pair):
    module, name = pair
    return (module + "." + name).strip(".") or "<unknown>"


def _identity_of(obj):
    """"module.ClassName" for one backend object, or "" if it cannot be read."""
    try:
        cls = obj.__class__
        module = getattr(cls, "__module__", "") or ""
        return (module + "." + cls.__name__).strip(".")
    except Exception:
        return ""


def backend_identity(keyring_module):
    """Return "module.ClassName" for the active backend, best effort."""
    try:
        return _identity_of(keyring_module.get_keyring())
    except Exception:
        return ""


def _collect_chain(backend, seen):
    """
    Identities reachable from ``backend``, depth-first, outermost first.

    ``seen`` is keyed by ``id()`` and shared across the walk so a cycle (or a
    backend listed twice) is visited once instead of recursing forever.
    """
    if backend is None:
        return []
    if id(backend) in seen:
        return ["<cycle>"]
    seen.add(id(backend))

    identity = _identity_of(backend)
    identities = [identity] if identity else [""]

    try:
        children = list(getattr(backend, "backends", []) or [])
    except Exception:
        children = []
    for child in children:
        identities.extend(_collect_chain(child, seen))
    return identities


def backend_chain_identities(keyring_module, _seen=None):
    """
    Every backend that could receive the secret, outermost first.

    ``keyring.backends.chainer.ChainerBackend`` forwards writes to its
    ``backends`` list, so a single top-level identity ("...ChainerBackend")
    says nothing about where the password actually lands. Each child is
    expanded recursively; a cyclic chain is cut off instead of recursing.
    """
    seen = _seen if _seen is not None else set()
    try:
        kr = keyring_module.get_keyring()
    except Exception:
        return []
    identities = _collect_chain(kr, seen)
    # A reachable-but-unnameable backend is a refusal, not a pass.
    return [i if i else "<unknown>" for i in identities]


def backend_is_unsafe(identity):
    """True when the backend cannot store secrets safely (fail/null/plaintext)."""
    low = (identity or "").lower()
    return any(marker in low for marker in UNSAFE_BACKEND_MARKERS)


#: Container backends that only forward to children - they never store
#: anything themselves, so they are judged by their children, not their name.
CONTAINER_BACKENDS = ("chainerbackend", "keyring.backends.chainer")


def _is_container(identity):
    ident = (identity or "").lower()
    return any(marker in ident for marker in CONTAINER_BACKENDS)


def backend_allowed(identity, platform=None, backend=None):
    """
    Identity policy for ONE backend, independent of whether storage works.

    * fail / null / plaintext backends are always refused,
    * on Windows **only** the genuine WinVaultKeyring is accepted (Windows
      Credential Manager). A SecretService/kwallet/macOS leftover is refused
      rather than silently used,
    * other platforms only enforce the unsafe rule, because their native store
      names vary (SecretService, macOS Keyring, kwallet, ...).

    ``platform`` defaults to ``sys.platform`` and exists so the Windows rule
    can be exercised on this Linux host.

    ``backend`` is the live object. On Windows it is REQUIRED, because the
    decision is now made by type identity rather than by the identity string;
    without it the check fails closed instead of guessing from text.
    """
    ident = (identity or "").lower()
    if not ident or "<cycle>" in ident or "<unknown>" in ident:
        return False
    if backend_is_unsafe(ident):
        return False
    if _is_container(ident):
        return True          # judged by its children in backend_is_acceptable
    platform = sys.platform if platform is None else platform
    if str(platform).startswith("win"):
        if backend is None:
            # Finding 5: text is not proof. Refuse rather than substring-match.
            return False
        return windows_backend_is_trusted(backend)
    return True


def _collect_chain_objects(backend, seen):
    """
    Backend OBJECTS reachable from ``backend``, depth-first, outermost first.

    Returns ``(objects, saw_cycle)``. ``seen`` is keyed by ``id()`` so a cycle
    terminates instead of recursing forever.
    """
    if backend is None:
        return [], False
    if id(backend) in seen:
        return [], True
    seen.add(id(backend))

    objects = [backend]
    cycle = False
    try:
        children = list(getattr(backend, "backends", []) or [])
    except Exception:
        children = []
    for child in children:
        child_objects, child_cycle = _collect_chain_objects(child, seen)
        objects.extend(child_objects)
        cycle = cycle or child_cycle
    return objects, cycle


def backend_is_acceptable(keyring_module, platform=None):
    """
    Full identity gate over the whole backend graph. Returns (ok, reason).

    ChainerBackend is inspected recursively: it is refused when *any* child is
    unsafe or, on Windows, is not the genuine WinVaultKeyring. An empty chain
    stores nothing, so it is refused too.

    On Windows each leaf is judged by ``type(leaf) is <genuine WinVaultKeyring>``,
    not by its name - see ``windows_backend_is_trusted()``.
    """
    platform = sys.platform if platform is None else platform
    try:
        top = keyring_module.get_keyring()
    except Exception:
        return False, "no active keyring backend could be identified"

    objects, cycle = _collect_chain_objects(top, set())
    if not objects:
        return False, "no active keyring backend could be identified"
    identities = [_identity_of(o) or "<unknown>" for o in objects]

    if cycle:
        return False, "the backend chain contains a cycle and cannot be trusted"

    leaves = [(obj, ident) for obj, ident in zip(objects, identities)
              if not _is_container(ident)]
    if not leaves:
        return False, ("the active backend is a container with no usable child "
                       "(" + ", ".join(identities) + ")")

    for obj, identity in leaves:
        if "<unknown>" in identity:
            return False, "a backend in the chain could not be identified"
        if backend_is_unsafe(identity):
            return False, ("an unsafe backend is reachable in the chain ("
                           + identity + ") - it would store the password "
                           "in plaintext")
        if str(platform).startswith("win") and not windows_backend_is_trusted(obj):
            return False, ("on Windows only the genuine WinVaultKeyring (Windows "
                           "Credential Manager) is accepted, but the chain "
                           "reaches " + identity)
    return True, ", ".join(identities)


def probe_account():
    """
    A fresh probe account name for ONE run.

    A fixed name is shared state: two NOVA processes probing at the same time
    would overwrite each other's canary, and a user who happens to have an
    entry under the old constant would have it deleted by the cleanup step.
    The prefix is kept so an operator grepping the credential store can still
    recognise the entry.
    """
    return PROBE_USER + "_" + secrets.token_hex(8)


def backend_works(keyring_module, backend=None, platform=None):
    """
    Prove the backend really stores and reads a value (set -> get -> delete).

    Four independent checks, all before the caller's real credential is
    touched:
      1. identity - the whole backend graph must be acceptable; fail/null/
         plaintext anywhere in a chainer is refused (MEDIUM-2),
      2. round-trip - catch stubs that silently discard writes,
      3. cleanup - the probe entry is removed even when a step raises (LOW-1),
      4. cleanup is VERIFIED - if the canary might still be stored, the backend
         is reported as unusable rather than "clean" (Stage 7).

    The canary value never appears in the returned message. ``backend`` may be
    the already-pinned backend object; when given, it is used for the probe
    instead of the module-level helpers.
    """
    acceptable, reason = backend_is_acceptable(keyring_module,
                                                platform=platform)
    if not acceptable:
        return False, (reason + ". Refusing to store the password; install a "
                       "real OS credential backend.")

    setter = getattr(backend, "set_password", None) if backend is not None else None
    getter = getattr(backend, "get_password", None) if backend is not None else None
    deleter = (getattr(backend, "delete_password", None)
               if backend is not None else None)
    direct = all(callable(f) for f in (setter, getter, deleter))
    if not direct:
        setter = keyring_module.set_password
        getter = keyring_module.get_password
        deleter = keyring_module.delete_password

    account = probe_account()
    canary = secrets.token_hex(12)
    failure = ""
    attempted = False
    delete_raised = False
    try:
        # F7: record the ATTEMPT, not the return. A backend can store the
        # value and then raise (timeout, reset after write). Keying cleanup off
        # "the setter returned normally" left the canary in the user's
        # credential store in exactly that case.
        attempted = True
        setter(SERVICE, account, canary)
        got = getter(SERVICE, account)
        if not hmac.compare_digest(got or "", canary):
            failure = "the backend did not return what it stored"
    except Exception as e:
        failure = type(e).__name__ + ": " + str(e)[:120]
    finally:
        # LOW-1: never leave the probe entry behind, even when a step failed.
        # Cleanup is attempted whenever the write was TRYED, so an
        # ambiguous setter cannot strand a canary. A delete-permission failure
        # is tracked separately and never masks the real probe error.
        if attempted:
            try:
                deleter(SERVICE, account)
            except Exception:
                delete_raised = True

    # Stage 7: deletion is not "probably fine" - it is verified. A probe that
    # cannot be confirmed removed is reported as a failed backend, because a
    # canary left in the user's credential store is exactly the silent residue
    # this check exists to prevent.
    residue_reported = False
    try:
        leftover = getter(SERVICE, account)
    except Exception:
        leftover = None
        residue_reported = True

    # The FIRST real problem is the one worth reporting: if the write or the
    # read already failed, that is the cause, and a follow-on cleanup complaint
    # would only obscure it.
    if failure:
        return False, failure
    if leftover not in (None, ""):
        return False, ("the probe entry could not be removed from the "
                       "credential store, so the backend is not usable "
                       "(remove service '" + SERVICE + "', account '"
                       + account + "' manually)")
    if delete_raised or residue_reported:
        return False, ("the probe entry could not be confirmed removed from the "
                       "credential store, so the backend is not usable (check "
                       "service '" + SERVICE + "' for account '" + account
                       + "')")
    return True, ""


class PinnedStore:
    """
    One validated backend object, used for every storage call in a transaction.

    Why this exists (Stage 4): ``keyring``'s module-level functions each call
    ``get_keyring()``, so a single ``store_credentials()`` run resolved the
    backend SEVEN times, interleaved with the probe, the real write, the
    read-back and the rollback. Validating one object and then writing through
    a resolver that may answer with another is a time-of-check/time-of-use gap.

    F4: storage methods are BOUND once, at construction, to the validated
    object. Re-reading the attribute on every call left a window in which a
    same-class substitute - an object whose ``type()`` is identical but which
    writes somewhere else - could be swapped in, and ``type(x) is reference``
    cannot tell those apart. A backend that does not expose the full storage
    API is therefore NOT routed through the module-level wrappers (which
    re-resolve ``get_keyring()`` and may answer with a different object);
    such a backend is refused for sensitive writes by ``pin_backend()``.

    LIMITATION, stated honestly: this stops the backend *object* from being
    swapped and stops storage calls from re-resolving. It does NOT stop the
    pinned object from delegating elsewhere internally, nor one that mutates
    its own behaviour between calls. No in-process check can distinguish
    "trusted object behaving normally" from "same object, new behaviour".
    """

    STORAGE_METHODS = ("set_password", "get_password", "delete_password")

    def __init__(self, keyring_module, backend):
        self.module = keyring_module
        self.backend = backend
        # Bound at pin time; never re-resolved for a storage call.
        self._bound = {}
        for name in self.STORAGE_METHODS:
            method = getattr(backend, name, None)
            if callable(method):
                self._bound[name] = method
        # True only when all three storage methods exist. ``pin_backend()``
        # refuses any backend that is not direct, so past that point this is
        # always True; it is kept as the pin-time predicate itself.
        self.direct = len(self._bound) == len(self.STORAGE_METHODS)
        self.resolutions = 0        # module-level get_keyring() calls we caused

    # -- routing ---------------------------------------------------------
    def _call(self, name, *args):
        method = self._bound.get(name)
        if method is None:
            # No module-level fallback on purpose: those wrappers re-resolve
            # the backend, which is exactly the redirect F4 closes.
            raise SetupAborted(
                "the pinned backend does not expose " + name + "(); refusing "
                "to route a sensitive credential write through a module-level "
                "wrapper that could resolve a different backend")
        return method(*args)

    def set_password(self, service, username, password):
        return self._call("set_password", service, username, password)

    def get_password(self, service, username):
        return self._call("get_password", service, username)

    def delete_password(self, service, username):
        return self._call("delete_password", service, username)

    def methods_still_bound(self):
        """
        F4 guard: True when the object's live storage methods are still the ones
        captured at pin time.

        Binding at pin time already means a storage call cannot be redirected
        by a later attribute swap. This additionally DETECTS the swap so the
        caller can refuse to report success.

        Both ``__self__`` and ``__func__`` are compared against the PINNED
        callable - a same-class substitute binds the SAME function to a
        DIFFERENT instance, which a func-only comparison would miss. The
        comparison is pinned-vs-live, NOT "is the backend itself": a legitimate
        backend may delegate its storage to another object (a real keyring
        backend can do this, and so do the test doubles), and that must not be
        mistaken for a substitution.
        """
        for name, bound in self._bound.items():
            live = getattr(self.backend, name, None)
            if not callable(live):
                return False
            if getattr(live, "__self__", None) is not getattr(bound, "__self__",
                                                             bound):
                return False
            if getattr(live, "__func__", live) is not getattr(bound, "__func__",
                                                             bound):
                return False
        return True

    # -- identity --------------------------------------------------------
    def identity(self):
        return _identity_of(self.backend)


def pin_backend(keyring_module, platform=None):
    """
    Capture and validate the backend ONCE. Returns ``(store, reason)``.

    ``store`` is None when no single, acceptable backend can be pinned - the
    caller must then refuse to write rather than fall back to the resolver.
    """
    try:
        backend = keyring_module.get_keyring()
    except Exception as e:
        return None, ("the active keyring backend could not be resolved ("
                      + type(e).__name__ + ")")
    if backend is None:
        return None, "no active keyring backend could be identified"

    platform = sys.platform if platform is None else platform
    objects, cycle = _collect_chain_objects(backend, set())
    if cycle:
        return None, "the backend chain contains a cycle and cannot be pinned"
    if not objects:
        return None, "no active keyring backend could be identified"

    for obj in objects:
        identity = _identity_of(obj)
        if not identity:
            return None, "a backend in the chain could not be identified"
        if backend_is_unsafe(identity):
            return None, ("an unsafe backend is reachable in the chain ("
                          + identity + ") - it would store the password in "
                          "plaintext")
        if str(platform).startswith("win") and not windows_backend_is_trusted(obj):
            return None, ("on Windows only the genuine WinVaultKeyring (Windows "
                          "Credential Manager) is accepted, but the chain "
                          "reaches " + identity)

    store = PinnedStore(keyring_module, backend)
    if not store.direct:
        # F4: no module-level fallback. Those wrappers call get_keyring() again,
        # so a sensitive write could land in a different backend than the one
        # that was validated - including a same-class substitute that type()
        # identity cannot distinguish. Refuse rather than weaken the guarantee.
        return None, ("the pinned backend does not expose the full storage API "
                      "(set_password/get_password/delete_password), so it "
                      "cannot provide a safely pinned write path")
    return store, ", ".join(_identity_of(o) for o in objects)


def backend_name(keyring_module):
    return backend_identity(keyring_module) or "unknown"


def backend_is_native(keyring_module):
    """
    True when the backend looks like the platform's real credential store.

    Advisory only: the storage is never refused on this basis, but Windows
    users get an explicit warning when the backend is not Credential Manager.
    """
    if sys.platform.startswith("win"):
        try:
            return windows_backend_is_trusted(keyring_module.get_keyring())
        except Exception:
            return False
    identity = backend_identity(keyring_module).lower()
    return bool(identity)


# ---------------------------------------------------------------------------
# store
# ---------------------------------------------------------------------------
class SetupAborted(Exception):
    """A required step failed; nothing was kept. Carries a safe message."""

    def __init__(self, message, hint=""):
        super().__init__(message)
        self.hint = hint


class ConfigChanged(SetupAborted):
    """
    comms_config.json changed on disk between validation and the write.

    Raised instead of writing, so another process's edit is never silently
    overwritten. The stored credential is then unwound only if it still holds
    the value this run wrote.
    """


def _read_bytes_or_none(path):
    """Exact bytes of ``path``, or None when it does not exist / cannot be read."""
    try:
        with open(path, "rb") as f:
            return f.read()
    except Exception:
        return None


def _restore_config_bytes(path, before, touched, ours):
    """
    F1: put ``path`` back exactly as it was, and say what actually happened.

    ``before``  - byte image captured before this run touched the file
    ``touched`` - whether this run wrote to the file at all
    ``ours``    - byte image this run wrote (``_apply_config``'s output)

    Returns a sentence for the caller's message, always, so the caller never
    has to infer the config's state from silence.

    ``before is None`` means the file did not exist, so restoring means
    removing the file this run created.

    SAFETY RULE: only a file that still holds exactly what THIS RUN wrote is
    restored. If the current bytes are anything else, another process has
    written since, and reverting would destroy their edit - the precise
    clobber this transaction exists to prevent. An unreadable file is treated
    the same way: never guess.
    """
    if not touched:
        return " The config file was not modified."

    # Phase 3B: the check-then-replace sequence below is only meaningful while
    # the SAME lock is held. Without it, a cooperating NOVA process could land
    # between our ownership check and our os.replace(), and the restore would
    # overwrite their update with our stale `before` image - the exact clobber
    # this ownership test exists to prevent. The lock is the one the normal
    # write path uses (re-entrant, so nesting inside _apply_config is safe).
    #
    # Honest limitation: this covers threads in this process and cooperating
    # NOVA processes. It cannot constrain an arbitrary editor that knows
    # nothing about this protocol - there is no portable filesystem
    # compare-and-swap. The re-read below narrows that window but cannot
    # close it for a truly foreign writer.
    try:
        with comms_agent._config_lock(path, strict=True):
            return _restore_config_bytes_locked(path, before, ours)
    except Exception as exc:
        return (" WARNING: the config file could NOT be restored ("
                + type(exc).__name__ + "); it may still hold this run's "
                "address update while the credential was rolled back. "
                "Check " + str(path) + " before re-running.")


def _restore_config_bytes_locked(path, before, ours):
    """
    The restore itself, called with the configuration lock held.

    Split out so the lock scope is obvious: acquire -> re-read -> decide ->
    restore -> release, with no window in between.
    """
    # Re-read AFTER acquiring the lock. The bytes inspected earlier (by the
    # caller) may already be stale by the time the lock was granted.
    current = _read_bytes_or_none(path)
    if current == before:
        return " The config file was not modified."
    if ours is None or current != ours:
        return (" The config file was changed by another process after this "
                "run's update, so it was left as they wrote it.")

    if before is None:
        # This run created the file; removing it restores the previous state.
        if os.path.exists(path):
            os.unlink(path)
    else:
        directory = os.path.dirname(os.path.abspath(path)) or "."
        fd, tmp = tempfile.mkstemp(prefix=".comms-restore-", suffix=".tmp",
                                   dir=directory)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(before)
                f.flush()
                os.fsync(f.fileno())
            # Phase 3A: the restore image holds the user's configuration, so it
            # gets exactly the protection the normal write path applies - and
            # it is verified BEFORE it becomes the live file. On Windows a
            # weak chmod is reported as NOT hardened by file_security, so this
            # fails closed rather than claiming a secure restore.
            protected, why = comms_agent._harden_and_verify(tmp)
            if not protected:
                return (" WARNING: the config file could NOT be restored (the "
                        "temporary copy " + why + "); it may still hold this "
                        "run's address update while the credential was rolled "
                        "back. Check " + str(path) + " before re-running.")
            os.replace(tmp, path)
            tmp = None

            # Finding A: os.replace() installs a NEW inode, so the hardened
            # temporary copy's protection does NOT follow the bytes to the
            # destination. On Windows the installed file takes the directory
            # ACL instead of the explicit ACL applied to the temp copy, so the
            # live configuration could end up weaker than the copy that was
            # just verified. The normal atomic-write path re-hardens the
            # installed file for exactly this reason; the restore path must do
            # the same, or it could report a secure restoration over a file
            # that is not protected.
            installed, install_why = comms_agent._harden_and_verify(path)
            if not installed:
                return (" SECURITY WARNING: the config file's previous "
                        "CONTENTS were restored, but the installed file "
                        "could NOT be protected after it was moved into "
                        "place (" + install_why + "). The credential was "
                        "rolled back; the configuration may however be "
                        "readable by other users. Restrict " + str(path)
                        + " yourself before re-running. This restoration "
                        "is NOT reported as secure.")
        finally:
            # Clean up on EVERY path out, including the fail-closed return
            # above and any exception from os.replace.
            if tmp:
                try:
                    os.unlink(tmp)
                except Exception:
                    pass

    if _read_bytes_or_none(path) == before:
        return " The config file was restored to its previous contents."
    return (" WARNING: the config restore could not be verified; check "
            + str(path) + " before re-running.")


def _fingerprint(path):
    """Content fingerprint of a file, or None when it does not exist."""
    try:
        with open(path, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    except FileNotFoundError:
        return None
    except Exception:
        return "<unreadable>"


def _preflight_config(config_path, email, write_config, env_email):
    """
    Decide, BEFORE the credential is written, whether the setup can finish.

    A credential whose address NOVA cannot read is an orphan - it sits in the
    credential store while ``get_email_credentials()`` returns no address and
    email silently stays broken. So the config is validated up front:

    * file missing or valid -> the address can be written, proceed,
    * file exists but does not parse -> the file must not be touched; proceed
      ONLY when the environment already supplies the address,
    * address supplied by the environment -> no file write is needed at all,
    * write_config=False -> the caller explicitly opted out of the file.

    Returns a dict of facts; raises SetupAborted when the setup cannot finish.
    """
    facts = {
        "config_path": config_path,
        # Captured BEFORE the credential is written; _apply_config() refuses to
        # write if the file no longer matches (concurrent modification).
        "fingerprint": _fingerprint(config_path),
        "config": None,
        "corrupt": False,
        "write_config": bool(write_config),
        "address_source": "config",
    }
    if not write_config:
        # The caller opted out of the file write. That is only safe when the
        # address comes from somewhere NOVA will actually read, otherwise the
        # stored password is an orphan.
        if env_email:
            facts["address_source"] = "env"
            return facts
        try:
            cfg = comms_agent._load_json(config_path, strict=True) or {}
        except comms_agent.ConfigUnreadable:
            raise SetupAborted(
                "--no-config was given, the config file cannot be parsed and "
                "NOVA_GMAIL_ADDRESS is not set, so NOVA could never look the "
                "credential up.",
                hint=("Set NOVA_GMAIL_ADDRESS, or re-run without --no-config."))
        if comms_agent._normalized_account(cfg.get("gmail") or "") != \
                comms_agent._normalized_account(email):
            raise SetupAborted(
                "--no-config was given, but the address is neither in "
                "NOVA_GMAIL_ADDRESS nor in comms_config.json, so NOVA could "
                "never look the credential up.",
                hint=("Set NOVA_GMAIL_ADDRESS, or re-run without --no-config."))
        return facts

    try:
        facts["config"] = comms_agent._load_json(config_path, strict=True) or {}
    except comms_agent.ConfigUnreadable:
        facts["corrupt"] = True
        if env_email:
            # Requirement: a valid environment configuration is a documented,
            # tested way to finish with a corrupt file left byte-for-byte.
            facts["write_config"] = False
            facts["address_source"] = "env"
            return facts
        raise SetupAborted(
            "comms_config.json exists but cannot be parsed, so the Gmail "
            "address could not be saved - and a stored password whose address "
            "NOVA cannot read would be an orphan credential.",
            hint=("Fix or move comms_config.json (it was left untouched), or set "
                  "NOVA_GMAIL_ADDRESS and re-run so no file write is needed."))
    return facts


def _apply_config(facts, email):
    """
    Write the non-secret address into the (already validated) config.

    Only called after the credential is stored and proved readable. Raises on
    failure so the caller can roll the credential back. A legacy plaintext
    ``app_password`` is deliberately preserved (it is ignored, not deleted).
    """
    if not facts["write_config"]:
        return "address from " + facts["address_source"] + ", config untouched"

    # Phase 1B / Stage 5: the fingerprint check and the replacement happen under
    # the SAME lock, otherwise the check proves nothing - another NOVA writer
    # could land between them. comms_agent._save_json() takes the same
    # (re-entrant) lock, so these two steps form one critical section.
    # F3: Gmail is security-critical, so the cross-process lock is REQUIRED,
    # not best effort - if it cannot be taken within the bounded wait the
    # transaction fails closed rather than writing without the guarantee.
    with comms_agent._config_lock(facts["config_path"], strict=True):
        current = _fingerprint(facts["config_path"])
        if current != facts["fingerprint"]:
            # Another process (or the user in an editor) touched the file after
            # we validated it. Writing our cached copy would discard their edit,
            # so stop and let the caller unwind.
            raise ConfigChanged(
                "comms_config.json changed on disk while the setup was running "
                "(another process or editor wrote to it); it was NOT "
                "overwritten")

        cfg = facts["config"] or {}
        cfg["gmail"] = email
        # A pre-existing legacy app_password is left EXACTLY as it is: it is no
        # longer read by NOVA, and deleting a user's field without being asked
        # is out of scope. --purge-plaintext is the only opt-in removal.
        # F2: the Gmail config is secret-adjacent, so a write that lands but
        # cannot be protected must fail the transaction rather than be
        # reported as a secure success.
        # Finding 4: record exactly what this run put on disk so a later failure
        # can tell our own bytes apart from a concurrent writer's. This is done
        # BEFORE the success test on purpose. A strict write can fail AFTER
        # os.replace() has already installed the new file (the post-replacement
        # hardening/verification step). If the bytes were only recorded on
        # success, that case would leave config_written_bytes unknown, the
        # restore would refuse to touch a file it could not prove was ours, and
        # the transaction would end with the OLD credential rolled back and the
        # NEW address still in the config - exactly the inconsistent state this
        # must not allow.
        #
        # When the write failed BEFORE the replace, this simply records the
        # unchanged original bytes; the restore then sees current == before and
        # correctly reports "not modified".
        saved = comms_agent._save_json(facts["config_path"], cfg,
                                       strict_protection=True)
        facts["config_written_bytes"] = _read_bytes_or_none(facts["config_path"])
        if not saved:
            raise OSError("could not write " + str(facts["config_path"]))
    return "account name saved (non-secret)"


class InputRejected(ValueError):
    """The caller's email or password failed validation. No side effect ran."""


def validate_public_inputs(email, password):
    """
    Validate an email + App Password for EVERY public storage entry point.

    ``store_credentials()`` is called by the CLI *and* by
    ``comms_agent.setup_email()``. The CLI validates before calling, but a
    programmatic caller used to bypass that entirely: a malformed password
    (the account password, a truncated paste) reached the backend and was
    stored. Validation therefore lives here, before any side effect, and uses
    the same rules the CLI uses.

    Returns ``(clean_email, clean_password, error)``. ``error`` is "" on
    success. The returned password is the normalized 16-character value.
    """
    clean_email = validate_email(email)
    if not clean_email:
        return "", "", ("that does not look like an email address (expected "
                        "something like name@gmail.com)")
    cleaned, error = validate_password(password)
    if error:
        return "", "", error
    return clean_email, cleaned, ""


def store_credentials(email, password, keyring_module=None, config_path=None,
                      write_config=True, purge_plaintext=False, env_email=None,
                      platform=None):
    """
    Store the App Password in the OS credential store - transactionally.

    This is the ONE authoritative writer. ``comms_agent.setup_email()``
    delegates here (Finding 1); nothing else in NOVA calls
    ``keyring.set_password()`` for a Gmail credential.

    Order of operations, in the order the requirements name them:

      1. validate the input (email + App Password) - no side effect yet,
      2. resolve and validate the backend, then PIN it (Stage 4),
      3. probe the pinned backend (round trip + verified cleanup),
      4. preflight the config file (malformed + no env address -> abort),
      5. verify the address NOVA will actually use,
      6. capture the previous credential,
      7. write the new credential THROUGH the pinned backend,
      8. read it back and compare with hmac.compare_digest,
      9. update the non-secret Gmail address,
     10. verify NOVA's own lookup, and only then report success.

    Any failure after step 7 restores the previous state
    (``_rollback``/``_rollback_if_ours``) and the message says whether that
    rollback succeeded. Returns ``(ok, message)``; the message never contains
    the password.
    """
    keyring_module = keyring_module or _keyring()
    if keyring_module is None:
        return False, ("the 'keyring' package is not installed - run: "
                       "pip install keyring")

    # -- 1. validation before ANY side effect ------------------------------
    email, password, error = validate_public_inputs(email, password)
    if error:
        return False, ("invalid input: " + error + ". Nothing was stored.")

    # -- 2. resolve, validate and PIN the backend --------------------------
    store, pinned = pin_backend(keyring_module, platform=platform)
    if store is None:
        return False, (pinned + ". Refusing to store the password; install a "
                       "real OS credential backend. Nothing was stored.")
    identity_at_probe = store.identity()

    # -- 3. probe the pinned backend ---------------------------------------
    # The platform is threaded through so a caller that is *pretending* to be
    # Windows (tests, and the CLI on a host without the real backend) gets the
    # Windows rule applied to the probe as well - not only to the pin.
    ok, why = backend_works(keyring_module, backend=store.backend,
                            platform=platform)
    if not ok:
        return False, ("the OS credential store is not usable (" + why + "). "
                       "Nothing was saved and NO plaintext fallback was used.")

    # MEDIUM-1: one canonical account name for every write.
    account = comms_agent._normalized_account(email)

    # -- 4. preflight the config (cheap, no side effects) ------------------
    path = config_path or comms_agent.CONFIG_PATH
    if env_email is None:
        env_email = comms_agent._env_first(comms_agent.ENV_EMAIL_KEYS)
    try:
        facts = _preflight_config(path, email, write_config, env_email)
    except SetupAborted as exc:
        return False, (str(exc) + (" " + exc.hint if exc.hint else "") +
                       " Nothing was stored.")

    # -- 5. the address NOVA will actually use -----------------------------
    # get_email_credentials() prefers the environment, so a stored credential
    # is only reachable when the address it is filed under is the address NOVA
    # resolves. _preflight_config() already refused the cases it can see; this
    # re-checks the address that will really be used.
    try:
        resolved_email, _resolved_pw, resolved_source = \
            comms_agent.get_email_credentials()
    except Exception:
        resolved_email, resolved_source = "", "missing"
    if env_email and comms_agent._normalized_account(env_email) != account:
        return False, ("NOVA_GMAIL_ADDRESS is set to a different address than the "
                       "one being stored, so NOVA would never look this "
                       "credential up (it would be an orphan). Unset the "
                       "variable or store the same address. Nothing was stored.")
    if resolved_source == "env" and comms_agent._normalized_account(
            resolved_email) != account:
        return False, ("the environment provides a different Gmail address, so a "
                       "credential stored under '" + account + "' would never be "
                       "used. Nothing was stored.")

    # Remembered before _apply_config() rewrites that dict.
    still_plaintext = bool(facts["config"] and
                           facts["config"].get("app_password"))

    # -- 5c. remember the config EXACTLY as it is now (F1) -----------------
    # _apply_config() rewrites the file, and NOVA's own lookup runs after it.
    # If that lookup fails the credential is rolled back but the file happily
    # kept the new address - leaving config and keyring disagreeing. The raw
    # bytes are captured so a late failure can put them back verbatim.
    config_before_bytes = _read_bytes_or_none(facts["config_path"])
    config_touched = False

    # -- 6. remember what a rollback has to restore ------------------------
    # F5: three states, not two. "I could not read the previous credential"
    # is NOT "there was no previous credential". Collapsing them meant a
    # transient read error on an account that DOES have a stored password
    # could lead a later rollback to DELETE that working credential.
    previous = _KEYRING_MISSING
    try:
        previous = store.get_password(SERVICE, account)
    except Exception as exc:
        # The previous state is unknowable, so no write may happen: an
        # ambiguous write followed by an ambiguous previous value is a
        # credential that can be neither restored nor safely removed. The
        # state is recorded explicitly (never collapsed into _KEYRING_MISSING,
        # whose rollback branch deletes) even though this path returns now.
        previous = _KEYRING_UNREADABLE
        return False, ("the previous credential could not be read ("
                       + type(exc).__name__ + "), so the existing value cannot "
                       "be restored if anything goes wrong. Nothing was "
                       "stored and nothing was deleted; check the credential "
                       "store and re-run the setup.")

    # -- 6b. detect-only tripwire, BEFORE the write ------------------------
    tripwire_ok, tripwire_why = _resolver_tripwire(store)
    if not tripwire_ok:
        return False, (tripwire_why + " while the setup was running. Nothing "
                       "was stored; re-run the setup.")

    # -- 7. write the secret through the PINNED backend --------------------
    try:
        store.set_password(SERVICE, account, password)
    except Exception as exc:
        # F6: a raising setter is an AMBIGUOUS write, not a failed one. The
        # backend may have stored the value and then raised (timeout, reset
        # after commit). Returning "write failed" without looking left an
        # orphan credential live while the caller believed nothing had landed.
        return _resolve_ambiguous_write(store, account, password, previous,
                                        exc)

    try:
        # -- 8. the backend we actually wrote through must still be safe ----
        # Checking before the write proves intent; checking after proves which
        # backend received the value. The pin removes the re-resolution gap,
        # but an object can still change its own behaviour, so the identity is
        # re-read from the PINNED object (no resolver involved).
        post_ok, post_reason = _pinned_still_acceptable(store, platform)
        if not post_ok:
            raise SetupAborted(
                "the credential store backend was replaced during the write ("
                + post_reason + "), so the stored value cannot be trusted")
        # DETECT-ONLY (see _resolver_tripwire): compare where the resolver
        # points now with what we pinned, WITHOUT using it to write.
        post_ok, post_why = _resolver_tripwire(store)
        if not post_ok:
            raise SetupAborted(
                "the credential store backend changed during the write ("
                + post_why + ")")
        post_identity = store.identity()
        if post_identity != identity_at_probe:
            raise SetupAborted(
                "the credential store backend changed during the write ("
                + identity_at_probe + " -> " + post_identity + ")")

        stored = store.get_password(SERVICE, account) or ""
        if not hmac.compare_digest(stored, password):
            raise SetupAborted(
                "verification failed - the stored value does not match what "
                "was written")
        # -- 9. address + NOVA's own lookup -------------------------------
        # F1: the config write is the LAST fallible step that can be reverted
        # cheaply, so the flag is set before it and every later failure path
        # below restores the file to its exact previous bytes.
        config_touched = True
        config_note = _apply_config(facts, account)
        _resolved_email, resolved_password, source = \
            comms_agent.get_email_credentials()
        if source != "keyring" or resolved_password != password:
            raise SetupAborted(
                "NOVA's own lookup did not return the credential from the "
                "credential store (source: " + source + ")")
    except ConfigChanged as exc:
        # Only unwind OUR write: if another process has since replaced the
        # keyring entry, leave theirs alone and say so. F1: any config change
        # this run made is reverted, and the outcome is verified, not assumed.
        config_state = _restore_config_bytes(facts["config_path"],
                                            config_before_bytes,
                                            config_touched,
                                            facts.get("config_written_bytes"))
        restored = _rollback_if_ours(store, account, password, previous)
        return False, (str(exc) + ". "
                       + ("This run's credential was rolled back; the other "
                          "change was left intact."
                          if restored else
                          "The credential store was changed by another process, "
                          "so it was left untouched.")
                       + config_state
                       + " Nothing was reported as successful.")
    except (SetupAborted, OSError, comms_agent.ConfigLockTimeout) as exc:
        # Finding 5: ConfigLockTimeout is a RuntimeError, so it used to escape
        # this handler entirely - AFTER the new credential had been written -
        # leaving a live credential and no rollback. It is an expected failure
        # of the config transaction (the lock is taken in strict mode inside
        # _apply_config and again by the restore), so it belongs here.
        #
        # KeyboardInterrupt and SystemExit are deliberately NOT caught: they
        # are not transaction failures, and swallowing them would make Ctrl-C
        # and process exits unresponsive.
        config_state = _restore_config_bytes(facts["config_path"],
                                            config_before_bytes,
                                            config_touched,
                                            facts.get("config_written_bytes"))
        restored = _rollback(store, account, previous)
        return False, (str(exc) + ". The credential was rolled back"
                       + ("." if restored else " FAILED - remove the entry "
                          "'" + account + "' manually.")
                       + config_state
                       + " Nothing was reported as successful.")
    except Exception as exc:
        # Finding B: the handlers above cover the transaction failures this
        # code models. Anything ELSE raised after the credential-write
        # boundary - a RuntimeError from post-write backend verification, a
        # third-party backend's own exception type - used to escape with the
        # NEW credential still live and no rollback at all.
        #
        # `except Exception` deliberately does not catch BaseException, so
        # KeyboardInterrupt and SystemExit stay responsive and are never
        # converted into a rollback report.
        config_state = _restore_config_bytes(facts["config_path"],
                                            config_before_bytes,
                                            config_touched,
                                            facts.get("config_written_bytes"))
        restored = _rollback(store, account, previous)
        # Only the exception TYPE is reported. A backend's message can embed
        # the value it was handed, so the raw text is never echoed.
        return (False, "the credential setup hit an unexpected "
                       + type(exc).__name__ + " during the transaction. "
                       "The credential was rolled back"
                       + ("" if restored else " FAILED - remove the entry '"
                          + account + "' manually.")
                       + config_state
                       + " Nothing was reported as successful.")

    # Report the backend the write was PROVEN against, not whatever
    # get_keyring() answers now.
    message = ("App Password stored in " + (identity_at_probe or "unknown")
               + " under service '" + SERVICE + "', account '" + account
               + "'; " + config_note + ".")
    if not backend_is_native(keyring_module):
        message += (" WARNING: the classpath backend is not the platform's "
                    "native credential store - verify before relying on it.")

    if still_plaintext:
        if purge_plaintext:
            try:
                cfg = comms_agent._load_json(path, strict=True) or {}
                cfg.pop("app_password", None)
                if comms_agent._save_json(path, cfg):
                    message += (" Removed the stale plaintext app_password from "
                                "comms_config.json.")
                else:
                    message += (" Could not remove the stale plaintext "
                                "app_password; delete that key manually.")
            except comms_agent.ConfigUnreadable:
                message += (" A plaintext app_password is still present but the "
                            "file could not be re-read; delete the key manually.")
        else:
            message += (" WARNING: comms_config.json still holds a plaintext "
                        "app_password. NOVA ignores it; delete the key (or "
                        "re-run with --purge-plaintext).")
    return True, message


def _resolver_tripwire(store):
    """
    DETECT-ONLY: does the module resolver still answer with the pinned backend?

    This reads ``get_keyring()`` and compares its identity to the pinned
    object's; it never routes a storage call. Two reads per transaction
    (immediately before and immediately after the real write), where the old
    code resolved seven times and used whatever came back to *write*.

    Why keep it at all, when pinning already stops the write being redirected?
    Because pinning alone made the code strictly worse against one threat: a
    backend whose resolver starts answering with a plaintext backend used to be
    caught by the pre/post identity comparison, and pinning - which never
    re-resolves - cannot see it. Detection is cheap and fail-closed, so both
    defences are kept. Pinning stops the *write* being misrouted; the tripwire
    stops a *successful* report when the resolver has moved.
    """
    try:
        fresh = _identity_of(store.module.get_keyring())
    except Exception as e:
        return False, ("the active keyring backend could not be re-read ("
                       + type(e).__name__ + ")")
    pinned = store.identity()
    if fresh != pinned:
        return False, ("the active keyring backend changed to " + (fresh or
                       "<unknown>") + " (pinned: " + (pinned or "<unknown>")
                       + ")")
    return True, ""


def _pinned_still_acceptable(store, platform=None):
    """
    Re-validate the PINNED backend object (never re-resolve the module).

    F4: also verifies that the storage methods used for the write are still the
    ones captured at pin time. A same-class substitute swaps the bound callable
    for an identically-typed one, which the chain/identity checks above cannot
    see; ``methods_still_bound()`` can, and failing here stops the run from
    reporting success against a backend that changed underneath it.
    """
    platform = sys.platform if platform is None else platform
    if hasattr(store, "methods_still_bound") and not store.methods_still_bound():
        return False, ("the pinned backend's storage methods were replaced "
                       "after pinning")
    objects, cycle = _collect_chain_objects(store.backend, set())
    if cycle:
        return False, "the backend chain now contains a cycle"
    if not objects:
        return False, "the pinned backend disappeared"
    for obj in objects:
        identity = _identity_of(obj)
        if not identity:
            return False, "a pinned backend could no longer be identified"
        if backend_is_unsafe(identity):
            return False, ("an unsafe backend is now reachable (" + identity
                           + ")")
        if str(platform).startswith("win") and not windows_backend_is_trusted(obj):
            return False, ("on Windows only the genuine WinVaultKeyring is "
                           "accepted, but the chain now reaches " + identity)
    return True, ""


#: The account had no stored credential when the transaction started.
_KEYRING_MISSING = object()

#: The previous credential EXISTS but could not be read (F5). Distinct from
#: _KEYRING_MISSING on purpose: "unknown" must never be treated as "absent",
#: because the rollback for "absent" is a DELETE of whatever is there now.
_KEYRING_UNREADABLE = object()


def _rollback_if_ours(store, account, ours, previous):
    """
    Undo this run's write only when the entry still holds OUR value.

    Returns True when the store no longer holds our value (so the concurrent
    change is intact). If someone else already replaced it, do nothing.

    ``store`` is a :class:`PinnedStore` - the rollback runs through the same
    validated object as the write, so it cannot land in a different backend.
    """
    try:
        current = store.get_password(SERVICE, account)
    except Exception:
        return False
    if not hmac.compare_digest(current or "", ours):
        return True          # ours is already gone - nothing to undo
    return _rollback(store, account, previous)


def _resolve_ambiguous_write(store, account, password, previous, exc):
    """
    F6: the setter raised, but the value may or may not have landed.

    Reads the value back through the SAME pinned backend to find out, then
    either restores the previous credential or reports the write failure. When
    the resulting state cannot be determined, it says so - it never claims a
    rollback it did not verify.

    Returns ``(ok, message)`` and never includes the password. The caller has
    already established that ``previous`` is a readable value (F5 aborts before
    the write when it is not), so a restore is always possible here.
    """
    try:
        current = store.get_password(SERVICE, account)
    except Exception:
        return False, ("the credential store write raised "
                       + type(exc).__name__ + ", and the stored value could "
                       "not be read back, so whether the password was saved is "
                       "UNKNOWN. Nothing was reported as successful; check the "
                       "credential store for '" + account + "' before re-running.")

    if current is not None and hmac.compare_digest(current or "", password):
        # The write landed despite the exception. Undo it.
        restored = _rollback(store, account, previous)
        if restored:
            return False, ("the credential store write raised "
                           + type(exc).__name__ + " AFTER storing the value. "
                           "The new credential was rolled back and the previous "
                           "value restored. Nothing was reported as successful.")
        return False, ("the credential store write raised "
                       + type(exc).__name__ + " after storing the value, and the "
                       "rollback FAILED - the new credential may still be "
                       "active under '" + account + "'. Remove it manually. "
                       "Nothing was reported as successful.")

    # The value did not land: an ordinary write failure.
    return False, ("credential store write failed: " + type(exc).__name__
                   + " (nothing was stored).")


def _rollback(store, account, previous):
    """
    Undo this run's keyring write. Returns True when the previous state holds.

    If the account had no entry before, the entry is deleted; otherwise the old
    value is written back. ``_KEYRING_UNREADABLE`` is never restored *or*
    deleted: it returns False immediately, so the caller reports the failure
    instead of the code guessing. A rollback that cannot be completed is
    reported so the caller never claims success.

    ``store`` is a :class:`PinnedStore`. (It also accepts a plain keyring
    module for callers that predate pinning.)
    """
    if previous is _KEYRING_UNREADABLE:
        # F5 defence in depth: an unknown previous value must never reach the
        # delete branch. The capture step already aborts before the write, so
        # this is unreachable today - it exists so a future edit cannot turn
        # "unknown" back into "absent" and silently destroy a credential.
        return False
    try:
        if previous is _KEYRING_MISSING or previous is None or previous == "":
            store.delete_password(SERVICE, account)
            try:
                return store.get_password(SERVICE, account) in (None, "")
            except Exception:
                return False
        store.set_password(SERVICE, account, previous)
        try:
            return store.get_password(SERVICE, account) == previous
        except Exception:
            return False
    except Exception:
        return False


# ---------------------------------------------------------------------------
# verify through NOVA's own code path
# ---------------------------------------------------------------------------
def verify_with_nova(expected_password=None):
    """
    Ask NOVA itself for the credential. Returns (ok, message).

    Only the source and the account are reported - never the password.
    """
    try:
        email, password, source = comms_agent.get_email_credentials()
    except Exception as e:
        return False, "comms_agent raised " + type(e).__name__
    if not email:
        return False, ("NOVA has no Gmail address configured. Re-run this "
                       "script without --no-config, or set NOVA_GMAIL_ADDRESS.")
    if not password:
        return False, ("NOVA found the address but no password. A plaintext "
                       "app_password in comms_config.json is ignored by design, "
                       "so it cannot satisfy this check. Run this script to "
                       "store the App Password in the OS credential store.")
    if source == "env":
        return False, ("NOVA resolved the password from the environment "
                       "(NOVA_GMAIL_APP_PASSWORD / GMAIL_APP_PASSWORD), not the "
                       "credential store - so this would not prove the store "
                       "works. Unset the variable and re-run.")
    if source != "keyring":
        return False, ("NOVA resolved the password from '" + source + "', not "
                       "the credential store, so this cannot be treated as "
                       "success.")
    if expected_password is not None and not hmac.compare_digest(
            password, expected_password):
        return False, "NOVA retrieved a value that does not match what was stored."
    return True, ("NOVA retrieves the credential from the OS store (source: "
                  "keyring, account: " + email + "). Password not displayed.")


# ---------------------------------------------------------------------------
# SMTP login test - no message is sent
# ---------------------------------------------------------------------------
def test_smtp_login(email=None, password=None, smtp_module=None):
    """Authenticate to Gmail over SMTP. Sends nothing. Returns (ok, message)."""
    smtp_module = smtp_module or smtplib
    if email is None or password is None:
        email, password, _source = comms_agent.get_email_credentials()
    if not email or not password:
        return False, "no credentials available to test"
    try:
        with smtp_module.SMTP_SSL(SMTP_HOST, SMTP_PORT, timeout=25) as server:
            server.login(email, password)
            # intentionally NO sendmail / send_message call
        return True, ("SMTP login succeeded - the App Password is valid. "
                      "No email was sent.")
    except Exception as e:
        name = type(e).__name__
        if "SMTPAuthenticationError" in name:
            return False, ("Gmail rejected the App Password (it may have been "
                           "revoked or belongs to another account).")
        detail = comms_agent.redact_secrets(str(e), password)[:140]
        return False, name + ": " + detail


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def _status_line(label, value):
    print("  " + label.ljust(18) + ": " + str(value))


def main(argv=None, ask=input, ask_secret=None, platform=None):
    """
    CLI entry point.

    ``platform`` is a TEST SEAM, not a user-facing option: it is never bound to
    a command-line flag, so nobody can bypass the native Windows credential
    store restriction by typing something. It exists so the CLI's transaction
    behaviour can be exercised off-Windows, and it is threaded to exactly the
    same validation the real host would get.
    """
    ask_secret = ask_secret or getpass.getpass
    parser = argparse.ArgumentParser(
        description="Store the NOVA Gmail App Password in the OS credential "
                    "store (keyring). The value is never displayed.")
    parser.add_argument("--email", help="Gmail address (prompted if omitted)")
    parser.add_argument("--check", action="store_true",
                        help="verify retrieval only, store nothing")
    parser.add_argument("--test-auth", action="store_true",
                        help="SMTP login only - does not send any email")
    parser.add_argument("--no-config", action="store_true",
                        help="do not write the account name to comms_config.json")
    parser.add_argument("--purge-plaintext", action="store_true",
                        help="remove a stale plaintext app_password from "
                             "comms_config.json after a successful store")
    args = parser.parse_args(argv)

    print("NOVA Gmail credential setup")
    print("  keyring service  : " + SERVICE)
    print("  keyring account  : <your Gmail address>")
    print()

    kr = _keyring()
    if kr is None:
        print("ERROR: the 'keyring' package is missing. Run: pip install keyring",
              file=sys.stderr)
        return 1

    ok, why = backend_works(kr, platform=platform)
    if not ok:
        print("ERROR: the OS credential store is not usable: " + why,
              file=sys.stderr)
        print("       Nothing was saved. (No plaintext fallback exists.)",
              file=sys.stderr)
        return 1

    print("  backend          : " + backend_name(kr))
    print()

    # ---- check-only mode -------------------------------------------------
    if args.check:
        ok, msg = verify_with_nova()
        print(("OK   " if ok else "FAIL ") + msg)
        return 0 if ok else 1

    # ---- authentication test only ---------------------------------------
    if args.test_auth:
        ok, msg = verify_with_nova()
        print(("OK   " if ok else "FAIL ") + msg)
        if not ok:
            return 1
        # LOW-2: verify_with_nova() already asserts source == "keyring", but it
        # only compares against a known value in the store flow. Restate the
        # guarantee so a credential coming from env/config can never be mistaken
        # for a keyring success.
        _email, _password, source = comms_agent.get_email_credentials()
        if source != "keyring":
            print("FAIL the credential was resolved from '" + source
                  + "', not the OS store - SMTP test would not prove the keyring.")
            return 1
        ok, msg = test_smtp_login()
        print(("OK   " if ok else "FAIL ") + msg)
        return 0 if ok else 1

    # ---- prompt and store ------------------------------------------------
    email = args.email or ask("Gmail address: ")
    email = (email or "").strip()
    validated = validate_email(email)
    if not validated:
        print("ERROR: that does not look like an email address.", file=sys.stderr)
        return 2
    email = validated

    raw = ask_secret("New Google App Password (input hidden): ")
    password, error = validate_password(raw)
    del raw
    if error:
        print("ERROR: " + error, file=sys.stderr)
        return 2
    # Do not print the password, its length, or any derived value: length alone
    # narrows a brute-force search, and a "16 characters" count also implies the
    # user typed it correctly, which is a false reassurance before verification.
    print("  password         : [hidden]")

    ok, msg = store_credentials(email, password, keyring_module=kr,
                                write_config=not args.no_config,
                                purge_plaintext=args.purge_plaintext,
                                platform=platform)
    print(("OK   " if ok else "FAIL ") + msg)
    if not ok:
        del password
        return 1

    ok, msg = verify_with_nova(expected_password=password)
    del password
    print(("OK   " if ok else "FAIL ") + msg)
    if not ok:
        return 1

    print()
    print("Next step (optional, sends nothing):")
    print("  python setup_gmail_keyring.py --test-auth")
    return 0


if __name__ == "__main__":
    sys.exit(main())
