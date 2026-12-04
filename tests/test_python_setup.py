"""Setup fixes from Boss's Windows test (Dec 2026).

- `pip install -r requirements.txt` failed on Python 3.14 (no
  rapidocr-onnxruntime build); README said "Python 3.10 or newer".
- nova_startup.bat (Desktop "NOVA Start") ran the system `python`, not the
  folder's .venv where the packages are, so NOVA died in a minimised window.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _read(name):
    return (ROOT / name).read_text(encoding="utf-8")


def _code_lines(text):
    return [l.strip() for l in text.splitlines()
            if l.strip() and not l.strip().lower().startswith("rem")]


def test_startup_uses_the_folders_venv_python():
    lines = _code_lines(_read("nova_startup.bat"))
    start = [l for l in lines if l.lower().startswith("start ")]
    assert len(start) == 1, start
    assert '""%~dp0.venv\\Scripts\\python.exe" "%~dp0main.py" --continuous"' in start[0]
    assert not re.search(r'cmd /c "python\b', start[0], re.I)


def test_startup_without_venv_explains_instead_of_using_system_python():
    text = _read("nova_startup.bat")
    lines = _code_lines(text)
    check = [l for l in lines if l.lower().startswith("if not exist")]
    assert check == ['if not exist "%~dp0.venv\\Scripts\\python.exe" goto :no_venv']
    # The check comes before the start line, and the error path never starts NOVA.
    assert lines.index(check[0]) < next(i for i, l in enumerate(lines) if l.lower().startswith("start "))
    tail = text.split("\n:no_venv", 1)[1]
    assert "py -3.12 -m venv .venv" in tail
    assert "pip install -r requirements.txt" in tail
    assert not [l for l in _code_lines(tail) if l.lower().startswith("start ")]
    assert "exit /b 1" in tail


def test_readme_and_requirements_state_supported_python():
    readme = _read("README.md")
    assert "Python 3.10 or newer" not in readme
    assert "Python 3.11 or 3.12" in readme and "py -3.12 -m venv .venv" in readme
    req = _read("requirements.txt")
    assert "3.10+" not in req and "3.11 or 3.12" in req
    assert "rapidocr-onnxruntime" in req


def test_main_warns_about_unsupported_python_before_heavy_imports():
    src = _read("main.py")
    warn = src.index("sys.version_info >= (3, 13)")
    assert warn < src.index("import agent_state") < src.index("from brain import ask_nova")
