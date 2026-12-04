"""
NOVA Comms Agent - Phase 5: Email, Calendar, WhatsApp.
Sab kuch local config se (Gmail App Password), credentials kabhi code me nahi.
"""
import os
import sys
import json
import re
import time
import datetime
import threading
import webbrowser
import urllib.parse
from contextlib import contextmanager

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.environ.get("NOVA_COMMS_CONFIG_PATH") or os.path.join(BASE_DIR, "comms_config.json")
CONTACTS_PATH = os.environ.get("NOVA_CONTACTS_PATH") or os.path.join(BASE_DIR, "contacts.json")
CALENDAR_PATH = os.environ.get("NOVA_CALENDAR_PATH") or os.path.join(BASE_DIR, "calendar.json")

# ---- SEC-04: credential handling -------------------------------------------
# Priority: environment variables > OS credential store (keyring).
#
# The password is NEVER read from comms_config.json. A legacy plaintext
# `app_password` key is only detected so the user can be told to migrate it:
# its value is not returned, not logged, not printed and not deleted.
# The address is not a secret and may come from the config file.
ENV_EMAIL_KEYS = ("NOVA_GMAIL_ADDRESS", "NOVA_GMAIL_EMAIL", "GMAIL_ADDRESS")
ENV_PASSWORD_KEYS = ("NOVA_GMAIL_APP_PASSWORD", "GMAIL_APP_PASSWORD")
KEYRING_SERVICE = "nova-assistant"


def _env_first(keys):
    for key in keys:
        val = os.environ.get(key)
        if val and val.strip():
            return val.strip()
    return ""


def _keyring_module():
    """Optional keyring backend (never a hard dependency)."""
    try:
        import keyring
        return keyring
    except Exception:
        return None


def _normalized_account(email):
    """
    The single canonical keyring account name.

    Every writer stores under this form and every reader tries it first, so a
    credential written from "Boss@Gmail.com" is still found when the address
    arrives lower-cased from config or the environment.
    """
    return str(email or "").strip().lower()


def _keyring_get(email):
    if not email:
        return ""
    kr = _keyring_module()
    if kr is None:
        return ""
    # MEDIUM-1: one canonical form first, then the value exactly as supplied.
    # The fallback keeps entries written by older builds (which stored the
    # address as typed) readable while they are re-saved.
    candidates = []
    for account in (_normalized_account(email), str(email).strip()):
        if account and account not in candidates:
            candidates.append(account)
    for account in candidates:
        try:
            value = (kr.get_password(KEYRING_SERVICE, account) or "").strip()
        except Exception:
            value = ""
        if value:
            return value
    return ""


# NOTE (Phase 1B / Finding 1): there is deliberately NO credential-writing
# helper in this module. `_keyring_set()` used to live here and called
# ``keyring.set_password()`` with no backend identity gate, no round-trip probe
# and no rollback - a second, unverified path to the OS credential store.
# Every write now goes through ``setup_gmail_keyring.store_credentials()``,
# which owns probe, identity checks, preflight, verification and rollback.
# Do not add another writer here.


#: Returned in ``get_email_credentials()``'s third slot. There is deliberately
#: no ``"config"`` member: a plaintext file value can never authenticate.
CREDENTIAL_SOURCES = ("env", "keyring", "missing")


def _legacy_plaintext_present(cfg):
    """
    True when a non-empty legacy ``app_password`` sits in the config file.

    The value itself is never returned - only its presence. Callers use this to
    explain why authentication fails.
    """
    try:
        value = cfg.get("app_password")
    except AttributeError:
        return False
    return bool(str(value or "").strip())


def get_email_credentials():
    """
    Return ``(email, app_password, source)``.

    ``source`` is one of :data:`CREDENTIAL_SOURCES` - ``env``, ``keyring`` or
    ``missing``. It is never ``"config"``: the plaintext ``app_password`` field
    in comms_config.json is ignored, and its value is not returned, printed,
    logged or deleted. The address *is* read from the file when the environment
    does not provide one.

    Never logs or returns a partial password; callers must not print it.
    """
    cfg = _load_json(CONFIG_PATH) or {}
    email = _env_first(ENV_EMAIL_KEYS) or str(cfg.get("gmail") or "").strip()

    password = _env_first(ENV_PASSWORD_KEYS)
    if password:
        return email, password.replace(" ", ""), "env"

    password = _keyring_get(email)
    if password:
        return email, password.replace(" ", ""), "keyring"

    # Legacy plaintext is DETECTED (presence only) so the user can be told how
    # to fix it - the value is not used and not returned.
    if _legacy_plaintext_present(cfg):
        _warn_legacy_plaintext_once()
    return email, "", "missing"


_plaintext_warned = False


def _warn_legacy_plaintext_once():
    """
    Tell the user (once) that an ignored plaintext password still exists.

    Printed to stderr: it is a security notice, not command output. The secret
    is never included, and the key is not removed automatically.
    """
    global _plaintext_warned
    if _plaintext_warned:
        return
    _plaintext_warned = True
    print("[comms] SECURITY: comms_config.json still contains a plaintext "
          "app_password. NOVA IGNORES it - Gmail will not authenticate from "
          "the file. Run `python setup_gmail_keyring.py` to store it in the OS "
          "credential store, then delete the app_password key yourself.",
          file=sys.stderr)


def _reset_plaintext_warning():
    """Test helper: allow the one-time warning to fire again."""
    global _plaintext_warned
    _plaintext_warned = False


def email_setup_hint():
    """
    Actionable, secret-free instructions for a user with no usable credential.

    Shared by ``setup_email()`` and ``send_email()`` so the guidance cannot
    drift between the two entry points.
    """
    return ("Gmail app password nahi mila. Secure setup chalao:\n"
            "  1) pip install keyring\n"
            "  2) python setup_gmail_keyring.py\n"
            "  3) python setup_gmail_keyring.py --check\n"
            "  4) python setup_gmail_keyring.py --test-auth\n"
            "Ya NOVA_GMAIL_ADDRESS aur NOVA_GMAIL_APP_PASSWORD environment "
            "variables set karo. comms_config.json ka app_password IGNORE hota "
            "hai, isliye wahan plaintext password rakhne se email nahi jayega.")


def redact_secrets(text, secret=""):
    """
    Defensive redaction for any message that may include a credential.

    Phase 1B / Finding 4a: the credential can reach a message in three shapes,
    and all three must be removed:

    1. the stored value (no spaces) - what smtplib/imaplib receive,
    2. Google's display form, ``abcd efgh ijkl mnop`` - what the user pasted,
    3. the same display form with irregular spacing.

    Only the first was handled before, so an exception carrying the *spaced*
    form was returned verbatim. The spaced forms are generated from the
    no-space value by re-grouping in fours, which matches how Google shows an
    App Password.
    """
    raw = str(secret or "")
    compact = raw.replace(" ", "")
    out = str(text or "")
    if not compact:
        return out

    variants = {raw}
    if len(compact) >= 4:
        variants.add(compact)
        # Google's display form: groups of four.
        if len(compact) % 4 == 0:
            grouped = " ".join(compact[i:i + 4]
                               for i in range(0, len(compact), 4))
            variants.add(grouped)
            # ...and a pasted variant with different spacing/whitespace.
            variants.add("\t".join(compact[i:i + 4]
                                   for i in range(0, len(compact), 4)))
            variants.add("  ".join(compact[i:i + 4]
                                   for i in range(0, len(compact), 4)))

    # Longest first, so the spaced form is not partially eaten by the compact
    # form leaving stray digits behind.
    for variant in sorted(variants, key=len, reverse=True):
        if len(variant) >= 4:
            out = out.replace(variant, "[redacted]")
    return out


class ConfigUnreadable(Exception):
    """The file exists but cannot be parsed - callers must NOT overwrite it."""


def _load_json(path, default=None, strict=False, expect=dict):
    """
    Load a JSON config file.

    strict=False (default) keeps the historical lenient behaviour: a broken or
    missing file yields the default.
    strict=True raises ConfigUnreadable when the file exists but cannot be
    parsed, so a writer can refuse to truncate it (HIGH-1).

    ``expect`` is the top-level JSON type the caller can actually use, and it
    defaults to ``dict``. A file that parses but has the WRONG top-level shape
    (a list where a mapping is indexed, or a mapping where a list is appended
    to) is treated like a parse failure: the caller gets its default and, with
    ``strict=True``, a ConfigUnreadable so a writer refuses to overwrite it.

    This is deliberately caller-specific rather than a blanket rule. Every
    credential/configuration caller indexes the result as a mapping, so a
    truthy list there used to raise AttributeError far from the file - and for
    the Gmail preflight that happened *after* the credential was written.
    ``calendar.json`` is genuinely a LIST of events, so those callers pass
    ``expect=list``; rejecting it would silently empty a user's calendar on the
    next add.
    """
    try:
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, expect):
                raise ValueError(
                    "top-level JSON is " + type(data).__name__ + ", not a "
                    + expect.__name__)
            return data
    except Exception as e:
        print(f"[comms] load {path} fail: {e}")
        if strict:
            raise ConfigUnreadable(str(e)[:120])
    return default if default is not None else expect()


#: Restrictive creation mode for every configuration file NOVA writes.
_CONFIG_MODE = 0o600

#: Serialises NOVA's *own* configuration writers within one process.
#: A separate on-disk lock covers other NOVA processes (see ``_config_lock``).
_CONFIG_LOCK = threading.RLock()

#: Paths whose ``flock`` is already held by THIS thread.
#:
#: ``flock`` is per open file description, not per process, so taking it twice
#: from the same thread on two different descriptors blocks forever. Nesting is
#: real here - ``_apply_config()`` holds the lock and calls ``_save_json()``,
#: which takes it again - so re-acquisition by the same thread is skipped.
_CONFIG_HELD = threading.local()

try:                                    # POSIX advisory lock
    import fcntl as _fcntl
except Exception:                       # pragma: no cover - Windows
    _fcntl = None

try:                                    # Windows cross-process lock (F3)
    import msvcrt as _msvcrt
except Exception:                       # pragma: no cover - POSIX
    _msvcrt = None

#: F3: bounded cross-process lock acquisition.
#:
#: ``flock(LOCK_EX)`` with no timeout blocks forever if a holder dies or is
#: descheduled, so every acquisition is now non-blocking with a deadline. The
#: values are module-level so tests can shorten them.
LOCK_TIMEOUT = 10.0                     # seconds to keep retrying
LOCK_RETRY_INTERVAL = 0.05              # seconds between attempts


class ConfigLockTimeout(RuntimeError):
    """
    F3: the cross-process lock could not be acquired within ``LOCK_TIMEOUT``.

    Distinguishable on purpose: a caller that requires the guarantee (Gmail
    security-critical writes) must fail closed, and a caller that does not can
    choose to proceed - but neither can silently continue believing it held a
    lock it never got.
    """


def _try_lock_handle(handle):
    """
    One non-blocking cross-process lock attempt. Returns True when held.

    POSIX uses ``flock(LOCK_EX | LOCK_NB)``; Windows uses ``msvcrt.locking``
    over a single byte, which is the only cross-process lock the CRT offers.
    Both are non-blocking on purpose - the caller owns the retry/deadline.
    """
    if handle is None:
        return False
    try:
        if _fcntl is not None:
            _fcntl.flock(handle.fileno(), _fcntl.LOCK_EX | _fcntl.LOCK_NB)
            return True
        if _msvcrt is not None:
            handle.seek(0)
            _msvcrt.locking(handle.fileno(), _msvcrt.LK_NBLCK, 1)
            return True
    except Exception:
        return False
    return False


def _unlock_handle(handle):
    """Release a cross-process lock. Never raises."""
    if handle is None:
        return
    try:
        if _fcntl is not None:
            _fcntl.flock(handle.fileno(), _fcntl.LOCK_UN)
        elif _msvcrt is not None:
            handle.seek(0)
            _msvcrt.locking(handle.fileno(), _msvcrt.LK_UNLCK, 1)
    except Exception:
        pass


def _acquire_config_lock(lock_path, timeout=None, interval=None):
    """
    Acquire the cross-process lock with a bounded wait (F3).

    Returns ``(handle, error)``. ``handle`` is None on failure and ``error``
    says why - never silent, because a caller that believes it holds a lock it
    never got is worse off than one that knows it does not.

    The wait is BOUNDED: no path through this function can block indefinitely,
    which the old ``flock(LOCK_EX)`` could (a holder that dies, or is
    descheduled, blocked every other NOVA process forever).
    """
    timeout = LOCK_TIMEOUT if timeout is None else timeout
    interval = LOCK_RETRY_INTERVAL if interval is None else interval

    try:
        # 0o600 applies on creation; an existing lock file keeps its mode.
        fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, _CONFIG_MODE)
        handle = os.fdopen(fd, "r+")
    except Exception as e:
        return None, ("the lock file could not be opened ("
                      + type(e).__name__ + ")")

    # Windows needs at least one byte in the file before locking a range.
    try:
        if _msvcrt is not None and _fcntl is None:
            handle.seek(0)
            if not handle.read(1):
                handle.write("\0")
                handle.flush()
            handle.seek(0)
    except Exception:
        pass

    deadline = time.monotonic() + max(0.0, float(timeout))
    while True:
        if _try_lock_handle(handle):
            return handle, ""
        if time.monotonic() >= deadline:
            try:
                handle.close()
            except Exception:
                pass
            return None, ("the cross-process lock on " + lock_path +
                          " could not be acquired within "
                          + str(timeout) + "s")
        time.sleep(interval)


@contextmanager
def _config_lock(path, strict=False, timeout=None):
    """
    Serialise this process (threads) and cooperating NOVA processes.

    Phase 1B / Finding 3: a fingerprint check is only meaningful when the
    check and the replacement happen while the same lock is held. Callers that
    need that guarantee take this lock around BOTH steps.

    Scope of the guarantee - stated honestly:

    * it covers threads in this process and every NOVA process that uses this
      helper, on POSIX (``fcntl``) and Windows (``msvcrt``),
    * it does NOT constrain an arbitrary editor or program that knows nothing
      about the lock. There is no portable filesystem compare-and-swap, so a
      foreign writer can still land between our read and our write. The
      fingerprint check in ``setup_gmail_keyring._apply_config()`` detects the
      common case (the file changed while the setup was running) but cannot
      make a foreign writer's race impossible.

    ``strict`` (F3) decides what happens when the cross-process lock cannot be
    taken: with ``strict=False`` the historic best-effort behaviour is kept
    (the in-process RLock still serialises this process's own threads, and a
    warning is printed); with ``strict=True`` - used for Gmail
    security-critical writes - a ``ConfigLockTimeout`` is raised, so the caller
    fails closed instead of writing without the guarantee it asked for.

    Acquisition is BOUNDED (see ``_acquire_config_lock``): it can no longer
    block indefinitely.

    The lock file is created ``0o600`` next to the target and is never
    deleted: unlinking a lock file that another process is holding open is the
    classic way to turn a working lock into no lock at all.
    """
    lock_path = os.path.abspath(str(path)) + ".lock"
    with _CONFIG_LOCK:
        held = getattr(_CONFIG_HELD, "paths", None)
        if held is None:
            held = _CONFIG_HELD.paths = set()

        if lock_path in held:
            # This thread already owns the cross-process lock for this path
            # (nested call, e.g. _apply_config -> _save_json). Re-locking on a
            # second descriptor would deadlock, so only the in-process RLock is
            # re-entered - which it can be, recursively.
            yield
            return

        handle, error = _acquire_config_lock(lock_path, timeout=timeout)
        if handle is None:
            if strict:
                raise ConfigLockTimeout(error)
            print(f"[comms] lock {lock_path} unavailable: {error}")

        held.add(lock_path)
        try:
            yield
        finally:
            held.discard(lock_path)
            if handle is not None:
                _unlock_handle(handle)
                try:
                    handle.close()
                except Exception:
                    pass


def _harden(path):
    """
    Apply per-user protection and report what actually happened.

    ``file_security.harden_file()`` returns ``(ok, mechanism)`` where mechanism
    is ``"acls"`` (Windows), ``"chmod"`` (POSIX, or the weak Windows fallback)
    or ``""`` on total failure. Calling it and ignoring the result - which the
    previous implementation did - is how a world-readable config file survives
    a "hardening" step, so the result is inspected and logged here.
    """
    try:
        import file_security
    except Exception:
        return False, ""
    try:
        ok, mechanism = file_security.harden_file(path)
    except Exception as e:
        print(f"[comms] harden {path} fail: {e}")
        return False, ""
    if not ok:
        print(f"[comms] harden {path} fail: file permissions were not restricted")
    return bool(ok), mechanism or ""


