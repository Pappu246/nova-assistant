"""Isolate persistent stores before pytest collects application modules."""
import os
import sys
import tempfile
from pathlib import Path

import pytest

# This executes before test modules are collected. The environment variable
# also reaches child Python processes that import memory independently.
_collection_dir = tempfile.TemporaryDirectory(prefix="nova-pytest-collection-")
_original_db_env = os.environ.get("NOVA_MEMORY_DB")
_original_reminders_env = os.environ.get("NOVA_REMINDERS_PATH")
_collection_db = str(Path(_collection_dir.name) / "memory.db")
_collection_reminders = str(Path(_collection_dir.name) / "reminders.json")
os.environ["NOVA_MEMORY_DB"] = _collection_db
os.environ["NOVA_REMINDERS_PATH"] = _collection_reminders
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
if "reminders" in sys.modules:
    raise RuntimeError("reminders was imported before pytest data isolation; "
                       "run tests in a fresh Python process")
import reminders  # noqa: E402 -- must resolve the collection path on first import
_preexisting_memory = sys.modules.get("memory")
_previous_db_path = getattr(_preexisting_memory, "DB_PATH", None)
import memory  # noqa: E402 -- path and collection database must be set first
# A host embedding pytest may already have imported memory.
memory.DB_PATH = _collection_db
memory.init_db()


@pytest.fixture(autouse=True)
def isolated_reminders(monkeypatch, tmp_path):
    path = str(tmp_path / "reminders.json")
    monkeypatch.setenv("NOVA_REMINDERS_PATH", path)
    monkeypatch.setattr(reminders, "DB_PATH", path)
    monkeypatch.setattr(reminders, "_reminders", [])


@pytest.fixture(autouse=True)
def isolated_memory(monkeypatch, tmp_path):
    path = str(tmp_path / "nova_memory.db")
    monkeypatch.setenv("NOVA_MEMORY_DB", path)
    monkeypatch.setattr(memory, "DB_PATH", path)
    memory.init_db()


def pytest_unconfigure(config):
    if _original_db_env is None:
        os.environ.pop("NOVA_MEMORY_DB", None)
    else:
        os.environ["NOVA_MEMORY_DB"] = _original_db_env
    memory.DB_PATH = _previous_db_path or _original_db_env or str(
        Path(memory.__file__).resolve().parent / "nova_memory.db"
    )
    if _original_reminders_env is None:
        os.environ.pop("NOVA_REMINDERS_PATH", None)
    else:
        os.environ["NOVA_REMINDERS_PATH"] = _original_reminders_env
    reminders.DB_PATH = _original_reminders_env or str(
        Path(reminders.__file__).resolve().parent / "reminders.json"
    )
    _collection_dir.cleanup()
