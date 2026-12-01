"""Network deny guard used only by the test process and its Python children."""
import socket


class NetworkBlocked(BaseException):
    """Not an Exception: application fallback handlers must not hide a leak."""


def _blocked(*args, **kwargs):
    raise NetworkBlocked("Network access is forbidden in NOVA unit tests")


_originals = None


def install():
    global _originals
    if _originals is not None:
        return
    targets = [(socket.socket, "connect"), (socket.socket, "connect_ex"),
               (socket.socket, "sendto"), (socket, "getaddrinfo"),
               (socket, "create_connection")]
    if hasattr(socket.socket, "sendmsg"):
        targets.append((socket.socket, "sendmsg"))
    _originals = [(owner, name, getattr(owner, name)) for owner, name in targets]
    for owner, name, _ in _originals:
        setattr(owner, name, _blocked)


def restore():
    global _originals
    if _originals is None:
        return
    for owner, name, value in _originals:
        setattr(owner, name, value)
    _originals = None