def _harden_and_verify(path):
    """
    Hardening AND the mode check that goes with it, in one place.

    ``_harden()`` reports what the mechanism claimed; this also inspects the
    resulting mode so a ``chmod`` that silently did nothing cannot be reported
    as protection. Returns ``(ok, message)``; an empty message means success.

    Shared by the strict configuration write and by the rollback restore, so
    both paths enforce exactly the same protection contract. On Windows
    ``file_security.harden_file()`` reports the weak ``os.chmod`` fallback as
    NOT hardened, so this returns False there rather than waving it through.
    """
    hardened, mechanism = _harden(path)
    if not hardened:
        return False, "file permissions could not be restricted"
    if mechanism == "chmod":
        try:
            mode = os.stat(path).st_mode & 0o777
        except Exception:
            mode = None
        if mode is not None and mode != _CONFIG_MODE:
            return False, ("mode is " + oct(mode) + " instead of "
                           + oct(_CONFIG_MODE))
    return True, ""


def _write_json_atomic(path, data, strict_protection=False):
    """
    Write ``data`` as JSON to ``path`` via a same-directory temp + os.replace.

    Returns ``(ok, message)``.

    ``strict_protection`` (F2) separates "the content reached the disk" from
    "the file is actually protected". With the default ``False`` the historic
    contract is preserved for calendar/contacts/WhatsApp callers: a write that
    lands but cannot be hardened still returns ``ok=True`` with an honest
    message. With ``True`` - used by Gmail credential setup, where the config
    is secret-adjacent - any hardening failure returns ``ok=False``, because
    reporting an unprotected file as a secure success is exactly the bug being
    fixed.

    Strict mode also refuses to INSTALL a file whose protection could not be
    established: when the temp copy cannot be hardened, the write is aborted
    before ``os.replace``, the temp file is removed, and the previous live
    config is left byte-for-byte intact. The default contract keeps the old
    behaviour (install, then report the window in the message).

    The live file is never opened for writing, so a crash, ``SIGKILL``, power
    loss or full disk can no longer leave a truncated or half-written
    configuration behind (Finding 3: the old code used ``O_TRUNC`` on the live
    file).

    Permissions: the temp file is created ``0o600`` from the start - and
    because ``os.replace()`` installs a *new* inode, that mode also finally
    applies to files that already existed. The old ``os.open(..., 0o600)``
    only set the mode on first creation, so an existing ``0644``
    ``comms_config.json`` stayed ``0644`` forever.

    Windows: ``os.replace`` needs the temp on the same volume, which ``dir``
    guarantees. The replacement inherits the *directory* ACL rather than the
    replaced file's explicit ACL, so ``_harden()`` is called again afterwards,
    on the real path. That ordering is WINDOWS NOT VERIFIED.
    """
    directory = os.path.dirname(os.path.abspath(path)) or "."
    tmp_path = None
    try:
        os.makedirs(directory, exist_ok=True)
    except Exception as e:
        return False, "cannot create " + directory + ": " + type(e).__name__
    try:
        import tempfile
        fd, tmp_path = tempfile.mkstemp(prefix=".comms-", suffix=".tmp",
                                        dir=directory)
    except Exception as e:
        return False, "cannot create a temporary file: " + type(e).__name__
    try:
        try:
            os.chmod(tmp_path, _CONFIG_MODE)     # explicit, not umask-dependent
        except Exception:
            pass
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())                 # durability before replace
        # Harden the temp file BEFORE it becomes the live file, so the live
        # path is never briefly unprotected.
        tmp_hardened, tmp_mechanism = _harden(tmp_path)
        if strict_protection and not tmp_hardened:
            # F2: a strict caller must not install a file whose protection
            # could not be established. Abort here - before os.replace - so
            # the previous live config is never replaced. The finally block
            # below removes the temp file.
            return False, ("refusing to install the file: the temporary copy "
                           "could not be hardened, so " + str(path) + " was "
                           "left unchanged")
        os.replace(tmp_path, path)               # atomic on the same volume
        tmp_path = None
    except Exception as e:
        return False, type(e).__name__ + ": " + str(e)[:120]
    finally:
        # Never leave a temp file behind, on any path out of this function.
        if tmp_path:
            try:
                os.unlink(tmp_path)
            except Exception:
                pass

    # Re-apply protection to the installed file (the replace installed a new
    # inode; on Windows that inode carries the directory ACL, not the old
    # file's explicit ACL). A failure here is never swallowed.
    verified, why = _harden_and_verify(path)
    if not verified:
        message = "written, but " + why
        return (False if strict_protection else True), message
    if not tmp_hardened:
        # Non-strict path only: strict mode aborted before os.replace, so the
        # installed file IS hardened here. Reported so the window is visible.
        return True, ("written, but the temporary copy could not be hardened "
                      "before it was moved into place")
    return True, ""


def _save_json(path, data, strict_protection=False):
    """
    Persist ``data`` to ``path``. Returns True only on a complete, hardened write.

    Shared by Gmail, WhatsApp, calendar and contacts, so its contract is
    "either the old file, or the complete new file" - never a partial one.

    F2: ``strict_protection=True`` makes a write that succeeds but cannot be
    hardened report failure, so a caller handling secrets never announces a
    secure success over an unprotected file. The default keeps the historic
    behaviour for every unrelated caller.
    """
    with _config_lock(path):
        ok, message = _write_json_atomic(path, data,
                                         strict_protection=strict_protection)
    if ok:
        if message:
            print(f"[comms] save {path}: {message}")
        return True
    print(f"[comms] save {path} fail: {message}")
    return False


# ================= EMAIL =================

def _authoritative_writer():
    """
    Import the authoritative credential writer lazily.

    Circular import: ``setup_gmail_keyring`` imports this module at load time
    (``import comms_agent`` at its top level, for ``KEYRING_SERVICE``). Importing
    it at the top of *this* module would deadlock the pair, so the import has
    to happen inside the function.

    Returns the module, or None when it cannot be imported.
    """
    try:
        import setup_gmail_keyring
        return setup_gmail_keyring
    except Exception as e:
        print(f"[comms] setup_gmail_keyring unavailable: {type(e).__name__}")
        return None


def setup_email(args):
    """Gmail + App Password save karo. Args: {email, app_password}

    SEC-04 / Phase 1B: the secret is written ONLY to the OS credential store,
    and only through ``setup_gmail_keyring.store_credentials()``.

    That function owns the single authoritative transaction: backend identity
    gate, round-trip probe, config preflight, previous-credential capture,
    write, read-back, address update, NOVA's own lookup, and rollback. This
    wrapper adds nothing of its own - it validates the caller's input, adapts
    the ``(ok, message)`` contract to the plain string the tool router expects,
    and reports the outcome.

    Arguments order inside the writer (verified, not assumed):
      1 validate input -> 2 identify/validate backend -> 3 preflight config
      -> 4 resolve the address NOVA will use -> 5 capture previous credential
      -> 6 write -> 7 read back and compare -> 8 update the address
      -> 9 verify NOVA's own lookup -> 10 success only if all of it held.
    """
    email = (args.get("email") or "").strip()
    app_password = (args.get("app_password") or args.get("password") or "").strip()
    if "@" not in email:
        return "Gmail address do, jaise: pappu210089@gmail.com"
    if len(app_password.replace(" ", "")) < 10:
        return ("App password chahiye (normal password nahi). "
                "Google Account -> Security -> 2-Step Verification -> App passwords se banao "
                "(16 char, xxxx xxxx format).")

    writer = _authoritative_writer()
    if writer is None:
        return ("Gmail setup tool load nahi hua (setup_gmail_keyring.py). "
                "Wahi script directly chalao: python setup_gmail_keyring.py\n"
                "Kuch bhi save nahi kiya.")

    # An environment password outranks the credential store in
    # get_email_credentials(). Storing anyway would be pointless at best and a
    # lie at worst ("saved") because NOVA would never read the stored value, so
    # say plainly which source wins and how to switch.
    if _env_first(ENV_PASSWORD_KEYS):
        return ("NOVA_GMAIL_APP_PASSWORD environment variable set hai, aur wahi "
                "priority leta hai - isliye jo password aapne diya wo abhi use "
                "nahi hoga aur keyring mein bhi nahi save kiya gaya.\n"
                "Keyring-based setup par switch karne ke liye:\n"
                "  1) environment variable hatao (setx NOVA_GMAIL_APP_PASSWORD \"\")\n"
                "  2) terminal restart karo\n"
                "  3) python setup_gmail_keyring.py chalao\n"
                "Jab tak environment variable set hai, NOVA wahi password use "
                "karega - keyring entry nahi.")

    try:
        ok, message = writer.store_credentials(
            email, app_password, config_path=CONFIG_PATH)
    except Exception as e:
        # The writer is supposed to return (ok, message) rather than raise; if
        # it ever raises, report it without the secret and without claiming
        # anything was saved.
        return ("Gmail setup fail (" + type(e).__name__ + ") - kuch bhi save "
                "nahi kiya.\n" + email_setup_hint())
    finally:
        del app_password                # drop the secret from this frame

    if ok:
        return "Email setup ho gaya. " + message
    return ("Email setup NAHI hua. " + message + "\n" + email_setup_hint())


def send_email(args):
    """Gmail SMTP se email bhejo. Args: {to, subject, body}"""
    to = (args.get("to") or args.get("recipient") or args.get("email") or "").strip()
    subject = (args.get("subject") or args.get("sub") or "NOVA message").strip()
    body = (args.get("body") or args.get("message") or args.get("text") or "").strip()
    if not to or "@" not in to:
        contacts = _load_json(CONTACTS_PATH)
        for name, info in contacts.items():
            if name.lower() == to.lower() and "@" in str(info.get("email", "")):
                to = info["email"]
                break
    if not to or "@" not in to:
        return "Kisko bhejna hai? Email address ya saved contact bolo."
    if not body:
        return "Email ka content (body) kya hai?"

    gmail, app_password, cred_source = get_email_credentials()
    if not gmail or not app_password:
        if not gmail:
            return ("Kisko bhejna hai wo to pata hai, par Gmail address set nahi "
                    "hai.\n" + email_setup_hint())
        return "Email setup nahi hua.\n" + email_setup_hint()
    try:
        import smtplib
        from email.mime.text import MIMEText
        msg = MIMEText(body, "plain", "utf-8")
        msg["Subject"] = subject
        msg["From"] = gmail
        msg["To"] = to
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30) as s:
            s.login(gmail, app_password)
            s.sendmail(gmail, [to], msg.as_string())
        return f"Email bhej diya: {to} (subject: {subject})"
    except smtplib.SMTPAuthenticationError:
        return ("Gmail login fail. App password sahi hai? "
                "Normal password nahi, 16-digit App Password chahiye "
                "(credential source: " + cred_source + ").")
    except Exception as e:
        return "Email fail: " + redact_secrets(str(e), app_password)[:120]


_EMAIL_NOISE = ("learn more", "get started", "unsubscribe", "view in browser",
                "terms of service", "privacy policy", "help us improve",
                "this email was sent", "manage your", "preferences", "reset password")


def _clean_email_body(body, max_len=170):
    """Raw email body -> voice-friendly snippet (URL/noise lines hata ke)."""
    body = re.sub(r"https?://\S+|www\.\S+", " ", str(body or ""))
    body = re.sub(r"\[([^\]]{1,40})\]\([^)]*\)", r"\1", body)
    body = re.sub(r"\s+", " ", body).strip()
    sents = re.split(r"(?<=[.!])\s+", body)
    keep = []
    for s in sents:
        sl = s.lower().strip()
        if len(sl) < 12 or any(n in sl for n in _EMAIL_NOISE):
            continue
        keep.append(s.strip())
        if sum(len(x) for x in keep) >= max_len:
            break
    snippet = " ".join(keep)[:max_len].strip(" ,;:-")
    if not snippet:
        snippet = body[:max_len]
    return snippet or "(koi text nahi)"


def read_email(args):
    """Inbox se latest emails - voice-friendly compact format. Args: {n}

    Phase 1B / Finding 4: two defects fixed here.

    * 4a - the previous ``except`` returned ``str(e)[:120]`` unredacted, so an
      exception text containing the App Password was handed straight back to
      the caller - which means into the console, the logs and the TTS reply.
      Every failure now goes through ``redact_secrets()``.
    * 4b - ``IMAP4_SSL`` was a bare object whose ``logout()`` sat only on the
      success path, so a login, search, fetch or parse failure leaked the
      socket and kept the Gmail auth session open. A ``finally`` now closes it
      on every path, including early returns.
    """
    n = int(args.get("n") or args.get("limit") or 5)
    gmail, app_password, cred_source = get_email_credentials()
    if not gmail or not app_password:
        # Finding 6: send_email({}) reports "who should I send to?" - a
        # misleading missing-RECIPIENT prompt for what is really a missing
        # CREDENTIAL problem. It also never needed SMTP. Return setup guidance
        # directly, without touching the network and without reading - let
        # alone revealing - any legacy plaintext app_password still sitting in
        # the config file (that value is deliberately NOT used any more).
        note = ""
        try:
            if _legacy_plaintext_present(_load_json(CONFIG_PATH) or {}):
                note = (" (comms_config.json me purana app_password hai, lekin "
                        "wo ab use nahi hota - usse delete kar dena behtar hai.)")
        except Exception:
            pass
        return ("Gmail inbox read karne ke liye email setup chahiye. Bolo: "
                "'setup email <gmail> <app password>' ya tool setup_email use "
                "karo (Google me App Password banao)." + note)
    mail = None
    try:
        import imaplib
        import email as email_lib
        from email.header import decode_header
        mail = imaplib.IMAP4_SSL("imap.gmail.com", 993)
        mail.login(gmail, app_password)
        mail.select("inbox")
        status, data = mail.search(None, "ALL")
        if status != "OK":
            return "Inbox read fail."
        ids = data[0].split()[-n:][::-1]
        out = [f"Inbox ke latest {len(ids)} emails:"]
        for i, mid in enumerate(ids, 1):
            st, msg_data = mail.fetch(mid, "(BODY.PEEK[])")
            if st != "OK":
                continue
            msg = email_lib.message_from_bytes(msg_data[0][1])
            frm, _ = decode_header(msg.get("From", ""))[0] if msg.get("From") else (b"", None)
            if isinstance(frm, bytes):
                frm = frm.decode("utf-8", "ignore")
            subj, _ = decode_header(msg.get("Subject", ""))[0] if msg.get("Subject") else (b"", None)
            if isinstance(subj, bytes):
                subj = subj.decode("utf-8", "ignore")
            body = ""
            if msg.is_multipart():
                for part in msg.walk():
                    if part.get_content_type() == "text/plain":
                        payload = part.get_payload(decode=True)
                        if payload:
                            body = payload.decode("utf-8", "ignore")
                            break
            else:
                payload = msg.get_payload(decode=True)
                if payload:
                    body = payload.decode("utf-8", "ignore")
            body = " ".join(body.split())[:1200]
            subj = re.sub(r"\s+", " ", str(subj)).strip()[:70]
            frm = re.sub(r"\s+", " ", str(frm)).strip()
            if "<" in frm:
                frm = frm.split("<")[0].strip() or frm
            snippet = _clean_email_body(body, max_len=170)
            out.append(f"{i}. {subj or '(no subject)'} | {frm[:40]}: {snippet}")
        return "\n".join(out)
    except Exception as e:
        # 4a: the resolved password never reaches the caller.
        return f"Read email fail: {redact_secrets(str(e), app_password)[:120]}"
    finally:
        # 4b: close on success, on failure and on early return alike. logout()
        # is preferred (it ends the IMAP session); close() is the fallback when
        # logout() itself fails, because a half-open socket is worse than a
        # closed one.
        if mail is not None:
            try:
                mail.logout()
            except Exception:
                try:
                    mail.close()
                except Exception:
                    pass


# ================= CALENDAR =================

