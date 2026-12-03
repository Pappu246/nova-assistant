"""Startup and child-path regressions using only disposable copies."""
import os
from contextlib import closing
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import types

import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.parametrize("module", ["memory", "reminders", "comms_agent", "identity", "keyring", "tools"])
def test_preloaded_application_module_fails_closed(tmp_path, module):
    # A synthetic preloaded module is sufficient; do not import the real one
    # before isolation and thereby touch even a disposable default database.
    script = '''
import sys, types, pytest
sys.modules[sys.argv[1]] = types.ModuleType(sys.argv[1])
raise SystemExit(pytest.main([sys.argv[2], '--collect-only', '-q']))
'''
    env = os.environ.copy()
    env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    result = subprocess.run([sys.executable, "-c", script, module, str(ROOT / "tests" / "test_identity.py")],
                            cwd=tmp_path, env=env, capture_output=True, text=True, timeout=60)
    assert result.returncode != 0
    assert "application modules loaded before test isolation" in result.stderr
    assert module in result.stderr


def test_actual_preloaded_memory_fails_before_collection(tmp_path):
    env = os.environ.copy()
    env["NOVA_MEMORY_DB"] = str(tmp_path / "preloaded.db")
    script = '''
import memory, pytest, sys
raise SystemExit(pytest.main([sys.argv[1], '--collect-only', '-q']))
'''
    result = subprocess.run([sys.executable, "-c", script, str(ROOT / "tests" / "test_identity.py")],
                            cwd=ROOT, env=env, capture_output=True, text=True, timeout=60)
    assert result.returncode != 0
    assert "application modules loaded before test isolation" in result.stderr
    assert "memory" in result.stderr
    assert (tmp_path / "preloaded.db").is_file()


@pytest.mark.parametrize("seeded", [True, False])
def test_fresh_child_cannot_access_default_stores(tmp_path, seeded):
    app = tmp_path / "copy"
    app.mkdir()
    for name in ("memory.py", "reminders.py", "identity.py", "comms_agent.py"):
        shutil.copyfile(ROOT / name, app / name)
    names = ("comms_config.json", "contacts.json", "calendar.json", "identity.json", "reminders.json")
    marker = b'{"verified_name":"private-sentinel","sentinel":"private"}'
    if seeded:
        for name in names:
            (app / name).write_bytes(marker)
        with closing(sqlite3.connect(app / "nova_memory.db")) as db, db:
            db.execute("CREATE TABLE sentinel (value TEXT)")
            db.execute("INSERT INTO sentinel VALUES ('private')")
    before = {name: (app / name).read_bytes() if (app / name).exists() else None
              for name in (*names, "nova_memory.db")}
    script = '''
import os
from pathlib import Path
import memory, reminders, comms_agent, identity
for attr, env in ((memory.DB_PATH, 'NOVA_MEMORY_DB'), (reminders.DB_PATH, 'NOVA_REMINDERS_PATH'),
                  (comms_agent.CONFIG_PATH, 'NOVA_COMMS_CONFIG_PATH'), (comms_agent.CONTACTS_PATH, 'NOVA_CONTACTS_PATH'),
                  (comms_agent.CALENDAR_PATH, 'NOVA_CALENDAR_PATH'), (identity.IDENTITY_PATH, 'NOVA_IDENTITY_PATH')):
    assert Path(attr) == Path(os.environ[env])
assert identity.get_name() == 'Boss'
assert reminders._reminders == []
assert comms_agent._load_json(comms_agent.CONFIG_PATH) == {}
assert comms_agent._load_json(comms_agent.CONTACTS_PATH) == {}
assert comms_agent._load_json(comms_agent.CALENDAR_PATH, [], expect=list) == []
memory.log_conversation('synthetic', 'synthetic')
reminders.add_reminder('synthetic', 'in 5 minutes')
identity.set_name('Synthetic')
comms_agent._save_json(comms_agent.CONFIG_PATH, {'gmail':'synthetic@example.invalid'})
comms_agent._save_json(comms_agent.CONTACTS_PATH, {'synthetic':'123'})
comms_agent._save_json(comms_agent.CALENDAR_PATH, [])
'''
    result = subprocess.run([sys.executable, "-c", script], cwd=app, env=os.environ.copy(),
                            capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr
    for name, original in before.items():
        path = app / name
        assert (path.read_bytes() if path.exists() else None) == original
    for key in ("NOVA_MEMORY_DB", "NOVA_REMINDERS_PATH", "NOVA_IDENTITY_PATH",
                "NOVA_COMMS_CONFIG_PATH", "NOVA_CONTACTS_PATH", "NOVA_CALENDAR_PATH"):
        assert Path(os.environ[key]).is_file()


@pytest.mark.parametrize("module,environment,attribute", [
    ("memory", "NOVA_MEMORY_DB", "DB_PATH"),
    ("reminders", "NOVA_REMINDERS_PATH", "DB_PATH"),
    ("identity", "NOVA_IDENTITY_PATH", "IDENTITY_PATH"),
    ("comms_agent", "NOVA_COMMS_CONFIG_PATH", "CONFIG_PATH"),
    ("comms_agent", "NOVA_CONTACTS_PATH", "CONTACTS_PATH"),
    ("comms_agent", "NOVA_CALENDAR_PATH", "CALENDAR_PATH"),
])
def test_child_path_guard_detects_disabled_override(tmp_path, module, environment, attribute):
    source = (ROOT / (module + ".py")).read_text(encoding="utf-8")
    needle = 'os.environ.get("' + environment + '") or '
    assert source.count(needle) == 1
    (tmp_path / (module + ".py")).write_text(source.replace(needle, "", 1), encoding="utf-8")
    script = '''
import importlib, os, pathlib, sys
m = importlib.import_module(sys.argv[1])
assert pathlib.Path(getattr(m, sys.argv[3])) == pathlib.Path(os.environ[sys.argv[2]])
'''
    env = os.environ.copy()
    env[environment] = str(tmp_path / "isolated" / "guarded")
    (tmp_path / "isolated").mkdir()
    result = subprocess.run([sys.executable, "-c", script, module, environment, attribute],
                            cwd=tmp_path, env=env, capture_output=True, text=True, timeout=60)
    assert result.returncode != 0
    assert "AssertionError" in result.stderr
