"""The plugin's launcher: hooks and the MCP server must start on systems without a `python3` command."""
import json
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import clean_env, write

ROOT = Path(__file__).resolve().parent.parent
LAUNCHER = ROOT / "skills" / "redhanded" / "scripts" / "run.sh"


def _sh():
    """The shell Claude Code runs hooks with: `sh`, on Windows the one of Git for Windows (never WSL's bash)."""
    if os.name != "nt":
        return shutil.which("sh")
    git = Path(shutil.which("git")).resolve()
    return next(str(p / "bin" / "sh.exe") for p in git.parents if (p / "bin" / "sh.exe").is_file())


def _tools(folder, **scripts):
    """A PATH folder with git and the given commands (name -> shell script) and no Python."""
    folder.mkdir()
    if os.name != "nt":
        for tool in ("git", "sh", "cat"):
            os.symlink(shutil.which(tool), str(folder / tool))
    for name, body in scripts.items():
        target = folder / name
        target.write_bytes(("#!/bin/sh\n" + body + "\n").encode("utf-8"))
        target.chmod(0o755)
    return folder


def _real_python():
    return 'exec {} "$@"'.format(shlex.quote(Path(sys.executable).as_posix()))


NO_PYTHON = "echo 'Python was not found' >&2; exit 49"  # what the Microsoft Store stub does


def _env(tools):
    env = clean_env()
    if os.name == "nt":
        # sh.exe puts its own folders in front of PATH; a stub for every name keeps the real ones out
        git_dir = str(Path(shutil.which("git")).parent)
        env["PATH"] = os.pathsep.join([str(tools), git_dir])
    else:
        env["PATH"] = str(tools)
    env["CLAUDE_PLUGIN_ROOT"] = ROOT.as_posix()
    return env


def _hook_command(event):
    hooks = json.loads((ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))["hooks"]
    return hooks[event][0]["hooks"][0]["command"]


def _run_hook(event, repo, tools, stdin="{}"):
    return subprocess.run([_sh(), "-c", _hook_command(event)], cwd=str(repo), env=_env(tools), input=stdin,
                          capture_output=True, encoding="utf-8", timeout=60)


@pytest.fixture
def skip_repo(make_repo):
    repo = make_repo({"tests/test_a.py": "def test_a():\n    assert f() == 1\n"})
    write(repo, {"tests/test_a.py": "import pytest\n\n\n@pytest.mark.skip\ndef test_a():\n    assert f() == 1\n"})
    return repo


@pytest.mark.parametrize("name", ["python3", "python", "py"])
def test_stop_hook_blocks_with_whatever_python_command_there_is(tmp_path, skip_repo, name):
    stubs = {n: NO_PYTHON for n in ("python3", "python", "py")}
    stubs[name] = '[ "$1" = -3 ] && shift\n' + _real_python()
    done = _run_hook("Stop", skip_repo, _tools(tmp_path / "bin", **stubs))
    assert done.returncode == 0, done.stderr
    answer = json.loads(done.stdout)
    assert answer["decision"] == "block" and "py-test-skipped" in answer["reason"]


def test_an_old_python_is_passed_over(tmp_path, skip_repo):
    tools = _tools(tmp_path / "bin", python3="exit 1", python=_real_python(), py=NO_PYTHON)
    assert json.loads(_run_hook("Stop", skip_repo, tools).stdout)["decision"] == "block"


def test_without_any_python_the_stop_hook_blocks_once_and_says_why(tmp_path, skip_repo):
    tools = _tools(tmp_path / "bin", python3=NO_PYTHON, python=NO_PYTHON, py=NO_PYTHON)
    first = json.loads(_run_hook("Stop", skip_repo, tools, '{"stop_hook_active": false}').stdout)
    assert first["decision"] == "block" and "Python 3.9" in first["reason"]
    second = json.loads(_run_hook("Stop", skip_repo, tools, '{"stop_hook_active":true}').stdout)
    assert "decision" not in second and "Python 3.9" in second["systemMessage"]
    start = json.loads(_run_hook("SessionStart", skip_repo, tools).stdout)
    assert "decision" not in start and "Python 3.9" in start["systemMessage"]


def test_without_any_python_the_hooks_stay_silent_outside_a_repository(tmp_path):
    tools = _tools(tmp_path / "bin", python3=NO_PYTHON, python=NO_PYTHON, py=NO_PYTHON)
    empty = tmp_path / "empty"
    empty.mkdir()
    for event in ("Stop", "SessionStart"):
        assert json.loads(_run_hook(event, empty, tools).stdout) == {}


@pytest.mark.parametrize("name", ["python3", "python"])
def test_mcp_server_starts_with_whatever_python_command_there_is(tmp_path, make_repo, name):
    """Started like Claude Code does: the executable directly, without a shell."""
    server = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))["mcpServers"]["redhanded"]
    stubs = {n: NO_PYTHON for n in ("python3", "python", "py")}
    stubs[name] = _real_python()
    env = _env(_tools(tmp_path / "bin", **stubs))
    repo = make_repo({"a.txt": "a\n"})
    env["CLAUDE_PROJECT_DIR"] = str(repo)

    def expand(text):
        return text.replace("${CLAUDE_PLUGIN_ROOT}", ROOT.as_posix())

    env.update({key: expand(value) for key, value in server.get("env", {}).items()})
    command = shutil.which(server["command"], path=env["PATH"])
    ask = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    done = subprocess.run([command] + [expand(a) for a in server["args"]], cwd=str(repo), env=env,
                          input=json.dumps(ask) + "\n", capture_output=True, encoding="utf-8", timeout=60)
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout)["result"]["tools"][0]["name"] == "decide"


def test_launcher_has_unix_line_endings():
    assert b"\r" not in LAUNCHER.read_bytes()