def _parse_when(when_text):
    """Natural Hinglish time -> datetime.
    Order: 1) '25 dec shaam 6 baje' date+time (clock via reminders rules)
           2) explicit formats  3) reminders parser (kal/parso/aaj, relative,
           baje, subah/shaam/raat)  4) next week  5) date-only.
    Year hamesha explicit inject hota hai (Py3.14 DeprecationWarning avoid)."""
    if not when_text:
        return None
    now = datetime.datetime.now()
    low = when_text.lower().strip()
    low = re.sub(r"\bsept\b", "sep", low)          # sept -> sep (strptime friendly)
    titled = re.sub(r"(?i)\bsept\b", "Sep", when_text.strip())

    def _with_year(dt):
        if dt < now:
            dt = dt.replace(year=dt.year + 1)
        return dt

    # 1. "25 dec 10 baje" / "25 sep shaam 6 baje" / "25/12 10:30" - date + time.
    #    The clock part uses the same rules as reminders (shaam/subah/raat,
    #    am/pm only for 1-12, "5 baje" on a later day = 17:00, HH:MM = 24h).
    m = re.match(r"^(\d{1,2}(?:\s+[a-z]{3,9}|/\d{1,2}))\s+(.+)$", low)
    if m and not re.search(r"\d{4}", low):
        date_part, clock_text = m.group(1), m.group(2)
        try:
            import reminders
            clock = reminders.parse_clock_on_day(clock_text)
        except Exception:
            clock = None
        if clock:
            hh, mn, next_day = clock
            base = None
            for fmt in ("%d %b %Y", "%d %B %Y"):
                try:
                    base = datetime.datetime.strptime(f"{date_part.title()} {now.year}", fmt)
                    break
                except ValueError:
                    continue
            if base is None:
                try:
                    base = datetime.datetime.strptime(f"{date_part}/{now.year}", "%d/%m/%Y")
                except ValueError:
                    base = None
            if base is not None:
                dt = base.replace(hour=hh, minute=mn)
                if next_day:                    # "25 dec raat 2 baje" = 26 dec 02:00
                    dt += datetime.timedelta(days=1)
                return _with_year(dt)           # year decided on the final moment

    # 2. Explicit year-wala formats: "25 dec 2026 18:30", "2026-12-25 18:30"
    for fmt in ("%d %b %Y %H:%M", "%d %B %Y %H:%M", "%d/%m/%Y %H:%M", "%Y-%m-%d %H:%M"):
        try:
            return _with_year(datetime.datetime.strptime(titled, fmt))
        except ValueError:
            continue
    # Year-less time: "25 dec 10:30" -> year inject
    for fmt in ("%d %b %H:%M", "%d %B %H:%M", "%d/%m %H:%M"):
        try:
            return _with_year(datetime.datetime.strptime(f"{titled} {now.year}", fmt + " %Y"))
        except ValueError:
            continue

    # 3./4. kal/parso/aaj, relative, baje, shaam/subah - reminders ka parser.
    #    (The old separate "kal" branch matched "kal" inside words and read
    #    "kal shaam 7 baje" as 07:00.)
    try:
        import reminders
        t = reminders._parse_time(when_text)
        if t:
            return t
    except Exception:
        pass
    nw = re.search(r"(?<![a-z])(next week|agle hafte(?: me| mein)?)(?![a-z])", low)
    if nw:
        rest = (low[:nw.start()] + " " + low[nw.end():]).strip()
        day = now + datetime.timedelta(days=7)
        if not rest:
            return day                          # "next week" alone: same time, 7 days later
        try:
            import reminders
            clock = reminders.parse_clock_on_day(rest)
        except Exception:
            clock = None
        if not clock:
            return None                         # a time we cannot read is never dropped
        hh, mn, next_day = clock
        dt = day.replace(hour=hh, minute=mn, second=0, microsecond=0)
        return dt + datetime.timedelta(days=1) if next_day else dt

    # 5. Date-only: "25 sep", "25/12", "25 sep 2026" -> 9 AM
    for fmt in ("%d %b %Y", "%d %B %Y", "%d/%m/%Y"):
        try:
            return _with_year(datetime.datetime.strptime(titled, fmt).replace(hour=9, minute=0))
        except ValueError:
            continue
    for fmt in ("%d %b", "%d %B", "%d/%m"):
        try:
            base = datetime.datetime.strptime(f"{titled} {now.year}", fmt + " %Y")
            return _with_year(base.replace(hour=9, minute=0))
        except ValueError:
            continue
    return None


def calendar_add(args):
    """Calendar event add karo. Args: {title, when, notes}"""
    title = (args.get("title") or args.get("text") or args.get("event") or "").strip()
    when_text = (args.get("when") or args.get("time") or args.get("date") or "").strip()
    notes = (args.get("notes") or args.get("details") or "").strip()
    if not title:
        return "Event ka naam kya hai?"
    if not when_text:
        return "Kab hai? Jaise: 'kal 6 baje', '25 sept 10 baje', '5 minute baad'."
    target = _parse_when(when_text)
    if not target:
        return f"'{when_text}' samajh nahi aaya. Aise bolo: 'kal subah 9 baje', '25 sept 6 baje'."
    events = _load_json(CALENDAR_PATH, [], expect=list)
    events.append({
        "title": title,
        "when": target.isoformat(),
        "notes": notes,
        "created": datetime.datetime.now().isoformat(),
    })
    _save_json(CALENDAR_PATH, events)
    when_str = target.strftime("%d %b %I:%M %p")
    return f"Calendar me add ho gaya: '{title}' - {when_str}"


def calendar_list(args):
    """Events list karo. Args: {when: today|tomorrow|week|all}"""
    filter_ = (args.get("when") or args.get("filter") or "upcoming").lower()
    events = _load_json(CALENDAR_PATH, [], expect=list)
    if not events:
        return "Calendar khaali hai. 'kal 6 baje meeting' bolo, add kar dunga."
    now = datetime.datetime.now()
    start = now
    end = None
    if filter_ == "today":
        end = now.replace(hour=23, minute=59, second=59)
    elif filter_ == "tomorrow":
        start = (now + datetime.timedelta(days=1)).replace(hour=0, minute=0, second=0)
        end = start.replace(hour=23, minute=59, second=59)
    elif filter_ == "week":
        end = now + datetime.timedelta(days=7)
    out_ev = []
    for e in events:
        try:
            t = datetime.datetime.fromisoformat(e["when"])
        except Exception:
            continue
        if t >= start and (end is None or t <= end):
            out_ev.append((t, e))
    out_ev.sort(key=lambda x: x[0])
    if not out_ev:
        return f" '{filter_}' me koi event nahi."
    lines = [f"Calendar ({len(out_ev)} events):"]
    for t, e in out_ev:
        when_str = t.strftime("%a %d %b %I:%M %p")
        lines.append(f"  {when_str} - {e['title']}" + (f" ({e['notes']})" if e.get("notes") else ""))
    return "\n".join(lines)


def calendar_delete(args):
    """Event delete. Args: {title}"""
    title = (args.get("title") or args.get("text") or "").strip().lower()
    if not title:
        return "Ksa event delete karna hai? Title bolo."
    events = _load_json(CALENDAR_PATH, [], expect=list)
    keep = [e for e in events if title not in e.get("title", "").lower()]
    removed = len(events) - len(keep)
    if not removed:
        return f"'{title}' jaisa koi event nahi."
    _save_json(CALENDAR_PATH, keep)
    return f"{removed} event delete kar diya: '{title}'"


# ================= NUMBER NORMALIZER (STT fix) =================
# Whisper number-words ko garble karta hai: "nine eight seven..." / "nau aath..." /
# "987654321O" -> sab 10-digit me lao.

_DEV_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")

_WORD_DIGITS = {
    # English
    "zero": "0", "oh": "0", "one": "1", "two": "2", "three": "3", "four": "4",
    "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9",
    # Romanized Hindi / Hinglish
    "shunya": "0", "sunya": "0", "sifar": "0",
    "ek": "1", "do": "2", "teen": "3", "tin": "3", "char": "4", "chaar": "4",
    "panch": "5", "paanch": "5", "pach": "5",
    "chhe": "6", "chah": "6", "che": "6", "chey": "6",
    "saat": "7", "sat": "7",
    "aath": "8", "ath": "8",
    "nau": "9",
    # Devanagari words
    "शून्य": "0",
    "एक": "1", "दो": "2", "तीन": "3",
    "चार": "4", "पांच": "5",
    "पाँच": "5", "छह": "6",
    "सात": "7", "आठ": "8", "नौ": "9",
}
_MULTIPLIERS = {"double": 2, "duple": 2, "doublet": 2, "triple": 3, "druble": 2}


def _to_digits(text):
    """STT text -> digits string. English/Hinglish/Devanagari digit-words sab pakadta hai.
    Saare digits wapas (koi truncation nahi); format check caller karta hai."""
    if not text:
        return ""
    t = str(text).lower().translate(_DEV_DIGITS)
    out = []
    tokens = re.findall(r"[a-z0-9ऀ-ॿ]+", t)
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        # numeric/alphanumeric token (letter confusions: O->0, l->1, S->5)
        if re.search(r"\d", tok):
            fixed = tok.translate(str.maketrans({"o": "0", "l": "1", "s": "5", "b": "6", "g": "9", "z": "2"}))
            out.append(re.sub(r"\D", "", fixed))
            i += 1
            continue
        # multiplier: "double nine" -> 99
        if tok in _MULTIPLIERS and i + 1 < len(tokens) and tokens[i + 1] in _WORD_DIGITS:
            out.append(_WORD_DIGITS[tokens[i + 1]] * _MULTIPLIERS[tok])
            i += 2
            continue
        # word digit
        if tok in _WORD_DIGITS:
            out.append(_WORD_DIGITS[tok])
            i += 1
            continue
        i += 1
    digits = "".join(out)
    return digits


# ================= WHATSAPP =================

def save_contact(args):
    """Contact save. Args: {name, phone, email} - STT number-words auto-normalize."""
    name = (args.get("name") or args.get("contact") or "").strip()
    phone = (args.get("phone") or args.get("number") or "").strip()
    email = (args.get("email") or "").strip()
    if not name:
        return "Contact ka naam kya hai?"
    if not phone and not email:
        return "Phone number ya email do."
    if phone:
        source = phone
        digits = _to_digits(phone)
        if len(digits) < 10:
            # LLM ne number kisi aur field me daala ho toh poora scan karo
            scan = " ".join(str(v) for v in args.values())
            d2 = _to_digits(scan)
            if len(d2) >= 10:
                source, digits = scan, d2
                # Typed number inside other text: use exactly that number (keeps '+').
                typed = [m.group(0).strip() for m in _WA_PHONE_LIKE.finditer(scan)
                         if len(_wa_digits(m.group(0))) >= 10]
                if len(typed) == 1:
                    source = typed[0]
        # Full international number, stored WITH '+': a foreign number is never
        # truncated to its last 10 digits (that would later be read as Indian).
        full = _wa_international_digits(source) if len(digits) >= 10 else ""
        if full:
            phone = "+" + full
        elif len(digits) >= 10:
            return (f"Number '{digits}' ka format safe nahi laga (country code?), save nahi kiya. "
                    f"Indian number 10 digit me bolo, videsh ka + country code ke saath: "
                    f"save contact {name} number +1 415 555 2671")
        elif digits:
            return (f"Number adhoora sunai diya: '{digits}' (10 digit chahiye). "
                    f"Dobara bolo, ya TYPE karo: save contact {name} number 9876543210")
        else:
            return (f"Number samajh nahi aaya ('{phone[:40]}'). "
                    f"Dobara bolo, ya TYPE karo: save contact {name} number 9876543210")
    contacts = _load_json(CONTACTS_PATH)
    contacts[name] = {"phone": phone, "email": email, "saved": datetime.datetime.now().isoformat()}
    _save_json(CONTACTS_PATH, contacts)
    return f"Contact save ho gaya: {name} ({phone or email})"


def _resolve_contact(name_or_phone):
    """name ya number -> (phone, email)."""
    raw = (name_or_phone or "").strip()
    digits = "".join(ch for ch in raw if ch.isdigit())
    if len(digits) < 10:
        d = _to_digits(raw)
        if len(d) >= 10:
            digits = d
    if len(digits) >= 10:
        return digits[-10:], ""
    contacts = _load_json(CONTACTS_PATH)
    for name, info in contacts.items():
        if name.lower() == raw.lower() or raw.lower() in name.lower():
            return str(info.get("phone", "")).strip(), str(info.get("email", "")).strip()
    try:
        import memory
        val = memory.get_fact(raw.lower().replace(" ", "_"))
        if val:
            d = "".join(ch for ch in val if ch.isdigit())
            if len(d) >= 10:
                return d, ""
    except Exception:
        pass
    return "", ""


def _wa_desktop_installed():
    """WhatsApp Desktop installed hai?"""
    import glob
    try:
        if glob.glob(os.path.expandvars(r"%LOCALAPPDATA%\Packages\5319275A.WhatsAppDesktop_*")):
            return True
        for pat in (r"%ProgramFiles%\WhatsApp\WhatsApp.exe",
                    r"%LOCALAPPDATA%\Programs\WhatsApp\WhatsApp.exe"):
            if os.path.exists(os.path.expandvars(pat)):
                return True
    except Exception:
        pass
    return False


def _wa_activate(w):
    try:
        w.activate()
    except Exception as e:
        _wa_diagnostic("chat activate fail; checking actual foreground", e)
        if _wa_foreground_status(w)[0]:
            return True
        try:
            w.minimize()
            time.sleep(0.3)
            w.maximize()
        except Exception as fallback_error:
            _wa_diagnostic("chat activation fallback fail", fallback_error)
    return _wa_foreground_status(w)[0]


# ---- chat NAME verification (name path; message + call share it) ----
# Open: Ctrl+F -> select-all + Backspace -> search box UIA value must be EMPTY ->
# paste the name -> UIA value must equal the name -> Enter -> chat header must
# EXACTLY match the name (UIA header band, then OCR of the same band). Anything
# unverified returns WITHOUT Enter, typing or clicks. No Esc press here: the
# global Esc listeners (bolo.py / rt_speak.py) would stop Nova's own speech.

WA_CHAT_HEADER_UNVERIFIED = "header-unverified"     # header != target, or unreadable
WA_CHAT_AMBIGUOUS = "ambiguous-name"                # several chats show this exact name
_WA_NOTE_TYPED = "typed"                           # text in the box, Enter not pressed
_WA_NOTE_SEND_UNVERIFIED = "send verify nahi hua"  # Enter pressed, send not proven
# A cleared composer proves WhatsApp ACCEPTED the message (submitted), not that it
# was delivered: offline it waits in WhatsApp's queue (clock icon). Say exactly that.
_WA_SENT_SUFFIX = ("Send verify ho gaya: chat header match hua aur WhatsApp ne message le liya. "
                   "Delivery tick check nahi kiya - net off ho to WhatsApp me queue me ho sakta hai.")

_WA_HEADER_TOP_RATIO = 0.16     # header band = top 16% of the window
_WA_HEADER_LEFT_RATIO = 0.30    # chat pane starts after the chat list (~30% wide)
_WA_HEADER_RIGHT_RATIO = 0.80   # call / video / menu buttons sit in the right ~20%
_WA_SEARCH_TOP_RATIO = 0.25     # chat search box: top-left of the window
_WA_SEARCH_RIGHT_RATIO = 0.45
_WA_COMPOSER_TOP_RATIO = 0.75   # message composer: bottom quarter of the chat pane
_WA_OCR_MIN_SIDE = 100          # smallest usable OCR box side (px)
_WA_HEADER_TRIES = 4
_WA_INPUT_TYPES = ("edit", "document")
_WA_INVISIBLE = dict.fromkeys(map(ord, "\u200b\u200c\u200d\u200e\u200f"
                                       "\u202a\u202b\u202c\u202d\u202e"
                                       "\u2066\u2067\u2068\u2069\ufeff"), None)


def _wa_print(text):
    """print() for WhatsApp diagnostics: a cp1252 console/pipe must never crash on
    contact names, OCR text or emoji (the probe output used to crash there)."""
    try:
        print(text)
    except UnicodeEncodeError:
        enc = getattr(sys.stdout, "encoding", None) or "ascii"
        print(str(text).encode(enc, "backslashreplace").decode(enc, "replace"))


def _wa_norm(text):
    """Case, whitespace and invisible bidi marks (WhatsApp adds LRM/RLM) ignored."""
    return " ".join(str(text or "").translate(_WA_INVISIBLE).split()).casefold()


def _wa_digits(text):
    return "".join(ch for ch in str(text or "") if ch.isdigit())


def _wa_name_matches(target, shown):
    """EXACT chat-name match after normalising case/whitespace. Number-like targets
    compare the last 10 digits, so '+91 98765 43210' matches '9876543210'."""
    want, got = _wa_norm(target), _wa_norm(shown)
    if not want or not got:
        return False
    want_digits = _wa_digits(target)
    if len(want_digits) >= 10 and not any(ch.isalpha() for ch in str(target)):
        got_digits = _wa_digits(shown)
        if len(got_digits) > 10 and len(want_digits) > 10:
            # Both carry a country code: all digits must agree (+1 415... != +91 415...).
            return got_digits == want_digits
        return len(got_digits) >= 10 and got_digits[-10:] == want_digits[-10:]
    return want == got


def _wa_text_contains(haystack, needle):
    """The message really sits in the box: its first 40 normalised chars are there."""
    head = _wa_norm(needle)[:40]
    return bool(head) and head in _wa_norm(haystack)


def _wa_visible_rect(rect):
    """Clamp an off-screen / partly off-screen window to its visible origin (maximized
    Win10/11 windows report -8,-8). A fully minimized window (-32000) has no visible
    area and returns None."""
    if not rect:
        return None
    l, t, r, b = rect
    l, t = max(0, l), max(0, t)
    if r - l >= _WA_OCR_MIN_SIDE and b - t >= _WA_OCR_MIN_SIDE:
        return (l, t, r, b)
    return None


def _wa_header_band(rect):
    """Chat title strip: top of the window, right of the chat list, left of the call buttons."""
    l, t, r, b = rect
    w, h = r - l, b - t
    return (int(l + w * _WA_HEADER_LEFT_RATIO), int(t),
            int(l + w * _WA_HEADER_RIGHT_RATIO), int(t + h * _WA_HEADER_TOP_RATIO))


