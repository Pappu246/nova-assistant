"""
NOVA file protection helpers.

`os.chmod(path, 0o600)` is a POSIX idea: on Windows it only toggles the
read-only attribute and does nothing about who can read the file. Files that
hold credentials or a voice profile therefore also get an explicit ACL:

    icacls <file> /inheritance:r /grant:r <user>:(F)

which removes inherited ACEs and grants full control to the current user only.
The command is an argv list (no shell), and the user name comes from the
environment, never from model output.

If the ACL step fails, the file is NOT considered hardened on Windows: chmod is
attempted as a courtesy but reported as a weak, unsuccessful outcome so callers
can fail closed instead of claiming the credential file is protected.
"""
import getpass
import os
import subprocess

_SECRET_MODE = 0o600


def is_windows():
    return os.name == "nt"


def current_user():
    """Account name for the ACL grant (best effort, never a secret)."""
    for key in ("USERNAME", "USER"):
        value = os.environ.get(key)
        if value and value.strip():
            return value.strip()
    try:
        return getpass.getuser()
    except Exception:
        return ""


def windows_acl_commands(path, user=None):
    """The exact argv lists used to lock a file down on Windows."""
    user = (user or current_user()).strip()
    if not path or not user:
        return []
    return [
        ["icacls", path, "/inheritance:r"],
        ["icacls", path, "/grant:r", user + ":(F)"],
    ]


def harden_file(path, mode=_SECRET_MODE, user=None):
    """
    Restrict `path` to the current user. Returns (ok, mechanism).

    mechanism: "acls" on Windows, "chmod" on POSIX, "" when hardening failed.

    WINDOWS PERMISSION FIX: only ``icacls`` actually restricts *who* can read a
    file on Windows. ``os.chmod`` there merely toggles the read-only attribute,
    so it is still attempted as a best-effort courtesy but the result is
    reported as a FAILURE (``(False, "chmod-weak")``) - never as success. The
    previous implementation returned ``(True, "chmod")``, which made callers
    such as ``comms_agent._harden()`` report an unprotected credential file as
    securely hardened and defeated the strict fail-closed write path.

    On POSIX ``os.chmod`` genuinely restricts access, so a successful chmod is
    still a success and the historical contract is unchanged there.
    """
    if not path:
        return False, ""
    if is_windows():
        commands = windows_acl_commands(path, user=user)
        if commands:
            ok = True
            for argv in commands:
                try:
                    result = subprocess.run(argv, shell=False, check=False,
                                            stdout=subprocess.DEVNULL,
                                            stderr=subprocess.DEVNULL)
                    ok = ok and result.returncode == 0
                except Exception:
                    ok = False
            if ok:
                return True, "acls"
        # ACL hardening failed. chmod cannot establish read restrictions on
        # Windows, so it must NOT be reported as a security success. It is
        # still attempted (it clears the read-only bit path and leaves the file
        # in a predictable state), and the weak outcome is surfaced explicitly.
        try:
            os.chmod(path, mode)
            return False, "chmod-weak"
        except Exception:
            return False, ""
    try:
        os.chmod(path, mode)
        return True, "chmod"
    except Exception:
        return False, ""


def protection_status(path):
    """Diagnostic summary - contains no file contents."""
    info = {"path": path, "exists": os.path.exists(path)}
    try:
        info["mode"] = oct(os.stat(path).st_mode & 0o777)
    except Exception:
        info["mode"] = None
    info["windows_acls"] = is_windows()
    return info
