"""Start pytest in a fresh interpreter without third-party plugin autoload.

Run ONLY inside a disposable, offline VM with no host data or desktop access.
This launcher is not an OS sandbox. It loads pytest's built-in plugins only.
"""
import os
from pathlib import Path
import subprocess
import sys


def main():
    root = Path(__file__).resolve().parent.parent
    env = os.environ.copy()
    env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    # Do not allow the caller to request additional pytest plugins or alter
    # selection via the environment. Explicit CLI arguments remain supported.
    env.pop("PYTEST_PLUGINS", None)
    env.pop("PYTEST_ADDOPTS", None)
    return subprocess.call([sys.executable, "-m", "pytest", *sys.argv[1:]],
                           cwd=root, env=env)


if __name__ == "__main__":
    raise SystemExit(main())