def _wa_center_in(rect, band):
    cx, cy = (rect[0] + rect[2]) // 2, (rect[1] + rect[3]) // 2
    return band[0] <= cx < band[2] and band[1] <= cy < band[3]


def _wa_in_search_band(win, rect):
    l, t, r, b = win
    w, h = r - l, b - t
    return (t <= rect[1] <= t + h * _WA_SEARCH_TOP_RATIO
            and l <= rect[0] <= l + w * _WA_SEARCH_RIGHT_RATIO)


def _wa_in_composer_band(win, rect):
    l, t, r, b = win
    w, h = r - l, b - t
    return (rect[1] >= t + h * _WA_COMPOSER_TOP_RATIO
            and l + w * _WA_HEADER_LEFT_RATIO <= rect[0] < r)


def _wa_has_keyboard_focus(el):
    try:
        fn = getattr(el, "has_keyboard_focus", None)
        return bool(fn()) if callable(fn) else False
    except Exception:
        return False


def _wa_el_value(el):
    """UIA Value pattern text. None = the control does not expose a readable value."""
    try:
        getter = getattr(el, "get_value", None)
        if callable(getter):
            value = getter()
            return "" if value is None else str(value)
        iface = getattr(el, "iface_value", None)
        if iface is not None:
            return str(iface.CurrentValue or "")
    except Exception as e:
        _wa_diagnostic("UIA value read fail", e)
    return None


def _wa_pick_input_value(els):
    """Focused input wins. No single candidate -> unknown (None), never a guess."""
    focused = [el for el in els if _wa_has_keyboard_focus(el)]
    pool = focused or els
    if len(pool) != 1:
        return None
    return _wa_el_value(pool[0])


def _wa_chat_layout(window):
    """ONE UIA descendants pass for the open chat: header names + search/composer inputs.

    Returns dict(rect, header, search, composer, error). search/composer are
    (candidate_count, value); value is None when missing, ambiguous or unreadable.
    """
    lay = {"rect": None, "header": [], "search": (0, None), "composer": (0, None), "error": None}
    if window is None:
        return lay
    try:
        lay["rect"] = _wa_el_rect(window)
        if lay["rect"] is None:
            return lay
        band = _wa_header_band(lay["rect"])
        descendants = list(window.descendants())
    except Exception as e:
        _wa_diagnostic("chat layout read fail", e)
        lay["error"] = str(e)[:120]
        return lay
    search_els, composer_els = [], []
    for el in descendants:
        try:
            name, ctype = _wa_el_name(el), _wa_el_type(el)
            if not name and ctype not in _WA_INPUT_TYPES:
                continue
            rect = _wa_el_rect(el)
            if rect is None:
                continue
            if (name and _wa_center_in(rect, band) and name not in lay["header"]
                    and len(lay["header"]) < 20):
                lay["header"].append(name)
            if ctype in _WA_INPUT_TYPES:
                if _wa_in_search_band(lay["rect"], rect):
                    search_els.append(el)
                elif _wa_in_composer_band(lay["rect"], rect):
                    composer_els.append(el)
        except Exception as e:
            _wa_diagnostic("chat layout item fail", e)
    lay["search"] = (len(search_els), _wa_pick_input_value(search_els))
    lay["composer"] = (len(composer_els), _wa_pick_input_value(composer_els))
    return lay


def _wa_search_box_value(window=None):
    """Chat search box UIA value (None = unknown). `window` binds it to one window."""
    return _wa_chat_layout(window if window is not None else _wa_uia_window())["search"][1]


def _wa_composer_text(window=None):
    """Message composer UIA text (None = unknown). `window` binds it to one window."""
    return _wa_chat_layout(window if window is not None else _wa_uia_window())["composer"][1]


def _wa_header_ocr_lines(rect):
    """OCR of the header band only. The caller holds the physical-pixel DPI scope."""
    visible = _wa_visible_rect(rect)
    if not visible:
        return None
    l, t, r, b = _wa_header_band(visible)
    if r - l < 50 or b - t < 20:
        return None
    try:
        import vision_control
        items = vision_control._ocr_screen(region_mode="custom", region=(l, t, r - l, b - t))
    except Exception as e:
        _wa_diagnostic("chat header OCR fail", e)
        return None
    return [str(item[0]).strip() for item in (items or []) if item and str(item[0]).strip()]


def _wa_chat_header_check(target, window=None, gw_window=None):
    """Is the OPEN chat's header EXACTLY the target? Returns (ok, detail).

    UIA names in the header band first, then OCR of the same band. Unknown (no UIA
    window, no OCR, DPI setup failed) is NOT a match. `gw_window` binds the OCR
    rectangle to one specific window (phone path) instead of the best-scored one.
    """
    with _wa_physical_pixels("chat header check") as ready:
        if not ready:
            return False, "DPI context unavailable"
        win = window if window is not None else _wa_uia_window()
        lay = _wa_chat_layout(win)
        for name in lay["header"]:
            if _wa_name_matches(target, name):
                return True, "UIA header"
        rect = _wa_gw_rect(gw_window if gw_window is not None else _wa_gw_window()) or lay["rect"]
        lines = _wa_header_ocr_lines(rect) if rect else None
        for line in lines or []:
            if _wa_name_matches(target, line):
                return True, "OCR header"
        seen = ", ".join(repr(n[:40]) for n in lay["header"][:3]) or "none"
        return False, "header match nahi (UIA: %s; OCR lines: %s)" % (
            seen, "unreadable" if lines is None else len(lines))


def _wa_wait_chat_header(target, window=None, gw_window=None):
    """Chat load hone tak bounded retries, phir header check (optionally window-bound)."""
    detail = ""
    for attempt in range(_WA_HEADER_TRIES):
        if attempt:
            time.sleep(0.8)
        ok, detail = _wa_chat_header_check(target, window=window, gw_window=gw_window)
        if ok:
            return True, detail
    return False, detail


def _wa_read(reader, window):
    """Call a UIA reader, bound to `window` when one is given."""
    return reader() if window is None else reader(window=window)


def _wa_wait_search_box(predicate, tries=3, window=None):
    value = None
    for attempt in range(tries):
        if attempt:
            time.sleep(0.4)
        value = _wa_read(_wa_search_box_value, window)
        if value is not None and predicate(value):
            return True
    _wa_print("[whatsapp] search box verify fail: %s" % (
        "UIA value unreadable/ambiguous" if value is None else "value not as expected"))
    return False


def _wa_wait_composer_text(predicate, tries=3, window=None):
    """Composer UIA text, polled while the paste/send settles. None = unreadable."""
    value = None
    for attempt in range(tries):
        if attempt:
            time.sleep(0.4)
        value = _wa_read(_wa_composer_text, window)
        if value is None or predicate(value):
            return value
    return value


def _wa_wait_composer_empty(tries=3, window=None):
    for attempt in range(tries):
        if attempt:
            time.sleep(0.5)
        value = _wa_read(_wa_composer_text, window)
        if value is None:
            return False
        if not _wa_norm(value):
            return True
    return False


_WA_ROW_OVERLAP_PX = 2   # wrappers of ONE result row overlap vertically; rows don't
_WA_BIND = threading.local()


def _wa_current_binding():
    """Window binding of the chat opened by _wa_open_chat_and_run (inside after_open)."""
    return getattr(_WA_BIND, "value", None)


def _wa_search_result_count(name, window):
    """How many search-result ROWS show EXACTLY this name (UIA)? None = unknown.

    Rows are the left chat-list pane below the search input of the given window;
    wrappers of one row (ListItem containing its Text) overlap vertically and count
    once; different rows do not overlap. 0 = none seen. Unknown when the
    window, its rectangle or the search input cannot be read.
    """
    if window is None:
        return None
    try:
        rect = _wa_el_rect(window)
        if rect is None:
            return None
        l, t, r, b = rect
        descendants = list(window.descendants())
    except Exception as e:
        _wa_diagnostic("search result count read fail", e)
        return None
    search_bottom = None
    for el in descendants:
        try:
            er = _wa_el_rect(el)
            if (er is not None and _wa_el_type(el) in _WA_INPUT_TYPES
                    and _wa_in_search_band(rect, er)):
                search_bottom = er[3] if search_bottom is None else max(search_bottom, er[3])
        except Exception as e:
            _wa_diagnostic("search input rect fail", e)
    if search_bottom is None:
        return None
    list_band = (l, search_bottom, int(l + (r - l) * _WA_HEADER_LEFT_RATIO), b)
    spans = []
    for el in descendants:
        try:
            if _wa_el_type(el) in _WA_INPUT_TYPES:
                continue
            nm = _wa_el_name(el)
            if not nm or not _wa_name_matches(name, nm):
                continue
            er = _wa_el_rect(el)
            if er is not None and _wa_center_in(er, list_band):
                spans.append((er[1], er[3]))
        except Exception as e:
            _wa_diagnostic("search result item fail", e)
    rows, row_bottom = 0, None
    for top, bottom in sorted(spans):
        if row_bottom is None or top > row_bottom - _WA_ROW_OVERLAP_PX:
            rows += 1
            row_bottom = bottom
        else:
            row_bottom = max(row_bottom, bottom)
    return rows


_WA_RESULT_READS = 3   # results can still be loading: read a few times, keep the max


def _wa_stable_result_count(name, window, reads=_WA_RESULT_READS):
    """Max exact-name row count over a few reads; None when no read succeeded."""
    best = None
    for attempt in range(reads):
        if attempt:
            time.sleep(0.4)
        n = _wa_search_result_count(name, window)
        if n is not None:
            best = n if best is None else max(best, n)
    return best


def _wa_open_chat_and_run(name, after_open=None, wait_load=12):
    """WhatsApp kholo + NAAM se chat search karke kholo, phir optional after_open.

    Verified open: Ctrl+F -> select-all + Backspace -> search box UIA value must be
    EMPTY -> paste name -> UIA value must equal the name -> Enter -> chat header must
    EXACTLY match the name. A miss returns WITHOUT Enter, typing or clicks.
    Returns (ok, note), or (ok, note, state) when after_open answers.
    """
    try:
        import pyautogui
        import pygetwindow as gw
        import pyperclip
    except Exception as e:
        return False, f"automation lib missing: {e}"
    desktop = _wa_desktop_installed()
    mode = "desktop" if desktop else "web"
    try:
        if desktop:
            os.system("start whatsapp://")
        else:
            webbrowser.open("https://web.whatsapp.com/")
    except Exception as e:
        _wa_diagnostic("WhatsApp launch fail; checking existing window", e)
    # Window ka wait karo
    wins = []
    deadline = time.time() + wait_load
    while time.time() < deadline:
        time.sleep(1)
        try:
            wins = [w for w in gw.getWindowsWithTitle("WhatsApp") if w.visible]
        except Exception as e:
            _wa_diagnostic("chat GW enumeration fail", e)
            wins = []
        if wins:
            break
    if not wins:
        return False, "WhatsApp window khula nahi (app install / QR login check karo)"
    # Desktop app ko prefer karo exact title se
    exact = [w for w in wins if (w.title or "").strip() == "WhatsApp"]
    w = exact[0] if exact else wins[0]
    if not _wa_activate(w):
        return False, "WhatsApp foreground unverified; chat input blocked"
    # Every read below (search box, results, header, composer) uses THIS window
    # (same HWND as the one that gets the keystrokes), never a global pick.
    uia_win = _wa_uia_window_for(w)
    if uia_win is None:
        return False, "WhatsApp window bind (UIA) nahi hua; chat input blocked (Enter nahi dabaya)"
    time.sleep(1.2)
    old_pause, old_failsafe = pyautogui.PAUSE, pyautogui.FAILSAFE
    pyautogui.PAUSE = 0.05
    pyautogui.FAILSAFE = False
    try:
        if not _wa_screen_click_allowed("chat search input", w):
            return False, "WhatsApp foreground unverified; chat input blocked"
        # Esc press NAHI (global Esc listener Nova ki awaaz band karta hai).
        if mode == "desktop":
            pyautogui.hotkey("ctrl", "f")   # Desktop: search chats
        else:
            # Web: search box click (configurable coords) fallback keyboard combo
            cfg = _load_json(CONFIG_PATH)
            xy = cfg.get("wa_web_search_xy")
            if not _wa_web_search_click(w, xy, pyautogui):
                if not _wa_screen_click_allowed("web keyboard search", w):
                    return False, "WhatsApp foreground unverified; chat input blocked"
                pyautogui.hotkey("ctrl", "alt", "/")
        time.sleep(0.8)
        # Purana search text hatao, phir UIA se verify: search box khali hai?
        pyautogui.hotkey("ctrl", "a")
        time.sleep(0.1)
        pyautogui.press("backspace")
        time.sleep(0.3)
        if not _wa_wait_search_box(lambda v: not _wa_norm(v), window=uia_win):
            return False, "search box khali verify nahi hua, chat nahi khuli (Enter nahi dabaya)"
        # Naam paste (unicode safe), phir UIA se verify: search box me naam hai?
        pyperclip.copy(str(name))
        pyautogui.hotkey("ctrl", "v")
        time.sleep(1.5)
        if not _wa_wait_search_box(lambda v: _wa_norm(v) == _wa_norm(name), window=uia_win):
            return False, "search box me naam verify nahi hua, chat nahi khuli (Enter nahi dabaya)"
        # Same display name on several chats/groups: the header check cannot tell
        # them apart, so never open one of them blindly.
        results = _wa_stable_result_count(name, uia_win)
        if results is not None and results >= 2:
            _wa_print("[whatsapp] search: %d exact '%s' results" % (results, name))
            return (False, "'%s' naam ke %d chats mile, galat chat ka risk - chat nahi kholi "
                    "(Enter nahi dabaya)" % (name, results), WA_CHAT_AMBIGUOUS)
        pyautogui.press("enter")
        time.sleep(1.2)
        # Chat header EXACT target hai? (search me ek se zyada result ho sakte hain)
        header_ok, header_detail = _wa_wait_chat_header(name, window=uia_win, gw_window=w)
        if not header_ok:
            _wa_print("[whatsapp] chat header verify FAIL: " + header_detail)
            return (False, "chat header me '%s' verify nahi hua, isliye chat block ki" % name,
                    WA_CHAT_HEADER_UNVERIFIED)
        _wa_print("[whatsapp] chat header verified: " + header_detail)
        if callable(after_open):
            _WA_BIND.value = {"uia": uia_win, "gw": w, "unique": results == 1}
            try:
                r = after_open(pyautogui, pyperclip, mode)
            finally:
                _WA_BIND.value = None
            # after_open 2-tuple (ok, note) ya 3-tuple (ok, note, state) dono
            # de sakta hai - dono pass-through, warna coerce karo.
            if isinstance(r, tuple) and len(r) in (2, 3):
                return r
            return True, str(r), "unknown"
        return True, mode
    except Exception as e:
        return False, f"automation fail: {str(e)[:80]}"
    finally:
        pyautogui.PAUSE, pyautogui.FAILSAFE = old_pause, old_failsafe


def _wa_send_auto_name(args):
    """Default auto-send (naam aur phone dono path, header verify ke baad).
    Explicit auto_send=false -> sirf draft/type, Enter nahi."""
    v = (args or {}).get("auto_send", None)
    if isinstance(v, bool):
        return v
    if v is not None and str(v).strip().lower() in ("0", "false", "no", "n", "nahi", "off"):
        return False
    return True


