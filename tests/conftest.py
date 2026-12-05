"""Isolate persistent stores before pytest collects application modules."""
import os
import sys
import tempfile
from pathlib import Path

import pytest

# This detects unsafe imports but cannot undo data access already performed by
# a plugin. Start pytest in a fresh interpreter with plugin autoload disabled.
_preloaded = sorted(name for name in sys.modules if name in {
    "memory", "reminders", "comms_agent", "identity", "setup_gmail_keyring",
    "tools", "rt_brain", "rt_main", "main", "semantic_memory", "keyring", "voice_id"
} or name.startswith("keyring."))
if _preloaded:
    raise RuntimeError("application modules loaded before test isolation: " +
                       ", ".join(_preloaded) + "; use a fresh interpreter")
if os.environ.get("PYTEST_DISABLE_PLUGIN_AUTOLOAD") != "1":
    raise RuntimeError("pytest plugin autoload must be disabled before startup; "
                       "use python test_support/run_tests.py")

_ROOT = Path(__file__).resolve().parent.parent
_FAKE_KEYRING = _ROOT / "test_support" / "fake_keyring"
_SAFETY_GUARD = _ROOT / "test_support" / "safety_guard"
sys.path.insert(0, str(_SAFETY_GUARD))
import nova_test_safety  # noqa: E402
nova_test_safety.install()
if not (_FAKE_KEYRING / "keyring" / "__init__.py").is_file():
    raise RuntimeError("the test-only keyring package is missing")
sys.path.insert(0, str(_FAKE_KEYRING))
import keyring  # noqa: E402 -- load the test-only package before path changes
if Path(keyring.__file__).resolve() != (_FAKE_KEYRING / "keyring" / "__init__.py").resolve():
    raise RuntimeError("test keyring did not resolve to the bundled double")

# This executes before test modules are collected. The environment variable
# also reaches child Python processes that import memory independently.
_collection_dir = tempfile.TemporaryDirectory(prefix="nova-pytest-collection-")
_home = Path(_collection_dir.name) / "home"
_temp = Path(_collection_dir.name) / "tmp"
_home.mkdir()
_temp.mkdir()
_sandbox_environment = {
    "HOME": str(_home), "USERPROFILE": str(_home),
    "APPDATA": str(_home / "AppData" / "Roaming"),
    "LOCALAPPDATA": str(_home / "AppData" / "Local"),
    "XDG_CONFIG_HOME": str(_home / ".config"),
    "TEMP": str(_temp), "TMP": str(_temp), "TMPDIR": str(_temp),
}
_original_sandbox_environment = {key: os.environ.get(key) for key in _sandbox_environment}
os.environ.update(_sandbox_environment)
_original_tempdir = tempfile.tempdir
tempfile.tempdir = str(_temp)
_original_db_env = os.environ.get("NOVA_MEMORY_DB")
_original_reminders_env = os.environ.get("NOVA_REMINDERS_PATH")
_original_pythonpath = os.environ.get("PYTHONPATH")
_original_network_guard = os.environ.get("NOVA_TEST_NETWORK_GUARD")
os.environ["NOVA_TEST_NETWORK_GUARD"] = "1"
_credential_keys = ("NOVA_GMAIL_ADDRESS", "NOVA_GMAIL_EMAIL", "GMAIL_ADDRESS",
                    "NOVA_GMAIL_APP_PASSWORD", "GMAIL_APP_PASSWORD",
                    "GROQ_API_KEY", "GEMINI_API_KEY", "TELEGRAM_BOT_TOKEN",
                    "TELEGRAM_CHAT_ID")
_original_credentials = {key: os.environ.get(key) for key in _credential_keys}
for _key in _credential_keys:
    os.environ.pop(_key, None)
os.environ["PYTHONPATH"] = os.pathsep.join(
    [str(_SAFETY_GUARD), str(_FAKE_KEYRING)] +
    ([_original_pythonpath] if _original_pythonpath else [])
)
_collection_db = str(Path(_collection_dir.name) / "memory.db")
_collection_reminders = str(Path(_collection_dir.name) / "reminders.json")
_path_env_names = {"NOVA_COMMS_CONFIG_PATH": "comms_config.json",
                   "NOVA_CONTACTS_PATH": "contacts.json",
                   "NOVA_CALENDAR_PATH": "calendar.json",
                   "NOVA_IDENTITY_PATH": "identity.json"}
_original_path_env = {key: os.environ.get(key) for key in _path_env_names}
for _key, _filename in _path_env_names.items():
    os.environ[_key] = str(Path(_collection_dir.name) / _filename)
os.environ["NOVA_MEMORY_DB"] = _collection_db
os.environ["NOVA_REMINDERS_PATH"] = _collection_reminders
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import reminders  # noqa: E402 -- must resolve the collection path on first import
import memory  # noqa: E402 -- path and collection database must be set first

# No comms module code reads these files on import. Redirect them before any
# test module can use the helpers, including during collection.
import comms_agent  # noqa: E402
import identity  # noqa: E402
_original_identity_path = _original_path_env["NOVA_IDENTITY_PATH"] or str(_ROOT / "identity.json")
_original_comms_paths = {
    "CONFIG_PATH": _original_path_env["NOVA_COMMS_CONFIG_PATH"] or str(_ROOT / "comms_config.json"),
    "CONTACTS_PATH": _original_path_env["NOVA_CONTACTS_PATH"] or str(_ROOT / "contacts.json"),
    "CALENDAR_PATH": _original_path_env["NOVA_CALENDAR_PATH"] or str(_ROOT / "calendar.json"),
}
identity.IDENTITY_PATH = str(Path(_collection_dir.name) / "identity.json")
# The voice profile (boss_voice.npy / .pkl / .pkl.migrated) is real user data:
# loading may MIGRATE (write + rename) it, so no test may ever see the real paths.
import voice_id  # noqa: E402
_VOICE_PATH_ATTRS = (("VOICE_DB", "boss_voice.npy"), ("LEGACY_VOICE_DB", "boss_voice.pkl"),
                     ("MIGRATED_VOICE_DB", "boss_voice.pkl.migrated"))
