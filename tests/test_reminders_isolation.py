"""End-to-end checks in a disposable copy, never the developer's store."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest
import reminders


ROOT = Path(__file__).resolve().parent.parent
SENTINEL = b'[{"text":"private-sentinel","when":"2099-01-01T00:00:00","done":false}]'


def _copy_app(tmp_path):
    copy = tmp_path / "app"
    (copy / "tests").mkdir(parents=True)
    for name in ("reminders.py", "memory.py", "tools.py", "app_control.py",
                 "vision_control.py", "comms_agent.py", "identity.py"):
        shutil.copyfile(ROOT / name, copy / name)
    shutil.copyfile(ROOT / "tests" / "conftest.py", copy / "tests" / "conftest.py")
    shutil.copytree(ROOT / "test_support" / "fake_keyring" / "keyring",
                    copy / "test_support" / "fake_keyring" / "keyring",
                    ignore=shutil.ignore_patterns("__pycache__"))
    return copy


def _environment(tmp_path):
    env = os.environ.copy()
    env["HOME"] = env["USERPROFILE"] = str(tmp_path)
    env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    env.pop("PYTHONPATH", None)
    return env


@pytest.mark.parametrize("seeded", [True, False])
def test_first_collection_import_avoids_real_store(tmp_path, seeded):
    app = _copy_app(tmp_path)
    real = app / "reminders.json"
    if seeded:
        real.write_bytes(SENTINEL)
    # Module-level assertions execute during collection, before any fixture.
    (app / "tests" / "test_probe.py").write_text('''\
import os
from pathlib import Path
import reminders, tools, comms_agent
real = Path(reminders.__file__).parent / "reminders.json"
assert Path(reminders.DB_PATH) == Path(os.environ["NOVA_REMINDERS_PATH"])
assert Path(reminders.DB_PATH) != real
assert reminders._reminders == []
def test_per_test_path(tmp_path):
    assert Path(reminders.DB_PATH) == tmp_path / "reminders.json"
    assert reminders._reminders == []
    reminders.add_reminder("isolated", "in 5 minutes")
    assert Path(reminders.DB_PATH).exists()
''', encoding="utf-8")
    env = _environment(tmp_path)
    # Even a caller-supplied production path must be overridden before import.
    env["NOVA_REMINDERS_PATH"] = str(real)
    result = subprocess.run([sys.executable, "-m", "pytest", "-q", "tests/test_probe.py"],
                            cwd=app, env=env, capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr
    assert real.read_bytes() == SENTINEL if seeded else not real.exists()


def test_collection_guard_detects_disabled_override(tmp_path):
    app = _copy_app(tmp_path)
    real = app / "reminders.json"
    real.write_bytes(SENTINEL)
    conftest = app / "tests" / "conftest.py"
    source = conftest.read_text(encoding="utf-8")
    needle = 'os.environ["NOVA_REMINDERS_PATH"] = _collection_reminders'
    assert source.count(needle) == 1
    conftest.write_text(source.replace(needle, "# mutation: no collection override"),
                        encoding="utf-8")
    (app / "tests" / "test_probe.py").write_text('''\
import reminders
assert reminders._reminders == [], "production sentinel leaked into collection"
def test_unused(): pass
''', encoding="utf-8")
    env = _environment(tmp_path)
    env["NOVA_REMINDERS_PATH"] = str(real)
    result = subprocess.run([sys.executable, "-m", "pytest", "-q", "tests/test_probe.py"],
                            cwd=app, env=env, capture_output=True, text=True, timeout=60)
    assert result.returncode != 0
    assert "production sentinel leaked into collection" in result.stdout
    assert real.read_bytes() == SENTINEL


def test_child_inherits_per_test_store(tmp_path):
    app = _copy_app(tmp_path)
    real = app / "reminders.json"
    real.write_bytes(SENTINEL)
    env = _environment(tmp_path)
    assert env["NOVA_REMINDERS_PATH"] == reminders.DB_PATH
    script = ("import os, reminders; "
              "assert reminders.DB_PATH == os.environ['NOVA_REMINDERS_PATH']; "
              "assert reminders._reminders == []; "
              "reminders.add_reminder('child', 'in 5 minutes')")
    result = subprocess.run([sys.executable, "-c", script], cwd=app, env=env,
                            capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr
    assert real.read_bytes() == SENTINEL
    assert json.loads(Path(reminders.DB_PATH).read_text(encoding="utf-8"))[0]["text"] == "child"


def test_production_default_loads_existing_reminders_in_disposable_copy(tmp_path):
    app = _copy_app(tmp_path)
    real = app / "reminders.json"
    real.write_bytes(SENTINEL)
    env = _environment(tmp_path)
    env.pop("NOVA_REMINDERS_PATH", None)
    script = ("import reminders; "
              "assert reminders._reminders[0]['text'] == 'private-sentinel'")
    result = subprocess.run([sys.executable, "-c", script], cwd=app, env=env,
                            capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr
    assert real.read_bytes() == SENTINEL


def test_each_test_starts_with_empty_reminders(tmp_path):
    assert reminders.DB_PATH == str(tmp_path / "reminders.json")
    assert reminders._reminders == []
    reminders.add_reminder("one", "in 5 minutes")
    assert len(reminders._reminders) == 1