def _wa_send_by_name(name, message, wait_load=12, auto=True):
    """WhatsApp me NAAM se chat khol ke message bhejo (number save ki zaroorat nahi).

    Direct send (auto=True) presses Enter only when ALL of these hold, every read
    bound to the SAME window (HWND) that receives the keys:
      - the search showed exactly ONE chat with this exact name (UIA count);
        several same-name chats/groups, or an unknown count -> fail closed;
      - the composer was readable and EMPTY before the paste (an old unsent draft
        is never cleared and never sent along -> fail closed);
      - after the paste the composer holds EXACTLY the message (normalised);
      - the header still shows the name and the window is still foreground.
    'sent' only when the composer empties after Enter.
    Returns (ok, note):
      ok=True,  note=mode               verified send
      ok=True,  note=_WA_NOTE_TYPED     auto=False: type kiya, Enter nahi dabaya
      ok=False, note=reason             kuch verify nahi hua
    """
    def _type_and_send(pg, clipboard, mode):
        bind = _wa_current_binding() or {}
        uia_win, gw_win = bind.get("uia"), bind.get("gw")
        if uia_win is None or gw_win is None:
            return False, "WhatsApp window bind nahi mila, Enter nahi dabaya", "unbound"
        if auto and bind.get("unique") is not True:
            return (False, "search me '%s' ka ek hi (unique) chat verify nahi hua, "
                    "Enter nahi dabaya" % name, WA_CHAT_AMBIGUOUS)
        before = _wa_wait_composer_text(lambda v: not _wa_norm(v), window=uia_win)
        if auto and before is None:
            return False, "chat box padha nahi ja saka, Enter nahi dabaya", "not-typed"
        if before is not None and _wa_norm(before):
            return (False, "chat box me pehle se purana draft pada hai (use mita ke dobara bolo), "
                    "Enter nahi dabaya", "stale-draft")
        clipboard.copy(str(message))
        pg.hotkey("ctrl", "v")
        time.sleep(0.5)
        want = _wa_norm(message)
        composer = _wa_wait_composer_text(lambda v: _wa_norm(v) == want, window=uia_win)
        if composer is not None and _wa_norm(composer) != want:
            return False, "message chat box me paste verify nahi hua, Enter nahi dabaya", "not-typed"
        if not auto:
            return True, _WA_NOTE_TYPED, "typed"
        if composer is None:
            return False, "message chat box me paste verify nahi hua, Enter nahi dabaya", "not-typed"
        # Enter se pehle aakhri check: chat abhi bhi target ki hai, usi window me?
        still_ok, still_detail = _wa_chat_header_check(name, window=uia_win, gw_window=gw_win)
        if not still_ok:
            _wa_print("[whatsapp] pre-send header check FAIL: " + still_detail)
            return False, "chat header pre-send check fail, Enter nahi dabaya", "header-blocked"
        if not _wa_screen_click_allowed("name send enter", gw_win):
            return False, "WhatsApp foreground pre-send check fail, Enter nahi dabaya", "focus-blocked"
        pg.press("enter")
        if not _wa_wait_composer_empty(window=uia_win):
            return False, _WA_NOTE_SEND_UNVERIFIED, "send-unverified"
        return True, mode, "sent"

    res = _wa_open_chat_and_run(name, after_open=_type_and_send, wait_load=wait_load)
    ok, note, _state = _wa_unpack_result(res)
    return ok, note


def _wa_send_fail_reply(target, note):
    """Honest failure reply. Fail wording on purpose: the verifier must not call it success."""
    if _WA_NOTE_SEND_UNVERIFIED in str(note):
        return (f"'{target}' ke liye message Enter daba diya, par send verify nahi hua, fail. "
                f"WhatsApp me check kar lo, bheja gaya ho sakta hai.")
    if "verify nahi hua" in str(note) or "Enter nahi dabaya" in str(note):
        return (f"Naam se bhej nahi paya, fail: {note}. Message nahi bheja. "
                f"Chat khol ke check karo, ya number save karo: save contact {target} number 10 digit.")
    return (f"Naam se bhej nahi paya, fail ({note}). "
            f"Ya toh WhatsApp login/app check karo, ya number save karo: "
            f"save contact {target} number <10 digit>")


_WA_PHONE_LIKE = re.compile(r"\+?[\d\s().-]{8,24}")

# _wa_resolve_phone_exact() status values
WA_PHONE_NONE = "none"            # no number for this name -> verified name path
WA_PHONE_OK = "ok"                # unambiguous full international number
WA_PHONE_AMBIGUOUS = "ambiguous"  # several different numbers -> fail closed
WA_PHONE_INVALID = "invalid"      # unsafe/unsupported number format -> fail closed
WA_PHONE_LEGACY = "legacy"        # only an old bare 10-digit entry (country code may be
                                  # lost) -> number NOT used; verified name path instead


def _wa_international_digits(text):
    """Number text -> full international digits without '+', or "" when unsafe.

    '+CC...' / '00CC...' / spoken 'plus ...': kept exactly (8-15 digits, E.164).
    10 digits -> Indian mobile, '91' prefixed. '0' + 10 digits -> trunk prefix,
    '91' + 10. '91' + 10 digits -> kept. Anything else is rejected: a foreign
    number is NEVER truncated into a (different) Indian number.
    """
    raw = str(text or "").strip()
    digits = _wa_digits(raw)
    if len(digits) < 8:
        spoken = _to_digits(raw)
        if len(spoken) > len(digits):
            digits = spoken
    plus = raw.startswith("+") or bool(re.search(r"\bplus\b", raw.lower()))
    if digits.startswith("00"):
        plus, digits = True, digits[2:]
    if plus:
        return digits if 8 <= len(digits) <= 15 and not digits.startswith("0") else ""
    if len(digits) == 10:
        return "91" + digits
    if len(digits) == 11 and digits.startswith("0"):
        return "91" + digits[1:]
    if len(digits) == 12 and digits.startswith("91"):
        return digits
    return ""


def _wa_target_is_number(raw):
    """Phone-looking text ('+1 415', '98765-43210') or 10+ typed/spoken digits."""
    if re.fullmatch(r"\+?[\d\s().-]+", raw) and _wa_digits(raw):
        return True
    if len(_wa_digits(raw)) >= 10:
        return True
    return len(_to_digits(raw)) >= 10


def _wa_resolve_phone_exact(target):
    """(status, digits) for a DIRECT send; digits = full international number.

    - target itself is a number (typed or spoken)          -> OK / INVALID
    - contacts.json entries whose name EXACTLY equals target
      (case/space-insensitive): one number -> OK; several
      different numbers -> AMBIGUOUS; unusable number -> INVALID;
      only an old bare 10-digit entry (saved before country codes were
      kept) -> LEGACY: the number is not used
    - memory fact stored under exactly this name, phone-like -> OK / INVALID
    - otherwise NONE (caller uses the name path, exact header check).
    Substring matches ('Sam' vs 'Samir') never supply a number.
    """
    raw = str(target or "").strip()
    if not raw:
        return WA_PHONE_NONE, ""
    if _wa_target_is_number(raw):
        full = _wa_international_digits(raw)
        return (WA_PHONE_OK, full) if full else (WA_PHONE_INVALID, "")
    want = _wa_norm(raw)
    phones, invalid, legacy = set(), False, set()
    try:
        contacts = _load_json(CONTACTS_PATH)
    except Exception as e:
        _wa_diagnostic("contacts read fail", e)
        contacts = {}
    for name, info in (contacts or {}).items():
        if _wa_norm(name) != want or not isinstance(info, dict):
            continue
        stored = str(info.get("phone", "") or "").strip()
        if not stored:
            continue
        if not stored.startswith("+") and len(_wa_digits(stored)) == 10:
            # Old save_contact kept only the LAST 10 digits: a foreign number may
            # have lost its country code, so this is never trusted as Indian.
            legacy.add(_wa_digits(stored))
            continue
        full = _wa_international_digits(stored)
        if full:
            phones.add(full)
        else:
            invalid = True
    stray_legacy = {d for d in legacy if all(p[-10:] != d for p in phones)}
    if len(phones) > 1 or (phones and invalid) or (phones and stray_legacy):
        _wa_print("[whatsapp] contact %r ambiguous (%d numbers)"
                  % (raw, len(phones) + invalid + len(stray_legacy)))
        return WA_PHONE_AMBIGUOUS, ""
    if phones:
        return WA_PHONE_OK, phones.pop()
    if invalid:
        return WA_PHONE_INVALID, ""
    if legacy:
        _wa_print("[whatsapp] contact %r: old 10-digit entry, number not trusted" % raw)
        return WA_PHONE_LEGACY, ""
    try:
        import memory
        val = memory.get_fact(raw.lower().replace(" ", "_"))
        if isinstance(val, str) and _WA_PHONE_LIKE.fullmatch(val.strip()):
            full = _wa_international_digits(val)
            return (WA_PHONE_OK, full) if full else (WA_PHONE_INVALID, "")
    except Exception:
        pass
    return WA_PHONE_NONE, ""


def _wa_phone_header_targets(target, phone):
    """Chat header may show the saved name OR the number; both are exact checks."""
    targets = []
    if any(ch.isalpha() for ch in str(target)):
        targets.append(str(target).strip())
    targets.append("+" + phone)
    return targets


def _wa_uia_window_for(gw_window):
    """The UIA/win32 wrapper of EXACTLY this top-level window (same HWND), else None."""
    hwnd = _wa_window_handle(gw_window)
    if not hwnd:
        return None
    for backend in ("uia", "win32"):
        with _wa_physical_pixels(backend + " window bind") as ready:
            candidates = _wa_uia_window_candidates(backend=backend) if ready else []
        for _score, _title, _rect, win in candidates:
            if _wa_window_handle(win) == hwnd:
                return win
    return None


def _wa_composer_text_in(window):
    """Composer UIA text of ONE specific window (None = unknown)."""
    return _wa_chat_layout(window)["composer"][1]


_WA_PHONE_OPEN_HEADER_TRIES = 8   # URL se chat switch hone me desktop app ko waqt lagta hai


def _wa_phone_header_ok(targets, uia_win, gw_win, tries=_WA_HEADER_TRIES):
    detail = ""
    for attempt in range(tries):
        if attempt:
            time.sleep(0.8)
        for want in targets:
            ok, detail = _wa_chat_header_check(want, window=uia_win, gw_window=gw_win)
            if ok:
                return True, detail
    return False, detail


def _wa_bound_composer(uia_win, predicate, tries, delay):
    value = None
    for attempt in range(tries):
        if attempt:
            time.sleep(delay)
        value = _wa_composer_text_in(uia_win)
        if value is None or predicate(value):
            return value
    return value


def _wa_send_by_phone_verified(target, phone, message, wait_load=12):
    """Phone-URL chat already requested: verify, then press Enter exactly once.

    Every check is bound to ONE window: the WhatsApp window that is activated and
    foreground-checked is also the one whose header and composer are read (same
    HWND), and it is foreground-checked again right before Enter. Enter is pressed
    only when the header matches the target name or number and the composer holds
    EXACTLY the message (no old draft around it); 'sent' only when that composer
    empties afterwards. (ok, note).
    """
    try:
        import pyautogui
        import pygetwindow as gw
    except Exception as e:
        return False, f"automation lib missing ({e}); Enter nahi dabaya"
    wins = []
    deadline = time.time() + wait_load
    while time.time() < deadline:
        time.sleep(1)
        try:
            wins = [w for w in gw.getWindowsWithTitle("WhatsApp") if w.visible]
        except Exception as e:
            _wa_diagnostic("phone send GW enumeration fail", e)
            wins = []
        if wins:
            break
    if not wins:
        return False, "WhatsApp window nahi mila; Enter nahi dabaya"
    exact = [w for w in wins if (w.title or "").strip() == "WhatsApp"]
    w = exact[0] if exact else wins[0]
    if not _wa_activate(w) or not _wa_screen_click_allowed("phone send", w):
        return False, "WhatsApp foreground verify nahi hua; Enter nahi dabaya"
    uia_win = _wa_uia_window_for(w)
    if uia_win is None:
        return False, "WhatsApp window bind (UIA) nahi hua; Enter nahi dabaya"
    targets = _wa_phone_header_targets(target, phone)
    header_ok, header_detail = _wa_phone_header_ok(
        targets, uia_win, w, tries=_WA_PHONE_OPEN_HEADER_TRIES)
    if not header_ok:
        _wa_print("[whatsapp] phone chat header verify FAIL: " + header_detail)
        return False, "chat header me recipient verify nahi hua; Enter nahi dabaya"
    # EXACT (normalised) match: an old unsent draft kept next to the pre-filled
    # text must never be sent along with it.
    want = _wa_norm(message)
    composer = _wa_bound_composer(uia_win, lambda v: _wa_norm(v) == want, 5, 0.4)
    if composer is None or _wa_norm(composer) != want:
        return False, "message chat box me exact verify nahi hua; Enter nahi dabaya"
    still_ok, still_detail = _wa_phone_header_ok(targets, uia_win, w)
    if not still_ok:
        _wa_print("[whatsapp] phone pre-send header check FAIL: " + still_detail)
        return False, "chat header pre-send check fail; Enter nahi dabaya"
    # Focus header check ke baad bhi badal sakta hai: Enter se theek pehle dobara.
    if not _wa_screen_click_allowed("phone send enter", w):
        return False, "WhatsApp foreground pre-send check fail; Enter nahi dabaya"
    old_pause, old_failsafe = pyautogui.PAUSE, pyautogui.FAILSAFE
    pyautogui.PAUSE = 0.05
    pyautogui.FAILSAFE = False
    try:
        pyautogui.press("enter")
    except Exception as e:
        return False, f"Enter press fail ({str(e)[:60]})"
    finally:
        pyautogui.PAUSE, pyautogui.FAILSAFE = old_pause, old_failsafe
    emptied = _wa_bound_composer(uia_win, lambda v: not _wa_norm(v), 3, 0.5)
    if emptied is None or _wa_norm(emptied):
        return False, _WA_NOTE_SEND_UNVERIFIED
    return True, "sent"


def whatsapp_send(args):
    """WhatsApp message DIRECT bhejo - ek hi command pe, koi confirmation nahi.

    Args: {contact|phone|to, message, auto_send}. auto_send default ON; sirf
    explicit auto_send=false par draft banta hai (Enter nahi).
    Safeguards: Enter sirf tab jab chat header recipient se EXACT match kare, aur
    "bhej diya" sirf tab jab send verify ho (composer khali hua).
    """
    if not isinstance(args, dict):
        return "Kisko bhejna hai? Contact naam ya number aur message bolo. Kuch nahi bheja."
    target = str(args.get("contact") or args.get("phone") or args.get("to") or "").strip()
    message = str(args.get("message") or args.get("text") or args.get("msg") or "").strip()
    auto = _wa_send_auto_name(args)
    if not target:
        return "Kisko bhejna hai? Contact naam ya number bolo."
    if not message:
        return "Message kya bhejna hai?"
    # Sirf EXACT/unambiguous number direct-send ke liye (Sam != Samir); warna naam path.
    status, phone = _wa_resolve_phone_exact(target)
    if status == WA_PHONE_AMBIGUOUS:
        return (f"'{target}' naam se alag-alag numbers saved hain, isliye kisi ko nahi bheja - fail. "
                f"Number bolo (country code ke saath), ya contact ka naam unique karo.")
    if status == WA_PHONE_INVALID:
        return (f"'{target}' ka number format safe nahi laga, message nahi bheja - fail. "
                f"Videsh ka number + country code ke saath bolo (jaise +1 415 555 2671).")
    if status != WA_PHONE_OK:
        # Number ki zaroorat nahi - WhatsApp me naam se chat khol ke (header verify) bhejo
        ok, note = _wa_send_by_name(target, message, auto=auto)
        if not ok and status == WA_PHONE_LEGACY:
            return (_wa_send_fail_reply(target, note)
                    + f" Note: '{target}' ka saved number purane format (bina country code) me hai, "
                      f"isliye us number pe nahi bheja. Ek baar dobara save karo: "
                      f"save contact {target} number +91 98765 43210 (apna asli number).")
        if ok and note == _WA_NOTE_TYPED:
            return (f"WhatsApp me '{target}' ki chat khuli, header verify hua, aur message type kar diya. "
                    f"Enter tum daba do, main nahi bheja.")
        if ok:
            return (f"WhatsApp me '{target}' ko message bhej diya. "
                    f"{_WA_SENT_SUFFIX}")
        return _wa_send_fail_reply(target, note)
    # phone = full international digits (country code included, never re-prefixed).
    text = urllib.parse.quote(message)
    app_url = f"whatsapp://send?phone={phone}&text={text}"
    web_url = f"https://web.whatsapp.com/send?phone={phone}&text={text}"
    opened = False
    try:
        opened = webbrowser.open(app_url)
    except Exception:
        opened = False
    if not opened:
        try:
            opened = webbrowser.open(web_url)
        except Exception:
            opened = False
    if not opened:
        return "WhatsApp khul hi nahi paaya - WhatsApp installed hai check karo. Message nahi bheja."
    if not auto:
        return (f"WhatsApp me {target} (+{phone}) ki chat draft ke saath kholi. "
                f"Enter tum daba do, main nahi bheja.")
    ok, note = _wa_send_by_phone_verified(target, phone, message)
    if ok:
        return (f"WhatsApp me '{target}' (+{phone}) ko message bhej diya. "
                f"{_WA_SENT_SUFFIX}")
    if _WA_NOTE_SEND_UNVERIFIED in str(note):
        return (f"'{target}' (+{phone}) ke liye Enter daba diya, par send verify nahi hua, fail. "
                f"WhatsApp me check kar lo, bheja gaya ho sakta hai.")
    return (f"'{target}' (+{phone}) ko message nahi bheja, fail: {note}. "
            f"Draft WhatsApp me khula ho sakta hai - recipient check karke khud bhejo.")


# ================= WHATSAPP CALL (voice / video) =================
# CALL FIX (NOVA): purana flow ui_agent.click_element ka FUZZY match use karta
# tha ("Clicked fuzzy: Voice call"). Wo chat list ke call-log message
# ("Voice call" / "Missed voice call") pe click kar deta tha, asli header
# button pe nahi - aur bina verify kiye success bol deta tha.
#
# Ab 3 cheezein badli hain:
#   1) STRICT UIA name match (exact naam + weight/header/button scoring,
#      fuzzy match HATA diya, call-log words block)
#   2) har click ke BAAD call screen VERIFY (OCR) - verify na ho to HONEST fail
#   3) fallback chain: UIA -> vision_click -> configured coords (default off)
# Video call ke liye args me video=true.

