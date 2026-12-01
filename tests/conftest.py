"""Isolate memory before pytest imports application modules during collection."""
import os
import sys
import tempfile
from pathlib import Path

import pytest

# This executes before test modules are collected. The environment variable
# also reaches child Python processes that import memory independently.
_collection_dir = tempfile.TemporaryDirectory(prefix="nova-pytest-collection-")
_original_db_env = os.environ.get("NOVA_MEMORY_DB")
_collection_db = str(Path(_collection_dir.name) / "memory.db")
os.environ["NOVA_MEMORY_DB"] = _collection_db
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
_preexisting_memory = sys.modules.get("memory")
_previous_db_path = getattr(_preexisting_memory, "DB_PATH", None)
import memory  # noqa: E402 -- path and collection database must be set first
# A host embedding pytest may already have imported memory.
memory.DB_PATH = _collection_db
memory.init_db()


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
    _collection_dir.cleanup()
