"""Network deny guard used only by the test process and its Python children."""
import contextlib
import socket
import threading


class NetworkBlocked(BaseException):
    """Not an Exception: application fallback handlers must not hide a leak."""


def _blocked(*args, **kwargs):
    raise NetworkBlocked("Network access is forbidden in NOVA unit tests")


_blocked.__nova_network_guard__ = True


def is_guarded(func):
    """True when `func` is one of this guard's replacements (child checks use it)."""
    return getattr(func, "__nova_network_guard__", False) is True


# Windows has no native AF_UNIX socketpair here, so socket.socketpair() (used by
# every asyncio event loop for its self-pipe) builds one by connecting two
# loopback TCP sockets. That single in-process connect is allowed ONLY while
# socket.socketpair() runs in the same thread and ONLY to a loopback literal.
# Loopback outside socketpair (e.g. a local Ollama/HTTP server) stays blocked.
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1"})
_scope = threading.local()


def _in_socketpair():
    return getattr(_scope, "depth", 0) > 0


@contextlib.contextmanager
def _socketpair_scope():
    _scope.depth = getattr(_scope, "depth", 0) + 1
    try:
        yield
    finally:
        _scope.depth -= 1


def _is_loopback_literal(address):
    return (isinstance(address, tuple) and len(address) >= 2
            and address[0] in _LOOPBACK_HOSTS)


def _gated_connect(original):
    def connect(self, address, *args, **kwargs):
        if _in_socketpair() and _is_loopback_literal(address):
            return original(self, address, *args, **kwargs)
        return _blocked()
    connect.__nova_network_guard__ = True
    return connect


def _scoped_socketpair(original):
    def socketpair(*args, **kwargs):
        with _socketpair_scope():
            return original(*args, **kwargs)
    socketpair.__nova_network_guard__ = True
    return socketpair


_originals = None


def install():
    global _originals
    if _originals is not None:
        return
    targets = [(socket.socket, "connect"), (socket.socket, "connect_ex"),
               (socket.socket, "sendto"), (socket, "getaddrinfo"),
               (socket, "create_connection"), (socket, "socketpair")]
    if hasattr(socket.socket, "sendmsg"):
        targets.append((socket.socket, "sendmsg"))
    _originals = [(owner, name, getattr(owner, name)) for owner, name in targets]
    for owner, name, original in _originals:
        if name == "connect":
            replacement = _gated_connect(original)
        elif name == "socketpair":
            replacement = _scoped_socketpair(original)
        else:
            replacement = _blocked
        setattr(owner, name, replacement)


def restore():
    global _originals
    if _originals is None:
        return
    for owner, name, value in _originals:
        setattr(owner, name, value)
    _originals = None
