"""Regression checks for collection and per-test memory isolation."""
import os
from contextlib import closing
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

import memory
import pytest


@pytest.mark.parametrize("run", [1, 2])
def test_each_test_starts_with_an_empty_memory(run, tmp_path):
    assert memory.DB_PATH == str(tmp_path / "nova_memory.db")
    assert memory.recent_conversations() == []
    memory.log_conversation("isolated", str(run))
    assert len(memory.recent_conversations()) == 1


def test_connection_closes_after_commit_and_rolls_back_on_error():
    with memory._conn() as connection:
        connection.execute("INSERT INTO notes(content, created_at) VALUES ('kept', 'now')")
    with pytest.raises(sqlite3.ProgrammingError):
        connection.execute("SELECT 1")
    with pytest.raises(ValueError):
        with memory._conn() as connection:
            connection.execute("INSERT INTO notes(content, created_at) VALUES ('rolled back', 'now')")
            raise ValueError("rollback")
    with pytest.raises(sqlite3.ProgrammingError):
        connection.execute("SELECT 1")
    with memory._conn() as connection:
        assert [row[0] for row in connection.execute("SELECT content FROM notes")] == ["kept"]


def test_subprocess_imports_do_not_touch_default_database(tmp_path):
    source = Path(__file__).resolve().parent.parent
    copy = tmp_path / "copy"
    copy.mkdir()
    for name in ("memory.py", "tools.py", "app_control.py", "vision_control.py", "reminders.py"):
        shutil.copyfile(source / name, copy / name)
    real_db = copy / "nova_memory.db"
    with closing(sqlite3.connect(real_db)) as db, db:
        db.execute("CREATE TABLE sentinel (value TEXT)")
        db.execute("INSERT INTO sentinel VALUES ('unchanged')")
    before = real_db.read_bytes()
    env = os.environ.copy()
    env["NOVA_MEMORY_DB"] = str(tmp_path / "child.db")
    env["HOME"] = env["USERPROFILE"] = str(tmp_path)
    subprocess.run([sys.executable, "-c", "import tools, memory; memory.log_conversation('x', 'y')"],
                   cwd=copy, env=env, check=True, capture_output=True, text=True)
    assert real_db.read_bytes() == before
    with closing(sqlite3.connect(tmp_path / "child.db")) as db:
        assert db.execute("SELECT count(*) FROM conversations").fetchone()[0] == 1