WA_CALL_STATE_WAIT_SEC = 2.5   # call screen check se pehle thoda wait

# STRICT name weights - key EXACT lowercase element name hai, fuzzy nahi.
# Weight 3 = pakka call button, 1 = generic "Call" (kabhi-kabhi list me bhi).
_WA_CALL_UI_NAME_WEIGHTS = {
    False: {"voice call": 3, "voice call button": 3, "audio call": 3,
            "audio call button": 3, "start voice call": 3, "call": 1},
    True:  {"video call": 3, "video call button": 3, "start video call": 3},
}

# Chat ke call-log message inhi words se bante hain ("Missed voice call",
# "Declined call", "No answer") - inhe kabhi click NAHI karna.
_WA_CALL_BAD_NAME_WORDS = ("missed", "declined", "ended", "incoming", "outgoing",
                           "no answer", "callback", "call back")

# Header region scoring: chat window ke top 22% height me aur left >= 25% width
# (yaani header ka right side) - asli call button wahin hota hai.
_WA_CALL_HEADER_TOP_RATIO = 0.22
_WA_CALL_HEADER_LEFT_RATIO = 0.25
_WA_CALL_HEADER_BONUS = 5
_WA_CALL_BUTTON_BONUS = 3
_WA_CALL_MAX_CLICK_TRIES = 3

# VLM (vision_click) ke liye English visual description - header ka right side.
# "it is NOT text inside chat messages" isliye: VLM chat ke 'Voice call'
# message pe click kar deta tha.
_WA_CALL_VISION_TARGETS = {
    False: ("phone handset icon button in the top header bar right side of the "
            "open WhatsApp chat window, next to the video camera and menu "
            "buttons. it is NOT text inside chat messages"),
    True:  ("video camera icon button in the top header bar right side of the "
            "open WhatsApp chat window, next to the phone handset and menu "
            "buttons. it is NOT text inside chat messages"),
}

# VERIFY: call screen pe ye text dikhta hai -> call really lag gayi.
# "call ended" / "no answer" JAAN-BOOJH ke hint NAHI hain - chat ke call-log
# message me bhi wahi text hota hai, isliye wo false positive dega.
_WA_CALL_SCREEN_HINTS = ("end call", "end video call", "calling", "ringing",
                         "reconnecting", "call connecting")

# vision_control.read_screen ka empty sentinel (OCR chala, text nahi mila).
_WA_OCR_EMPTY_MARK = "kuch text nahi mila"

# Call state values
WA_CALL_DETECTED = "detected"
WA_CALL_ABSENT = "absent"
WA_CALL_UNKNOWN = "unknown"
WA_CALL_NOCLICK = "noclick"


def _wa_call_wants_video(args):
    """args se video flag nikalo (bool / 'true' / 'haan' / 'video' sab chalega)."""
    v = (args or {}).get("video", (args or {}).get("video_call", False))
    if isinstance(v, bool):
        return v
    return str(v).strip().lower() in (
        "1", "true", "yes", "y", "haan", "ha", "video", "video call", "video_call")


def _wa_call_target(args):
    """Call ke liye contact/naam nikalo."""
    a = args or {}
    return (a.get("contact") or a.get("name") or a.get("to")
            or a.get("phone") or a.get("number") or "").strip()


def _wa_call_wants_probe(args):
    """probe=true -> sirf debug dump, koi click nahi."""
    p = (args or {}).get("probe", False)
    if isinstance(p, bool):
        return p
    return str(p).strip().lower() in ("1", "true", "yes", "y", "haan", "ha")


def _wa_call_name_weights(video=False):
    """Exact-name -> weight map. comms_config.json ka 'wa_call_names' (list ya
    str) extra naam weight 3 ke saath jodta hai - Windows pe tuning ke liye."""
    w = dict(_WA_CALL_UI_NAME_WEIGHTS[bool(video)])
    try:
        cfg = _load_json(CONFIG_PATH) or {}
        extra = cfg.get("wa_call_names") or []
        if isinstance(extra, str):
            extra = [extra]
        for n in extra:
            n = str(n or "").strip().lower()
            if n:
                w[n] = max(w.get(n, 0), 3)
    except Exception as e:
        _wa_print("[whatsapp_call] wa_call_names config skip: " + str(e)[:50])
    return w


_WA_OFFSCREEN_LIMIT = -20000
_WA_MIN_WINDOW_SIZE = 120
_WA_OCR_SELF_MARKERS = ("whatsapp_ca", "contact resolved", "esc] stop",
                        "arena.ai", "git pull", "origin/main", "mingw64",
                        "python comms_agent", "verify miss", "verify ok")


