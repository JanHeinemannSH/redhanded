"""Output is UTF-8 whatever the console's code page is (Windows pipes default to cp1252)."""
import json
import subprocess
import sys
from pathlib import Path

from conftest import clean_env, write

RUN_PY = Path(__file__).resolve().parent.parent / "skills" / "redhanded" / "scripts" / "run.py"
TEST = "def test_kelvin():\n    assert f('a → b') == 1\n"


def _run(repo, *args, stdin=""):
    env = dict(clean_env(), PYTHONIOENCODING="cp1252", PYTHONUTF8="0")
    return subprocess.run([sys.executable, str(RUN_PY), *args], cwd=str(repo), env=env,
                          input=stdin.encode("utf-8"), capture_output=True, timeout=60)


def test_a_finding_with_a_character_outside_the_code_page_is_printed(make_repo):
    repo = make_repo({"tests/test_a.py": TEST})
    write(repo, {"tests/test_a.py": "def test_kelvin():\n    assert 'a → b' == 'a → b'\n"})
    done = _run(repo, "check")
    assert done.returncode == 1, done.stderr
    assert "a → b" in done.stdout.decode("utf-8")


def test_an_error_message_with_such_a_character_is_printed(make_repo):
    repo = make_repo({"tests/test_a.py": TEST})
    done = _run(repo, "check", "--base", "→")
    assert done.returncode == 2 and "unknown base ref '→'" in done.stderr.decode("utf-8")


def test_hook_input_is_read_as_utf8(make_repo):
    repo = make_repo({"tests/test_a.py": TEST})
    write(repo, {"tests/test_a.py": ""})
    # the last byte of "Ý" (c3 9d) is undefined in cp1252, so reading it there would lose the whole input
    done = _run(repo, "check", "--hook", "claude", stdin='{"cwd": "Ý", "stop_hook_active": true}')
    answer = json.loads(done.stdout.decode("utf-8"))
    assert "decision" not in answer and "BLOCKED" in answer["systemMessage"]
