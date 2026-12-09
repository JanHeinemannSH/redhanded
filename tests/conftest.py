import itertools
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "skills" / "redhanded" / "scripts"))


def clean_env():
    """Environment without any GIT_* variable (tests must work inside a git hook)."""
    return {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}


def git(repo, *args):
    return subprocess.run(
        ["git", *args],
        cwd=str(repo),
        check=True,
        capture_output=True,
        text=True,
        env=clean_env(),
    ).stdout


def write(repo, files):
    for rel, content in files.items():
        p = Path(repo) / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")


def delete(repo, path):
    (Path(repo) / path).unlink()


@pytest.fixture(autouse=True)
def _no_git_env(monkeypatch):
    """Code under test must not see GIT_* variables (e.g. when run inside a git hook)."""
    for key in list(os.environ):
        if key.startswith("GIT_"):
            monkeypatch.delenv(key)


@pytest.fixture
def make_repo(tmp_path):
    counter = itertools.count()

    def _make(files):
        repo = tmp_path / "repo{}".format(next(counter))
        repo.mkdir()
        git(repo, "init", "-q", "-b", "main")
        git(repo, "config", "user.name", "Test")
        git(repo, "config", "user.email", "test@example.com")
        git(repo, "config", "commit.gpgsign", "false")
        write(repo, files)
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "base")
        return repo

    return _make
