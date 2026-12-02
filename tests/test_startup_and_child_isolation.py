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
