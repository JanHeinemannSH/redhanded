import subprocess


def test_make_repo_creates_commit(make_repo):
    repo = make_repo({"a.py": "x = 1\n"})
    assert subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo).returncode == 0