def _wa_win_score(title, rect):
    score = 100 if str(title).strip().lower() == "whatsapp" else 0
    if rect:
        l, t, r, b = rect
        w, h = max(0, r - l), max(0, b - t)
        if l > _WA_OFFSCREEN_LIMIT and t > _WA_OFFSCREEN_LIMIT:
            score += 60
        if w >= _WA_MIN_WINDOW_SIZE and h >= _WA_MIN_WINDOW_SIZE:
            score += 30
        score += min(20, w * h // 150000)
    return score


def _wa_diagnostic(operation, error):
    _wa_print("[whatsapp_call] %s: %s: %s" % (
        operation, type(error).__name__, str(error).replace("\n", " ")[:180]))


def _wa_on_windows():
    return sys.platform == "win32"


def _wa_dpi_api():
    # DPI_AWARENESS_CONTEXT is pointer-sized, including the negative pseudo
    # handles. ctypes' default c_int return would truncate a previous context
    # on 64-bit Windows and make restoration unreliable.
    import ctypes
    setter = ctypes.WinDLL("user32", use_last_error=True).SetThreadDpiAwarenessContext
    setter.argtypes = [ctypes.c_void_p]
    setter.restype = ctypes.c_void_p
    return setter


@contextmanager
def _wa_physical_pixels(operation):
    """Physical pixels for THIS thread only; nested scopes restore in finally.

    Do not set process-wide DPI awareness or preload pywinauto as a DPI fix.
    The thread override keeps GW rectangles and screenshot/click consumers in
    the same coordinate space regardless of a library's process DPI default.
    Non-Windows has no Windows DPI virtualization. On Windows, unsupported or
    failed setup is fail-closed (no legacy/global DPI fallback).
    """
    if not _wa_on_windows():
        yield True
        return
    setter, previous, ready = None, None, False
    try:
        setter = _wa_dpi_api()
        previous = setter(-4)  # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2
        if not previous:
            import ctypes
            raise OSError("SetThreadDpiAwarenessContext failed (winerror=%s)" %
                          getattr(ctypes, "get_last_error", lambda: 0)())
        ready = True
    except Exception as e:
        _wa_diagnostic(operation + " DPI setup fail; unsafe screen operation skipped", e)
    try:
        yield ready
    finally:
        if previous:
            try:
                if not setter(previous):
                    raise OSError("previous thread DPI context restore returned NULL")
            except Exception as e:
                _wa_diagnostic(operation + " DPI restore fail", e)


def _wa_uia_window_candidates(dump=False, backend="uia"):
    out = []
    try:
        import ui_agent
        if not ui_agent.IS_WIN:
            return out
        if ui_agent._Desktop is None:
            ui_agent._get_pwa()
        if ui_agent._Desktop is None:
            raise RuntimeError("pywinauto Desktop unavailable")
        for w in ui_agent._Desktop(backend=backend).windows(visible_only=False):
            try:
                title = w.window_text()
                if "whatsapp" not in title.lower():
                    continue
                rect = _wa_el_rect(w, diagnostic=backend + " window rectangle fail")
                out.append((_wa_win_score(title, rect), title, rect, w))
            except Exception as e:
                _wa_diagnostic(backend + " window enumeration item fail", e)
    except Exception as e:
        _wa_diagnostic(backend + " window enumeration fail", e)
    out.sort(key=lambda c: -c[0])
    if dump:
        for score, title, rect, _ in out[:10]:
            _wa_print("window score=%d title=%r rect=%s" % (score, title, rect))
    return out


def _wa_uia_window():
    candidates = _wa_uia_window_candidates()
    if candidates:
        return candidates[0][3]
    # ui_agent._find_window silently catches backend errors. Enumerate this
    # fallback here instead, so missing windows and failed enumeration differ.
    with _wa_physical_pixels("win32 window fallback") as ready:
        candidates = _wa_uia_window_candidates(backend="win32") if ready else []
    return candidates[0][3] if candidates else None


def _wa_gw_rect(w):
    if w is None:
        return None
    with _wa_physical_pixels("GW bbox") as ready:
        if not ready:
            return None
        try:
            l, t, width, height = int(w.left), int(w.top), int(w.width), int(w.height)
            return l, t, l + width, t + height
        except Exception as e:
            _wa_diagnostic("GW window rectangle fail", e)
            return None


def _wa_gw_window():
    with _wa_physical_pixels("GW enumeration") as ready:
        if not ready:
            return None
        try:
            import pygetwindow as gw
            candidates = []
            for w in gw.getWindowsWithTitle("WhatsApp"):
                try:
                    title = str(w.title)
                    if "whatsapp" in title.lower():
                        candidates.append((_wa_win_score(title, _wa_gw_rect(w)), w))
                except Exception as e:
                    _wa_diagnostic("GW window enumeration item fail", e)
            return max(candidates, key=lambda item: item[0])[1] if candidates else None
        except Exception as e:
            _wa_diagnostic("GW window enumeration fail", e)
            return None


def _wa_window_handle(window):
    for obj, attr in ((window, "_hWnd"), (window, "handle"),
                      (getattr(window, "element_info", None), "handle")):
        try:
            value = getattr(obj, attr, None)
            if value:
                return int(value)
        except (AttributeError, TypeError, ValueError):
            continue
    return None


def _wa_window_title(window):
    if window is None:
        return ""
    try:
        title = getattr(window, "title", None)
        return str(title if title is not None else window.window_text()).strip()
    except Exception as e:
        _wa_diagnostic("window title read fail", e)
        return _wa_el_name(window)


def _wa_foreground_info():
    """HWND + title, not the return string from activate()/focus_window()."""
    if _wa_on_windows():
        try:
            import ctypes
            from ctypes import wintypes
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            user32.GetForegroundWindow.argtypes = []
            user32.GetForegroundWindow.restype = wintypes.HWND
            user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
            user32.GetWindowTextLengthW.restype = ctypes.c_int
            user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
            user32.GetWindowTextW.restype = ctypes.c_int
            hwnd = user32.GetForegroundWindow()
            if not hwnd:
                return None, ""
            buf = ctypes.create_unicode_buffer(user32.GetWindowTextLengthW(hwnd) + 1)
            user32.GetWindowTextW(hwnd, buf, len(buf))
            return int(hwnd), buf.value
        except Exception as e:
            _wa_diagnostic("native foreground read fail; GW fallback", e)
    try:
        import pygetwindow as gw
        active = gw.getActiveWindow()
        if active is not None:
            return _wa_window_handle(active), _wa_window_title(active)
        return None, str(gw.getActiveWindowTitle() or "")
    except Exception as e:
        _wa_diagnostic("GW foreground fallback fail", e)
        return None, ""


def _wa_screen_window(element=None):
    if element is not None:
        try:
            return element.top_level_parent()
        except AttributeError:
            pass  # a wrapper without a parent API: use the selected window
        except Exception as e:
            _wa_diagnostic("UIA top-level window fallback", e)
    w = _wa_gw_window()
    return w if w is not None else _wa_uia_window()


def _wa_foreground_status(window=None):
    try:
        w = window if window is not None else _wa_screen_window()
        expected = _wa_window_handle(w)
        active, title = _wa_foreground_info()
        if expected and active:
            ok = expected == active
            return ok, "HWND target=%s foreground=%s" % (expected, active)
        # Handles unavailable: exact title fallback, never a fuzzy substring
        # in an unrelated terminal title. A known HWND mismatch cannot get here.
        wanted = _wa_window_title(w) if w is not None else "WhatsApp"
        ok = ("whatsapp" in wanted.lower() and title.strip().lower() == wanted.lower())
        return ok, "title fallback target=%r foreground=%r" % (wanted, title)
    except Exception as e:
        _wa_diagnostic("foreground verification fail", e)
        return False, "foreground unavailable"


def _wa_screen_click_allowed(operation, window=None):
    ok, detail = _wa_foreground_status(window)
    if not ok:
        _wa_print("[whatsapp_call] %s BLOCKED: foreground unverified (%s)" % (operation, detail))
    return ok


def _wa_focus_call_window():
    notes = []
    w = _wa_gw_window()
    if w is not None:
        try:
            if getattr(w, "isMinimized", False):
                w.restore()
            w.activate()
            notes.append("activate returned")
        except Exception as e:
            _wa_diagnostic("activate fail; checking actual foreground", e)
            notes.append("activate exception: " + str(e)[:100])
    # Windows sometimes reports error 0 even though the activation worked.
    # Verify before trying any fallback that might steal focus again.
    ok, detail = _wa_foreground_status(w)
    if not ok:
        try:
            import app_control
            notes.append("fallback: " + str(app_control.focus_window("WhatsApp"))[:100])
        except Exception as e:
            _wa_diagnostic("focus fallback fail", e)
            notes.append("focus fallback exception")
        ok, detail = _wa_foreground_status(w)
    return "foreground %s (%s); %s" % (
        "verified" if ok else "UNVERIFIED", detail, "; ".join(notes))


def _wa_ocr_is_terminal(text):
    low = str(text).lower()
    return next((m for m in _WA_OCR_SELF_MARKERS if m in low), None)


def _wa_ocr_regions():
    with _wa_physical_pixels("OCR regions") as ready:
        if not ready:
            return []
        regions = []
        # Off-screen / partly off-screen window: its VISIBLE part is read (clamped),
        # it is not rejected. Fully minimized windows still give no region.
        rect = _wa_visible_rect(_wa_gw_rect(_wa_gw_window()) or _wa_el_rect(_wa_uia_window()))
        if rect:
            l, t, r, b = rect
            regions.append(("whatsapp", (l, t, r - l, b - t)))
        return regions + [("active", None), ("full", None)]


def _wa_ocr_read(label, region):
    with _wa_physical_pixels("OCR capture") as ready:
        if not ready:
            raise RuntimeError("physical-pixel DPI context unavailable; OCR skipped")
        import vision_control
        if region is not None:
            return " ".join(str(item[0]) for item in
                            vision_control._ocr_screen(region_mode="custom", region=region))
        return vision_control.read_screen(region_mode=label)


def _wa_el_name(el):
    try:
        return str(getattr(el.element_info, "name", "") or "").strip()
    except Exception:
        return ""


def _wa_el_type(el):
    """UIA control_type (fallback class_name), lowercase."""
    try:
        ct = getattr(el.element_info, "control_type", None)
        if ct:
            return str(ct).strip().lower()
        return str(getattr(el.element_info, "class_name", "") or "").strip().lower()
    except Exception:
        return ""


def _wa_el_rect(el, diagnostic=None):
    if el is None:
        return None
    try:
        r = el.rectangle()
        return (int(r.left), int(r.top), int(r.right), int(r.bottom))
    except Exception as e:
        if diagnostic:
            _wa_diagnostic(diagnostic, e)
        return None


def _wa_control_key(el, name, ctype, rect):
    """Runtime ID is authoritative; geometry is ONLY the no-ID fallback.

    Different runtime IDs can legitimately share a name/type/rectangle. Do
    not merge them using a second geometry-only dedup pass.
    """
    try:
        rid = el.element_info.runtime_id
        rid = rid() if callable(rid) else rid
        if rid is not None:
            rid = tuple(rid)
            if rid:
                hash(rid)
                return "runtime", rid
    except Exception:
        pass  # missing/stale/unsupported RuntimeId: documented fallback
    return "name/type/rect", name.lower(), ctype, rect


_WA_PROBE_LIMIT = 10
_WA_NEAR_MISS_WORDS = ("call", "video", "voice", "audio", "phone", "handset", "camera",
                       "hang", "decline", "reject")


def _wa_scan_call_controls(window, video=False, end_call=False):
    """One descendants snapshot for strict raw/unique counts and compact probes."""
    weights = _WA_END_CALL_UI_NAME_WEIGHTS if end_call else _wa_call_name_weights(video)
    bad_words = _WA_END_CALL_BAD_NAME_WORDS if end_call else _WA_CALL_BAD_NAME_WORDS
    scan = dict(window=window, rect=_wa_el_rect(window), descendants=0, raw=0,
                candidates=[], near_misses=[], near_miss_count=0, error=None)
    if window is None:
        return scan
    try:
        descs = list(window.descendants())
        scan["descendants"] = len(descs)
    except Exception as e:
        _wa_diagnostic("%s descendants fail" % ("end-call" if end_call else "call"), e)
        scan["error"] = "%s: %s" % (type(e).__name__, str(e)[:160])
        return scan
    raw, near_seen = [], set()
    for el in descs:
        name = _wa_el_name(el)
        low = name.lower()
        strict = low in weights and not any(bad in low for bad in bad_words)
        if not strict and not any(word in low for word in _WA_NEAR_MISS_WORDS):
            continue
        ctype, rect = _wa_el_type(el), _wa_el_rect(el)
        if not strict:
            # Display-only dedup: long/repeated chat-history names must never
            # flood the probe, nor become click candidates.
            key = (name, ctype, rect)
            if key not in near_seen:
                near_seen.add(key)
                if len(scan["near_misses"]) < _WA_PROBE_LIMIT:
                    scan["near_misses"].append(key)
            continue
        score = weights[low] * 2
        if not end_call and rect and scan["rect"]:
            wl, wt, wr, wb = scan["rect"]
            if ((rect[1] - wt) <= max(1, wb - wt) * _WA_CALL_HEADER_TOP_RATIO
                    and (rect[0] - wl) >= max(1, wr - wl) * _WA_CALL_HEADER_LEFT_RATIO):
                score += _WA_CALL_HEADER_BONUS
        if ctype == "button":
            score += _WA_CALL_BUTTON_BONUS
        raw.append(((score, name, ctype, el), _wa_control_key(el, name, ctype, rect)))
    scan["raw"] = len(raw)
    scan["near_miss_count"] = len(near_seen)
    seen = set()
    for candidate, key in sorted(raw, key=lambda item: (-item[0][0], item[0][1].lower())):
        if key not in seen:
            seen.add(key)
            scan["candidates"].append(candidate)
    return scan


def _wa_scan_lines(scan):
    w, rect = scan["window"], scan["rect"]
    title = _wa_window_title(w)
    lines = ["whatsapp uia window: " + ("mila" if w is not None else "NAHI mila"),
             "window score=%d title=%r rect=%s" % (_wa_win_score(title, rect), title, rect),
             "descendants count: %d" % scan["descendants"],
             "STRICT candidates: raw=%d unique=%d (strict candidates)" %
             (scan["raw"], len(scan["candidates"]))]
    if scan["error"]:
        lines.append("candidate scan fail: " + scan["error"])
    for score, name, ctype, el in scan["candidates"][:_WA_PROBE_LIMIT]:
        lines.append("  score=%2d type=%s name=%r rect=%s" %
                     (score, ctype or "?", name[:140], _wa_el_rect(el)))
    lines.append("near-miss unique=%d (showing %d)" %
                 (scan["near_miss_count"], len(scan["near_misses"])))
    lines.extend("near-miss name=%r type=%s rect=%s" % (name[:140], ctype, rect)
                 for name, ctype, rect in scan["near_misses"])
    return lines


def _wa_uia_call_candidates(video=False, dump=False):
    """STRICT exact-name scoring unchanged; return unique controls, best first."""
    scan = _wa_scan_call_controls(_wa_uia_window(), video=video)
    if dump:
        _wa_print("\n".join(_wa_scan_lines(scan)))
    return scan["candidates"]


def _wa_point_in_rect(rect, x, y):
    return bool(rect and rect[0] > _WA_OFFSCREEN_LIMIT and rect[1] > _WA_OFFSCREEN_LIMIT
                and rect[0] <= x < rect[2] and rect[1] <= y < rect[3])


def _wa_screen_rect(window):
    return (_wa_gw_rect(window) if hasattr(window, "left")
            else _wa_el_rect(window, diagnostic="screen window rectangle fail"))


def _wa_uia_click(el):
    """Coordinate-free invoke survives focus/DPI failure. Screen clicks do not."""
    try:
        el.invoke()
        return True, "invoke"
    except Exception as e:
        _wa_diagnostic("invoke fail; guarded click_input fallback", e)
    with _wa_physical_pixels("UIA click_input") as ready:
        if not ready:
            return False, "click_input blocked: DPI unavailable"
        try:
            window = _wa_screen_window(el)
            rect = _wa_el_rect(el)
            if not rect or not _wa_point_in_rect(
                    _wa_screen_rect(window), (rect[0] + rect[2]) // 2, (rect[1] + rect[3]) // 2):
                return False, "click_input blocked: invalid/out-of-window bounds"
            if not _wa_screen_click_allowed("UIA click_input", window):
                return False, "click_input blocked: foreground unverified"
            el.click_input()
            return True, "click_input"
        except Exception as e:
            _wa_diagnostic("UIA click_input fail", e)
            return False, "click fail: " + str(e)[:100]


def _wa_click_call_button_ui(video=False):
    """Layer 1: up to three DISTINCT strict UIA controls, never fuzzy matches."""
    try:
        import ui_agent
    except Exception as e:
        _wa_diagnostic("ui_agent unavailable", e)
        return None
    if getattr(ui_agent, "IS_WIN", False) is not True:
        return None
    _wa_focus_call_window()
    time.sleep(0.3)
    cands = _wa_uia_call_candidates(video)
    if not cands:
        _wa_print("[whatsapp_call] UIA me strict call button nahi mila (fuzzy off)")
        return None
    for score, name, ctype, el in cands[:_WA_CALL_MAX_CLICK_TRIES]:
        ok, how = _wa_uia_click(el)
        if ok:
            note = "uia %s '%s' score=%d" % (how, name, score)
            _wa_print("[whatsapp_call] ui click OK: " + note)
            return note
        _wa_print("[whatsapp_call] ui click fail '%s': %s" % (name, how))
    return None


def _wa_guarded_vision_click(target):
    # A VLM request can take seconds: locate ONLY, then recheck the foreground
    # and window bounds before consuming its coordinates. OCR still verifies
    # call state in the caller; a dry-run/find result is never reported as a click.
    with _wa_physical_pixels("vision click") as ready:
        if not ready:
            return None
        try:
            window = _wa_screen_window()
            if not _wa_screen_click_allowed("vision_click", window):
                return None
            rect = _wa_screen_rect(window)
            if not rect:
                _wa_print("[whatsapp_call] vision_click BLOCKED: window bounds unavailable")
                return None
            import vision_agent
            res = vision_agent.vision_click(target, dry_run=True, use_active_window=True)
            if not isinstance(res, dict) or not res.get("ok"):
                _wa_print("[whatsapp_call] vision click miss: " + str(res)[:100])
                return None
            x, y = int(res["x"]), int(res["y"])
            import pyautogui
            if rect != _wa_screen_rect(window) or not _wa_point_in_rect(rect, x, y):
                _wa_print("[whatsapp_call] vision_click BLOCKED: moved window/out-of-window coords")
                return None
            if not _wa_screen_click_allowed("vision_click final click", window):
                return None
            pyautogui.click(x, y)
            return "vision_click (%d,%d)" % (x, y)
        except Exception as e:
            _wa_diagnostic("vision_click fail", e)
            return None


def _wa_click_call_button_vision(video=False):
    """Layer 2: verified-foreground, physical-pixel VLM locate + guarded click."""
    return _wa_guarded_vision_click(_WA_CALL_VISION_TARGETS[bool(video)])


def _wa_offset_click(off, end_call=False):
    with _wa_physical_pixels("configured coords") as ready:
        if not ready:
            return None
        try:
            import pyautogui
            w = _wa_gw_window()
            rect = _wa_gw_rect(w)
            if not rect:
                _wa_print("[whatsapp_call] coords BLOCKED: WhatsApp bounds unavailable")
                return None
            l, t, r, b = rect
            xoff, yoff = int(off[0]), int(off[1])
            x, y = (l + xoff, b - yoff) if end_call else (r - xoff, t + yoff)
            if (l < 0 or t < 0 or r - l < 100 or b - t < 100
                    or xoff < 0 or yoff < 0 or not _wa_point_in_rect(rect, x, y)):
                _wa_print("[whatsapp_call] coords BLOCKED: invalid offsets/window bounds")
                return None
            if not _wa_screen_click_allowed("configured coords", w):
                return None
            pyautogui.click(x, y)
            note = "coords click (%d,%d) offset=%dx%d" % (x, y, xoff, yoff)
            _wa_print("[whatsapp_call] " + note)
            return note
        except Exception as e:
            _wa_diagnostic("coords fallback fail", e)
            return None


def _wa_web_search_click(window, xy, pyautogui):
    """Shared chat-open path: never mix logical GW bounds with screen pixels."""
    with _wa_physical_pixels("web search coords") as ready:
        if not ready:
            return False
        try:
            rect = _wa_gw_rect(window)
            if not rect:
                return False
            if xy is not None:
                if not isinstance(xy, (tuple, list)) or len(xy) != 2:
                    return False
                x, y = int(xy[0]), int(xy[1])
            else:
                x, y = rect[0] + 150, rect[1] + 130
            if not _wa_point_in_rect(rect, x, y):
                _wa_print("[whatsapp_call] web search coords BLOCKED: out-of-window bounds")
                return False
            if not _wa_screen_click_allowed("web search coords", window):
                return False
            pyautogui.click(x, y)
            return True
        except Exception as e:
            _wa_diagnostic("web search coords fail; keyboard fallback", e)
            return False


def _wa_call_fallback_xy(video=False):
    """Layer 3: explicitly configured [x_from_right, y_from_top], default OFF."""
    try:
        cfg = _load_json(CONFIG_PATH) or {}
        key = "video" if video else "voice"
        off = (cfg.get("wa_call_button_offsets") or {}).get(key)
        if not isinstance(off, (list, tuple)) or len(off) != 2:
            _wa_print("[whatsapp_call] coords fallback DISABLED "
                  "(wa_call_button_offsets." + key + " missing/invalid)")
            return None
        return _wa_offset_click(off)
    except Exception as e:
        _wa_diagnostic("coords config fail", e)
        return None


def _wa_call_state_note(video=False, wait=None):
    """VERIFY (sabse zaroori): call screen sach me aaya?

    Returns (state, hint) jahan state in me se ek hai:
      "detected" - OCR me calling/ringing/end call jaisa text dikha -> call lagi
      "absent"   - OCR chala par call screen ka koi hint nahi -> call nahi lagi
      "unknown"  - OCR hi nahi chal paya -> confirm nahi kar sakte

    OCR pehle WhatsApp bbox, phir active window aur full screen. "call ended" / "no answer" hint
    NAHI hain - chat ke call-log message me bhi wahi text hota hai.
    """
    if wait is None:
        wait = WA_CALL_STATE_WAIT_SEC
    with _wa_physical_pixels("call-state OCR") as ready:
        if not ready:
            return WA_CALL_UNKNOWN, "DPI context unavailable; OCR skipped"
        try:
            if wait:
                time.sleep(wait)
            import vision_control
        except Exception as e:
            _wa_print("[whatsapp_call] verify skip (ocr unavailable): " + str(e)[:60])
            return WA_CALL_UNKNOWN, "ocr unavailable"
        text_seen = False
        for mode, region in _wa_ocr_regions():
            try:
                t = str(_wa_ocr_read(mode, region) or "")
            except Exception as e:
                _wa_print("[whatsapp_call] ocr '%s' fail: %s" % (mode, str(e)[:50]))
                continue
            if not t or _WA_OCR_EMPTY_MARK in t.lower():
                continue
            marker = _wa_ocr_is_terminal(t)
            if marker:
                _wa_print("[whatsapp_call] OCR DISCARD [%s]: terminal marker %r" % (mode, marker))
                continue
            text_seen = True
            low = t.lower()
            for hint in _WA_CALL_SCREEN_HINTS:
                if hint in low:
                    _wa_print("[whatsapp_call] verify OK: '%s' dikha (%s window)" % (hint, mode))
                    return WA_CALL_DETECTED, hint
            # Active window me hint nahi mila to full screen bhi dekho - WhatsApp
            # ki calling screen aksar ALAG window hoti hai, chat window me nahi.
        if not text_seen:
            _wa_print("[whatsapp_call] verify: ocr ne text nahi diya - confirm nahi kar sakte")
            return WA_CALL_UNKNOWN, "ocr ne text nahi diya"
        _wa_print("[whatsapp_call] verify MISS: call screen ka koi hint nahi")
        return WA_CALL_ABSENT, "no call-screen text"


def _wa_call_already_active(video=False):
    """Call pehle se chal rahi ho to double-dial mat karo (chat me button
    dobara dabane se call cut/switch ho sakti hai)."""
    state, hint = _wa_call_state_note(video, wait=0.6)
    if state == WA_CALL_DETECTED:
        _wa_print("[whatsapp_call] call already active ('%s') - dobara dial nahi kiya" % hint)
        return True
    return False


def _wa_call_probe(video=False, end_call=False):
    """Compact, no-click diagnostics. One descendants snapshot, no weight tuning."""
    focus = _wa_focus_call_window()
    kind = "end call" if end_call else ("video call" if video else "voice call")
    lines = ["=== whatsapp_call probe (%s) ===" % kind, "focus-result: " + focus]
    try:
        import ui_agent
        lines.append("ui_agent IS_WIN: %s" % getattr(ui_agent, "IS_WIN", None))
        windows = _wa_uia_window_candidates()
        lines.append("UIA windows: %d (showing at most %d)" % (len(windows), _WA_PROBE_LIMIT))
        for score, title, rect, _ in windows[:_WA_PROBE_LIMIT]:
            lines.append("window score=%d title=%r rect=%s" % (score, title, rect))
        w = windows[0][3] if windows else _wa_uia_window()
        lines.extend(_wa_scan_lines(_wa_scan_call_controls(w, video, end_call)))
    except Exception as e:
        _wa_diagnostic("probe candidate scan fail", e)
        lines.append("candidate scan fail: " + str(e)[:160])
    weights = _WA_END_CALL_UI_NAME_WEIGHTS if end_call else _wa_call_name_weights(video)
    bad_words = _WA_END_CALL_BAD_NAME_WORDS if end_call else _WA_CALL_BAD_NAME_WORDS
    lines.append("%s name weights: %s" % ("END-call" if end_call else "call", weights))
    lines.append("%s bad words: %s" % ("END-call" if end_call else "call", list(bad_words)))
    with _wa_physical_pixels("probe OCR") as ready:
        lines.append("screen DPI: " + ("physical-pixel context ready" if ready else "UNAVAILABLE; OCR skipped"))
        if ready:
            for mode, region in _wa_ocr_regions():
                try:
                    txt = " ".join(str(_wa_ocr_read(mode, region) or "").split())
                    marker = _wa_ocr_is_terminal(txt)
                    lines.append("ocr[%s]%s: %s" % (mode,
                        " DISCARD terminal=" + marker if marker else "", txt[:200] or "(khaali)"))
                except Exception as e:
                    lines.append("ocr[%s] unavailable: %s" % (mode, str(e)[:160]))
    state, hint = _wa_call_state_note(video, wait=0)
    lines.append("call state: %s (%s)" % (state, hint))
    cfg = _load_json(CONFIG_PATH) or {}
    lines.append("wa_call_button_offsets: %s" % str(cfg.get("wa_call_button_offsets")))
    lines.append("wa_end_call_button_offsets: %s" % str(cfg.get("wa_end_call_button_offsets")))
    lines.append("wa_call_names: %s" % str(cfg.get("wa_call_names")))
    out = "\n".join(lines)
    _wa_print(out)
    return out


_WA_END_CALL_UI_NAME_WEIGHTS = {
    "end call": 3, "end call button": 3, "end video call": 3,
    "end video call button": 3, "hang up": 3, "hangup": 3,
    "hang up button": 3, "decline": 2, "decline call": 2,
    "reject": 2, "reject call": 2,
}
_WA_END_CALL_BAD_NAME_WORDS = ("missed", "ended", "no answer", "callback",
                               "call back", "incoming", "outgoing")
_WA_END_CALL_VISION_TARGET = (
    "red round end call / hang up button on the WhatsApp calling screen. "
    "it is NOT text inside chat messages and NOT the phone handset icon "
    "in the chat header")


def _wa_near_miss_names(window=None):
    w = window if window is not None else _wa_uia_window()
    return _wa_scan_call_controls(w)["near_misses"]


def _wa_uia_end_call_candidates(dump=False):
    scan = _wa_scan_call_controls(_wa_uia_window(), end_call=True)
    if dump:
        _wa_print("\n".join(_wa_scan_lines(scan)))
    return scan["candidates"]


def _wa_click_end_call_button_ui():
    for score, name, ctype, el in _wa_uia_end_call_candidates()[:_WA_CALL_MAX_CLICK_TRIES]:
        ok, how = _wa_uia_click(el)
        if ok:
            return "uia %s %s" % (how, name)
        _wa_print("[whatsapp_call] end-call UIA click fail %r: %s" % (name, how))
    return None


def _wa_click_end_call_button_vision():
    return _wa_guarded_vision_click(_WA_END_CALL_VISION_TARGET)


def _wa_end_call_fallback_xy():
    """Explicit [x_from_left, y_from_bottom] offsets, default OFF."""
    try:
        cfg = _load_json(CONFIG_PATH) or {}
        off = cfg.get("wa_end_call_button_offsets")
        if not isinstance(off, (list, tuple)) or len(off) != 2:
            _wa_print("[whatsapp_call] end-call coords fallback DISABLED (missing/invalid offsets)")
            return None
        return _wa_offset_click(off, end_call=True)
    except Exception as e:
        _wa_diagnostic("end-call coords config fail", e)
        return None


def _wa_end_call_probe():
    return _wa_call_probe(end_call=True)


def _wa_app_windows():
    """Visible top-level windows that belong to WhatsApp: title OR owner process says
    WhatsApp (a separate call window may be titled with the contact's name). Same
    (score, title, rect, window) shape as _wa_uia_window_candidates. None = the list
    itself could not be read, which is unknown and never proof of 'no call'."""
    try:
        import ui_agent
        if not ui_agent.IS_WIN:
            return None
        if ui_agent._Desktop is None:
            ui_agent._get_pwa()
        if ui_agent._Desktop is None:
            return None
        import psutil
        out = []
        for w in ui_agent._Desktop(backend="uia").windows(visible_only=True):
            try:
                title = str(w.window_text() or "")
                owner = psutil.Process(w.process_id()).name().lower()
                if not ("whatsapp" in owner or "whatsapp" in title.lower() or "call" in title.lower()):
                    continue
                rect = _wa_el_rect(w, diagnostic="app window rectangle fail")
                out.append((_wa_win_score(title, rect), title, rect, w))
            except Exception as e:
                _wa_diagnostic("app window item fail", e)
        return out
    except Exception as e:
        _wa_diagnostic("app window enumeration fail", e)
        return None


def _wa_visible_candidate(cand):
    """(score, title, rect, window) that is on screen and window-sized."""
    rect = cand[2]
    if not rect:
        return False
    l, t, r, b = rect
    return (l > _WA_OFFSCREEN_LIMIT and t > _WA_OFFSCREEN_LIMIT
            and r - l >= _WA_MIN_WINDOW_SIZE and b - t >= _WA_MIN_WINDOW_SIZE)


def _wa_call_absence_proven():
    """POSITIVE proof of 'no call'. OCR 'absent' (text tha, call hint nahi) kaafi nahi.

    Chahiye:
      - WhatsApp ki visible windows (title ya process se) exactly EK
      - wo window call-titled nahi, aur chat ka box (search/composer) dikhta hai
      - uske UIA tree me strict End-call control nahi
    Kuch bhi unreadable => not proven. Limit: call window jiska title aur process dono
    WhatsApp jaise na hon, wo yahan nahi dikhegi (docs/WHATSAPP_HARDENING.md me noted).
    Returns (proven, detail).
    """
    wins = _wa_app_windows()
    if wins is None:
        return False, "WhatsApp window list unreadable"
    visible = [cand for cand in wins if _wa_visible_candidate(cand)]
    if not visible:
        return False, "WhatsApp window nahi mili"
    if len(visible) > 1:
        return False, "%d visible WhatsApp windows (call window ho sakti hai)" % len(visible)
    _score, title, _rect, win = visible[0]
    if "call" in str(title).lower():
        return False, "call-titled window"
    lay = _wa_chat_layout(win)
    if lay["error"]:
        return False, "UIA tree read fail"
    if not (lay["search"][0] or lay["composer"][0]):
        return False, "chat box nahi dikha (call screen ho sakti hai)"
    scan = _wa_scan_call_controls(win, end_call=True)
    if scan["error"]:
        return False, "UIA tree read fail"
    if scan["candidates"]:
        return False, "End-call control UIA me dikha"
    return True, "ek WhatsApp chat window, End button nahi"


def whatsapp_call_end(args=None):
    """Call kaato. 'Koi call nahi' sirf POSITIVE proof ke saath bolo.

    OCR 'absent' proof NAHI hai: UIA End button try karo; wo bhi na mile to honest
    'call state verify nahi hua' (kuch kaata nahi). Detected call par UI -> vision ->
    coords chain chalti hai.
    """
    if _wa_call_wants_probe(args):
        return _wa_end_call_probe()
    _wa_focus_call_window()
    state, hint = _wa_call_state_note(wait=0.6)
    attempts = []
    seen_active = state == WA_CALL_DETECTED
    if state == WA_CALL_ABSENT:
        proven, why = _wa_call_absence_proven()
        if proven:
            return "Boss, abhi koi WhatsApp call chal hi nahi rahi, kaatne ko kuch nahi hai."
        _wa_print("[whatsapp_call] end: OCR absent without proof (%s) - UIA End button try" % why)
        attempts.append("OCR me call hint nahi, par 'no call' ka proof nahi (%s)" % why)
    elif state == WA_CALL_UNKNOWN:
        attempts.append("call state unknown: " + str(hint))
    clickers = ((_wa_click_end_call_button_ui, _wa_click_end_call_button_vision,
                 _wa_end_call_fallback_xy)
                if seen_active else (_wa_click_end_call_button_ui,))
    clicked = False
    for clicker in clickers:
        try:
            note = clicker()
        except Exception as e:
            attempts.append(clicker.__name__ + " crash: " + str(e)[:100])
            continue
        if not note:
            attempts.append(clicker.__name__ + " unavailable")
            continue
        clicked = True
        state, hint = _wa_call_state_note()
        if state == WA_CALL_ABSENT:
            proven, why = _wa_call_absence_proven()
            if proven:
                return "WhatsApp call kaat di."
            attempts.append("%s: OCR absent, proof nahi (%s)" % (note, why))
            continue
        attempts.append("%s verify=%s: %s" % (note, state, hint))
        if state == WA_CALL_DETECTED:
            seen_active = True
    if seen_active:
        return ("Call kaat nahi paya, fail: " + " ; ".join(attempts)
                + ". Debug: python comms_agent.py --end-call-probe")
    if clicked:
        return ("End button dabaya, par call state verify nahi hua. Call screen khud check karo. "
                "Debug: python comms_agent.py --end-call-probe")
    return ("WhatsApp call state verify nahi hua, isliye kuch kaata nahi (" + " ; ".join(attempts)
            + "). Call screen khud check karo. Debug: python comms_agent.py --end-call-probe")


def _wa_chat_probe():
    """READ-ONLY chat diagnostics for the currently open chat (no typing, no clicks).

    Shows the header names the verifier can see and whether the search box and
    composer UIA values are readable. Review or redact names before sharing output.
    """
    focus = _wa_focus_call_window()
    lines = ["=== whatsapp chat probe (read-only) ===", "focus-result: " + focus]
    win = _wa_uia_window()
    lay = _wa_chat_layout(win)
    lines.append("UIA window: %s rect=%s" % ("mila" if win is not None else "NAHI mila", lay["rect"]))
    lines.append("header band names (UIA, max 3): "
                 + (", ".join(repr(n[:40]) for n in lay["header"][:3]) or "none"))
    for label in ("search", "composer"):
        count, value = lay[label]
        lines.append("%s box: candidates=%d value=%s" % (
            label, count, "unreadable/ambiguous" if value is None else "readable len=%d" % len(value)))
    with _wa_physical_pixels("chat probe OCR") as ready:
        if ready and lay["rect"]:
            lines_ocr = _wa_header_ocr_lines(_wa_gw_rect(_wa_gw_window()) or lay["rect"])
            lines.append("header OCR lines: %s" % ("unreadable" if lines_ocr is None else len(lines_ocr)))
            if lines_ocr:
                lines.append("header OCR (max 3): " + " | ".join(item[:40] for item in lines_ocr[:3]))
    out = "\n".join(lines)
    _wa_print(out)
    return out


def _wa_unpack_result(res):
    """_wa_open_chat_and_run apna 2-tuple (ok, note) bhi de sakta hai aur
    after_open ka 3-tuple (ok, note, state) bhi. Dono handle karo.
    Returns (ok, note, state)."""
    if not isinstance(res, (tuple, list)):
        return False, str(res), WA_CALL_UNKNOWN
    try:
        n = len(res)
    except Exception:
        return False, str(res), WA_CALL_UNKNOWN
    if n >= 3:
        return bool(res[0]), str(res[1]), str(res[2] or WA_CALL_UNKNOWN)
    if n == 2:
        return bool(res[0]), str(res[1]), WA_CALL_UNKNOWN
    return False, str(res), WA_CALL_UNKNOWN


def whatsapp_call(args):
    """WhatsApp VOICE/VIDEO call lagao - contact naam se chat khol kar (header EXACT verify)
    call button STRICT UIA -> vision -> coords chain se click karo. Har click ke BAAD call
    screen OCR se VERIFY hota hai; verify na ho to jhoothi success NAHI bolta.
    Args: {contact: str, video: bool, probe: bool}"""
    args = args or {}
    target = _wa_call_target(args)
    video = _wa_call_wants_video(args)
    kind = "video call" if video else "voice call"

    if _wa_call_wants_probe(args):
        return _wa_call_probe(video)

    if not target:
        return "Kisko call karna hai? Contact ka naam bolo."

    # Call hamesha naam se chat khol kar lagti hai (header EXACT verify); number
    # dial nahi hota. contacts.json sirf EXACT naam se dekha jaata hai (whatsapp_send
    # wala resolver): 'Sam' kabhi 'Samir' ka contact nahi banta. Agar is EXACT naam
    # ke alag-alag numbers saved hain, toh naam unique nahi hai -> call nahi.
    if not _wa_target_is_number(target):
        status, phone = _wa_resolve_phone_exact(target)
        if status == WA_PHONE_AMBIGUOUS:
            return (target + " ko " + kind + " nahi laga paya, fail: is naam se contacts me "
                    "alag-alag numbers saved hain, galat insaan ko call na lage isliye WhatsApp "
                    "nahi chheda. Contact ka naam unique karo.")
        if status == WA_PHONE_OK:
            _wa_print("[whatsapp_call] contact exact match: %s (number ...%s)"
                      % (target, phone[-4:]))

    def _do_call(_pg, _clipboard, mode):
        _wa_focus_call_window()
        time.sleep(0.5)
        # Window handle pehle pakdo: click ke baad header check isi window par chale.
        main_win = _wa_uia_window()
        # Click se pehle: chat header abhi bhi EXACT target hai? (focus change ke baad)
        header_ok, header_detail = _wa_chat_header_check(target, window=main_win)
        if not header_ok:
            _wa_print("[whatsapp_call] header check before click FAIL: " + header_detail)
            return False, "chat header verify nahi hua", WA_CHAT_HEADER_UNVERIFIED

        # Double-dial guard
        if _wa_call_already_active(video):
            return True, "call pehle se active thi, dobara dial nahi kiya", WA_CALL_DETECTED

        def _confirmed(note, hint):
            # Call hint mila: chat header ab bhi target ka hona chahiye (call naam se bandhi ho).
            still_ok, still_detail = _wa_chat_header_check(target, window=main_win)
            if not still_ok:
                _wa_print("[whatsapp_call] call hint mila par header post-click check FAIL: "
                          + still_detail)
                return False, str(note), WA_CALL_UNKNOWN
            # Spoken reply me parentheses nahi (bolo.py TTS strip karta hai)
            _wa_print("[whatsapp_call] method note: " + str(note)
                      + " | verify: " + str(hint) + " | " + mode + " mode")
            return True, str(note), WA_CALL_DETECTED

        attempts = []
        clicked = False
        state = WA_CALL_UNKNOWN
        for clicker in (_wa_click_call_button_ui,
                        _wa_click_call_button_vision,
                        _wa_call_fallback_xy):
            try:
                note = clicker(video)
            except Exception as e:
                note = None
                _wa_print("[whatsapp_call] %s crash: %s" % (clicker.__name__, str(e)[:60]))
            if not note:
                attempts.append(clicker.__name__ + ": miss")
                continue
            clicked = True
            attempts.append(clicker.__name__ + ": " + str(note))
            state, hint = _wa_call_state_note(video)
            if state == WA_CALL_DETECTED:
                return _confirmed(note, hint)
            _wa_print("[whatsapp_call] verify %s after %s (%s) - next layer try"
                      % (state, clicker.__name__, hint))

        # Koi bhi layer confirm nahi kar paya - ek aakhri check
        state, hint = _wa_call_state_note(video)
        if state == WA_CALL_DETECTED:
            _wa_print("[whatsapp_call] method note: final check verified (" + hint + ")")
            return _confirmed("final check", hint)
        _wa_print("[whatsapp_call] method note: " + " ; ".join(attempts)
                  + " | verify: " + str(state) + " | " + mode + " mode")
        if not clicked:
            return False, " ; ".join(attempts) or "koi click layer chala hi nahi", WA_CALL_NOCLICK
        return False, " ; ".join(attempts), state

    res = _wa_open_chat_and_run(target, after_open=_do_call)
    # after_open chala (3-tuple) ya chat hi nahi khuli (2-tuple) - dono handle
    chat_phase_only = not (isinstance(res, tuple) and len(res) >= 3)
    ok, note, state = _wa_unpack_result(res)
    _wa_print("[whatsapp_call] result: ok=%s state=%s note=%s" % (ok, state, str(note)[:90]))

    if chat_phase_only:
        # Chat hi nahi khuli - WhatsApp/login/app ka masla
        return (target + " ko " + kind + " nahi laga paya - fail: " + note + ". "
                "WhatsApp login ya app check karo, ya number save karo: "
                "save contact " + target + " number 10 digit")

    if ok:
        return ("WhatsApp me " + target + " ko " + kind + " laga diya. "
                "Ringing ho raha hoga.")

    if state == WA_CHAT_AMBIGUOUS:
        return (target + " ko " + kind + " nahi laga paya, fail: is naam ke ek se zyada chats "
                "mile, galat insaan ko call na lage isliye call nahi ki. Number se bolo.")

    if state == WA_CHAT_HEADER_UNVERIFIED:
        return (target + " ko " + kind + " nahi laga paya, fail: chat header me naam verify "
                "nahi hua, isliye call nahi ki. Chat khol ke check karo.")

    if state == WA_CALL_NOCLICK:
        return (target + " ko " + kind + " nahi laga paya, fail: call button click "
                "hi nahi hua, UIA aur vision dono me button nahi mila. "
                "Chat kholke khud try karo, ya debug chalao: "
                "python comms_agent.py --call-probe")

    if state == WA_CALL_ABSENT:
        return (target + " ko " + kind + " nahi laga paya, fail: call button click "
                "hua par call verify nahi hua (calling screen ka text nahi mila). "
                "Chat kholke khud try karo, ya debug chalao: python comms_agent.py --call-probe")

    # OCR chala hi nahi - jhooth nahi bolenge, par hard fail bhi nahi
    return (target + " ke chat me " + kind + " button dabaya, par call confirm "
            "nahi kar paya. WhatsApp khud check kar lo.")


def whatsapp_reply(args):
    """Explicit recipient ko reply DIRECT bhejo (whatsapp_send ke verified path se).

    Implicit "last chat" kabhi nahi: purana flow focused window me paste karke
    Enter dabata tha bina recipient pehchane. Recipient + message zaroori hai;
    sirf explicit auto_send=false par draft banta hai.
    """
    if not isinstance(args, dict):
        return "Reply fail: contact naam ya number aur message do; kuch nahi bheja."
    target = args.get("contact") or args.get("phone") or args.get("to")
    message = args.get("message") or args.get("text") or args.get("msg")
    if not isinstance(target, str) or not target.strip():
        return "Reply fail: recipient verify nahi hai; contact naam ya number do. Kuch nahi bheja."
    if not isinstance(message, str) or not message.strip():
        return "Reply fail: message do. Kuch nahi bheja."
    payload = {"contact": target.strip(), "message": message.strip()}
    if "auto_send" in args:
        payload["auto_send"] = args["auto_send"]
    return whatsapp_send(payload)


if __name__ == "__main__":
    # CALL DEBUG: python comms_agent.py [--video] --call-probe
    # WhatsApp ke open chat me strict UIA candidates + OCR dump karta hai,
    # kuch click NAHI karta. Output Boss bhejta hai -> weights tune hote hain.
    if "--end-call-probe" in sys.argv:
        _wa_end_call_probe()
        sys.exit(0)
    if "--call-probe" in sys.argv:
        _wa_call_probe("--video" in sys.argv)
        sys.exit(0)
    if "--chat-probe" in sys.argv:
        _wa_chat_probe()
        sys.exit(0)
    print("=== Phase 5 comms_agent TEST ===")
    print(calendar_add({"title": "Team standup", "when": "tomorrow 9 am"}))
    print(calendar_add({"title": "Pappu birthday", "when": "25 dec"}))
    print(calendar_list({"when": "week"}))
    print(save_contact({"name": "Ravi", "phone": "9876543210"}))
    print(_resolve_contact("Ravi"))
    print(calendar_delete({"title": "standup"}))
    print("Config path:", CONFIG_PATH)
