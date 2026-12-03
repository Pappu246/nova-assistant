"""The unit-test process and its Python children must not use sockets."""
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys

import nova_test_safety
import pytest


def test_socket_and_dns_calls_are_denied():
    with socket.socket() as sock:
        with pytest.raises(nova_test_safety.NetworkBlocked):
            sock.connect(("192.0.2.1", 9))
    with pytest.raises(nova_test_safety.NetworkBlocked):
        socket.getaddrinfo("example.invalid", 443)


def test_python_child_inherits_the_network_guard(tmp_path):
    script = '''
import socket
assert getattr(socket.socket.connect, "__nova_network_guard__", False) is True
for address in (("192.0.2.1", 9), ("127.0.0.1", 9)):
    with socket.socket() as sock:
        try:
            sock.connect(address)
        except BaseException as error:
            assert type(error).__name__ == "NetworkBlocked", repr(error)
        else:
            raise AssertionError("connect guard missing for %r" % (address,))
a, b = socket.socketpair()   # asyncio self-pipe still works in children
a.close(); b.close()
try:
    socket.getaddrinfo("example.invalid", 443)
except BaseException as error:
    assert type(error).__name__ == "NetworkBlocked"
else:
    raise AssertionError("DNS guard missing")
'''
    result = subprocess.run([sys.executable, "-c", script], cwd=tmp_path,
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr


def test_child_guard_regression_is_detected(tmp_path):
    source = Path(__file__).resolve().parent.parent / "test_support" / "safety_guard"
    mutated = tmp_path / "mutated"
    shutil.copytree(source, mutated, ignore=shutil.ignore_patterns("__pycache__"))
    (mutated / "sitecustomize.py").write_text("# mutation: guard disabled\n", encoding="utf-8")
    env = os.environ.copy()
    env["PYTHONPATH"] = str(mutated)
    script = ('import socket; '
              'assert getattr(socket.socket.connect, "__nova_network_guard__", False) is True')
    result = subprocess.run([sys.executable, "-c", script], cwd=tmp_path, env=env,
                            capture_output=True, text=True, timeout=30)
    assert result.returncode != 0
    assert "AssertionError" in result.stderr


# ---- Windows asyncio self-pipe: socketpair() loopback, and nothing else ----

def test_loopback_connect_outside_socketpair_is_denied():
    # A local Ollama / HTTP server on localhost must stay unreachable.
    for host in ("127.0.0.1", "::1"):
        family = socket.AF_INET6 if ":" in host else socket.AF_INET
        try:
            sock = socket.socket(family)
        except OSError:
            continue
        with sock:
            with pytest.raises(nova_test_safety.NetworkBlocked):
                sock.connect((host, 11434))
            with pytest.raises(nova_test_safety.NetworkBlocked):
                sock.connect_ex((host, 11434))


def test_socketpair_scope_allows_only_loopback_literals():
    with nova_test_safety._socketpair_scope():
        with socket.socket() as sock:
            with pytest.raises(nova_test_safety.NetworkBlocked):
                sock.connect(("192.0.2.1", 9))
        with socket.socket() as sock:
            with pytest.raises(nova_test_safety.NetworkBlocked):
                sock.connect(("localhost", 9))   # names would need DNS: denied
        with pytest.raises(nova_test_safety.NetworkBlocked):
            socket.getaddrinfo("example.invalid", 443)
        with pytest.raises(nova_test_safety.NetworkBlocked):
            socket.create_connection(("192.0.2.1", 9))


def test_socketpair_scope_does_not_leak_to_other_threads():
    import threading
    errors = []

    def other_thread():
        with socket.socket() as sock:
            try:
                sock.connect(("127.0.0.1", 9))
            except BaseException as error:  # noqa: BLE001 - NetworkBlocked is BaseException
                errors.append(type(error).__name__)
    with nova_test_safety._socketpair_scope():
        worker = threading.Thread(target=other_thread)
        worker.start()
        worker.join(10)
    assert errors == ["NetworkBlocked"]


def test_loopback_socketpair_fallback_works_inside_scope():
    """What socket.socketpair() does on Windows: listen + connect on 127.0.0.1."""
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        with nova_test_safety._socketpair_scope():
            client = socket.socket()
            client.connect(listener.getsockname())
        server, _ = listener.accept()
        with client, server:
            client.sendall(b"x")
            assert server.recv(1) == b"x"


@pytest.mark.skipif(not hasattr(socket, "_fallback_socketpair"),
                    reason="CPython < 3.12 exposes no pure-Python socketpair fallback")
def test_cpython_fallback_socketpair_works_under_guard():
    with nova_test_safety._socketpair_scope():
        a, b = socket._fallback_socketpair()
    with a, b:
        a.sendall(b"y")
        assert b.recv(1) == b"y"


def test_socketpair_and_asyncio_run_work_under_guard():
    import asyncio
    assert nova_test_safety.is_guarded(socket.socketpair)
    a, b = socket.socketpair()
    with a, b:
        a.sendall(b"z")
        assert b.recv(1) == b"z"

    async def synthetic():
        await asyncio.sleep(0)
        return "ok"
    assert asyncio.run(synthetic()) == "ok"