for _name, _filename in _VOICE_PATH_ATTRS:
    setattr(voice_id, _name, str(Path(_collection_dir.name) / _filename))
for _name, _filename in (("CONFIG_PATH", "comms_config.json"),
                         ("CONTACTS_PATH", "contacts.json"),
                         ("CALENDAR_PATH", "calendar.json")):
    setattr(comms_agent, _name, str(Path(_collection_dir.name) / _filename))


@pytest.fixture(autouse=True)
def isolated_keyring():
    import keyring
    if not getattr(keyring, "is_test_double", lambda: False)():
        raise RuntimeError("refusing to run tests with a non-test keyring")
    keyring.reset()
    yield
    keyring.reset()


@pytest.fixture(autouse=True)
def isolated_comms_files(monkeypatch, tmp_path):
    for name, env, filename in (("CONFIG_PATH", "NOVA_COMMS_CONFIG_PATH", "comms_config.json"),
                                ("CONTACTS_PATH", "NOVA_CONTACTS_PATH", "contacts.json"),
                                ("CALENDAR_PATH", "NOVA_CALENDAR_PATH", "calendar.json")):
        path = str(tmp_path / filename)
        monkeypatch.setenv(env, path)
        monkeypatch.setattr(comms_agent, name, path)


@pytest.fixture(autouse=True)
def isolated_voice_profile(monkeypatch, tmp_path):
    for name, filename in _VOICE_PATH_ATTRS:
        monkeypatch.setattr(voice_id, name, str(tmp_path / filename))
    monkeypatch.setattr(voice_id, "_legacy_cache", None)


@pytest.fixture(autouse=True)
def isolated_identity(monkeypatch, tmp_path):
    path = str(tmp_path / "identity.json")
    monkeypatch.setenv("NOVA_IDENTITY_PATH", path)
    monkeypatch.setattr(identity, "IDENTITY_PATH", path)


@pytest.fixture(autouse=True)
def isolated_reminders(monkeypatch, tmp_path):
    path = str(tmp_path / "reminders.json")
    monkeypatch.setenv("NOVA_REMINDERS_PATH", path)
    monkeypatch.setattr(reminders, "DB_PATH", path)
    monkeypatch.setattr(reminders, "_reminders", [])
    monkeypatch.setattr(reminders, "_load_failed", False, raising=False)
    monkeypatch.setattr(reminders, "_bad_seen", set(), raising=False)


@pytest.fixture(autouse=True)
def isolated_lists(monkeypatch, tmp_path):
    try:
        import lists
    except ImportError:          # copied-conftest collection probes have no lists.py
        return
    folder = tmp_path / "nova_lists"
    folder.mkdir(exist_ok=True)
    path = str(folder / "lists.json")
    monkeypatch.setenv("NOVA_LISTS_PATH", path)
    monkeypatch.setattr(lists, "DB_PATH", path)


@pytest.fixture(autouse=True)
def isolated_trackers(monkeypatch, tmp_path):
    """Expenses/habits/birthdays, voice settings and fun state never touch
    Boss's real files or leak between tests."""
    folder = tmp_path / "nova_trackers"
    folder.mkdir(exist_ok=True)
    try:
        import trackers
        monkeypatch.setattr(trackers, "DB_PATH", str(folder / "trackers.json"))
    except ImportError:
        pass
    try:
        import pc_tools
        monkeypatch.setattr(pc_tools, "SETTINGS_PATH", str(folder / "nova_settings.json"))
    except ImportError:
        pass
    try:
        import fun_skills
        monkeypatch.setattr(fun_skills, "_bags", {})
        monkeypatch.setattr(fun_skills, "_riddle", {"current": None})
    except ImportError:
        pass
    try:
        import life_skills
        monkeypatch.setattr(life_skills, "_focus", {"end": None})
    except ImportError:
        pass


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
    memory.DB_PATH = _original_db_env or str(
        Path(memory.__file__).resolve().parent / "nova_memory.db"
    )
    if _original_reminders_env is None:
        os.environ.pop("NOVA_REMINDERS_PATH", None)
    else:
        os.environ["NOVA_REMINDERS_PATH"] = _original_reminders_env
    reminders.DB_PATH = _original_reminders_env or str(
        Path(reminders.__file__).resolve().parent / "reminders.json"
    )
    for name, path in _original_comms_paths.items():
        setattr(comms_agent, name, path)
    identity.IDENTITY_PATH = _original_identity_path
    for key, value in _original_path_env.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value
    for key, value in _original_credentials.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value
    if _original_pythonpath is None:
        os.environ.pop("PYTHONPATH", None)
    else:
        os.environ["PYTHONPATH"] = _original_pythonpath
    if _original_network_guard is None:
        os.environ.pop("NOVA_TEST_NETWORK_GUARD", None)
    else:
        os.environ["NOVA_TEST_NETWORK_GUARD"] = _original_network_guard
    nova_test_safety.restore()
    for key, value in _original_sandbox_environment.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value
    tempfile.tempdir = _original_tempdir
    _collection_dir.cleanup()
