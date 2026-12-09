import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "skills" / "redhanded" / "scripts"))


def git(repo, *args):
    return subprocess.run(
        ["git", *args], cwd=str(repo), check=True, capture_output=True, text=True
    ).stdout


def write(repo, files):
    for rel, content in files.items():
        p = Path(repo) / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")


def delete(repo, path):
    (Path(repo) / path).unlink()


@pytest.fixture
def make_repo(tmp_path):
    def _make(files):
        repo = tmp_path / "repo"
        repo.mkdir()
        git(repo, "init", "-q")
        git(repo, "config", "user.name", "Test")
        git(repo, "config", "user.email", "test@example.com")
        git(repo, "config", "commit.gpgsign", "false")
        write(repo, files)
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "base")
        return repo

    return _make
