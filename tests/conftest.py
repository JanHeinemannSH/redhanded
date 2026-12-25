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
        p.write_bytes(content.encode("utf-8"))  # the same bytes on Windows, no CRLF


def delete(repo, path):
    (Path(repo) / path).unlink()


@pytest.fixture(autouse=True)
def _no_git_env(monkeypatch):
    """Code under test must not see GIT_* variables (e.g. when run inside a git hook)."""
    for key in list(os.environ):
        if key.startswith("GIT_"):
            monkeypatch.delenv(key)


@pytest.fixture(autouse=os.name == "nt")
def _skip_without_symlink_rights(monkeypatch):
    """Windows lets only administrators and developer mode create symlinks: such a test is skipped there."""
    symlink = os.symlink

    def symlink_or_skip(*args, **kwargs):
        try:
            symlink(*args, **kwargs)
        except OSError as exc:
            if getattr(exc, "winerror", None) == 1314:
                pytest.skip("no right to create symlinks")
            raise

    monkeypatch.setattr(os, "symlink", symlink_or_skip)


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


@pytest.fixture
def fifo_link(tmp_path):
    """`link(repo, rel)` makes `rel` a symlink to a FIFO. Reading the FIFO would block forever;
    teardown opens each FIFO for writing once so that a reader stuck on it (a failing test) ends."""
    fifos = []

    if not hasattr(os, "mkfifo"):
        pytest.skip("no FIFOs on this system")

    def link(repo, rel):
        fifo = tmp_path / "fifo{}".format(len(fifos))
        os.mkfifo(str(fifo))
        fifos.append(fifo)
        target = Path(repo) / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(str(fifo), str(target))

    yield link
    for fifo in fifos:
        try:
            os.close(os.open(str(fifo), os.O_WRONLY | os.O_NONBLOCK))
        except OSError:
            pass


def finishes(func, seconds=10):
    """(True, result) if `func()` returns within `seconds`, else (False, None)."""
    import threading

    box = []
    thread = threading.Thread(target=lambda: box.append(func()), daemon=True)
    thread.start()
    thread.join(seconds)
    return (not thread.is_alive() and bool(box)), (box[0] if box else None)
