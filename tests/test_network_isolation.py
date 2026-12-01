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
assert socket.socket.connect.__name__ == "_blocked"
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
    script = 'import socket; assert socket.socket.connect.__name__ == "_blocked"'
    result = subprocess.run([sys.executable, "-c", script], cwd=tmp_path, env=env,
                            capture_output=True, text=True, timeout=30)
    assert result.returncode != 0
    assert "AssertionError" in result.stderr
