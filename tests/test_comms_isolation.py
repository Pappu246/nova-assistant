"""Protect local comms files and the OS credential store in a fresh pytest."""
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.parametrize("seeded", [True, False])
def test_collection_uses_fake_keyring_and_comms_paths(tmp_path, seeded):
    app = tmp_path / "app"
    (app / "tests").mkdir(parents=True)
    for name in ("comms_agent.py", "memory.py", "reminders.py", "identity.py", "voice_id.py"):
        shutil.copyfile(ROOT / name, app / name)
    shutil.copyfile(ROOT / "tests" / "conftest.py", app / "tests" / "conftest.py")
    shutil.copytree(ROOT / "test_support" / "fake_keyring" / "keyring",
                    app / "test_support" / "fake_keyring" / "keyring",
                    ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(ROOT / "test_support" / "safety_guard", app / "test_support" / "safety_guard",
                    ignore=shutil.ignore_patterns("__pycache__"))
    files = {name: app / name for name in ("comms_config.json", "contacts.json", "calendar.json", "identity.json")}
    sentinel = b'{"sentinel":"private", "verified_name":"private-person"}'
    if seeded:
        for path in files.values():
            path.write_bytes(sentinel)
    # Stand-in for an installed OS-backed package: any import leaves a marker.
    installed = tmp_path / "installed" / "keyring"
    installed.mkdir(parents=True)
    marker = tmp_path / "real-keyring-used"
    (installed / "__init__.py").write_text(
        "import os\nfrom pathlib import Path\n"
        "Path(os.environ['TEST_KEYRING_MARKER']).write_text('unsafe')\n",
        encoding="utf-8")
    (app / "tests" / "test_probe.py").write_text('''\
import os
from pathlib import Path
import comms_agent, identity, keyring
root = Path(comms_agent.__file__).parent
assert keyring.is_test_double()
assert Path(identity.IDENTITY_PATH).parent != root
assert identity.get_name() == "Boss"
for name in ("CONFIG_PATH", "CONTACTS_PATH", "CALENDAR_PATH"):
    assert Path(getattr(comms_agent, name)).parent != root
assert not any(os.environ.get(k) for k in comms_agent.ENV_EMAIL_KEYS + comms_agent.ENV_PASSWORD_KEYS)
assert not any(os.environ.get(k) for k in ("GROQ_API_KEY", "GEMINI_API_KEY", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"))
home = Path(os.environ["HOME"])
assert home == Path(os.environ["USERPROFILE"])
assert all(Path(os.environ[k]).is_relative_to(home) for k in ("APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME"))
assert Path(os.environ["TMP"]) == Path(os.environ["TEMP"]) == Path(os.environ["TMPDIR"])
assert comms_agent.get_email_credentials() == ("", "", "missing")
def test_operations(tmp_path):
    assert Path(comms_agent.CONFIG_PATH).parent == tmp_path
    assert Path(identity.IDENTITY_PATH).parent == tmp_path
    assert identity.get_name() == "Boss"
    identity.set_name("Synthetic")
    keyring.set_password("test", "account", "synthetic")
    assert keyring.get_password("test", "account") == "synthetic"
    comms_agent.save_contact({"name": "Example", "phone": "1234567890"})
    assert Path(comms_agent.CONTACTS_PATH).exists()
''', encoding="utf-8")
    env = os.environ.copy()
    env.update(HOME=str(tmp_path), USERPROFILE=str(tmp_path),
               PYTHONPATH=str(installed.parent), PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
               TEST_KEYRING_MARKER=str(marker), NOVA_GMAIL_ADDRESS="private@example.invalid",
               NOVA_GMAIL_APP_PASSWORD="synthetic-secret", GROQ_API_KEY="synthetic-groq",
               GEMINI_API_KEY="synthetic-gemini", TELEGRAM_BOT_TOKEN="synthetic-bot",
               TELEGRAM_CHAT_ID="synthetic-chat")
    result = subprocess.run([sys.executable, "-m", "pytest", "-q", "tests/test_probe.py"],
                            cwd=app, env=env, text=True, capture_output=True, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr
    assert not marker.exists()
    for path in files.values():
        assert path.read_bytes() == sentinel if seeded else not path.exists()
