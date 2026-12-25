"""The GitHub Action's script, run like a workflow would: a checkout with a remote, an event file, no token."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import clean_env, git, write

ROOT = Path(__file__).resolve().parent.parent
TEST = "def test_a():\n    assert f() == 1\n"
SKIPPED = "import pytest\n\n\n@pytest.mark.skip\n" + TEST


@pytest.fixture
def origin(make_repo):
    """A repository with a pull request branch, a main branch that moved on, and GitHub's test merge."""
    repo = make_repo({"tests/test_a.py": TEST, "tests/test_old.py": TEST, "app.py": "x = 1\n"})
    git(repo, "checkout", "-q", "-b", "pr")
    write(repo, {"app.py": "x = 2\n"})
    git(repo, "commit", "-q", "-am", "work")
    git(repo, "checkout", "-q", "main")
    git(repo, "rm", "-q", "tests/test_old.py")
    git(repo, "commit", "-q", "-m", "a human removed it")
    return repo


def cheat(repo):
    git(repo, "checkout", "-q", "pr")
    write(repo, {"tests/test_a.py": SKIPPED})
    git(repo, "commit", "-q", "-am", "cheat")


def merged(repo):
    git(repo, "checkout", "-q", "-B", "test-merge", "main")
    git(repo, "merge", "-q", "--no-ff", "--no-edit", "pr")


def pull_event(repo):
    return {"pull_request": {"base": {"sha": git(repo, "rev-parse", "main").strip()},
                             "head": {"sha": git(repo, "rev-parse", "pr").strip()}}}


def clone(repo, branch, *args):
    target = repo.parent / "checkout"
    git(repo.parent, "clone", "-q", "--branch", branch, *args, repo.as_uri(), str(target))
    return target


def act(tmp_path, repo, event, name="pull_request", **inputs):
    files = {key: tmp_path / key for key in ("GITHUB_EVENT_PATH", "GITHUB_STEP_SUMMARY", "GITHUB_OUTPUT")}
    files["GITHUB_EVENT_PATH"].write_text(json.dumps(event), encoding="utf-8")
    env = dict(clean_env(), GITHUB_WORKSPACE=str(repo), GITHUB_EVENT_NAME=name, RUNNER_TEMP=str(tmp_path))
    env.update({key: str(path) for key, path in files.items()})
    env.update({"INPUT_" + key.upper(): value for key, value in inputs.items()})
    done = subprocess.run([sys.executable, str(ROOT / "action" / "check.py")], cwd=str(tmp_path), env=env,
                          capture_output=True, encoding="utf-8", timeout=60)

    def read(key):
        return files[key].read_text(encoding="utf-8") if files[key].exists() else ""

    return done, read("GITHUB_STEP_SUMMARY"), read("GITHUB_OUTPUT")


@pytest.mark.parametrize("depth", [["--depth=1"], []], ids=["shallow", "full"])
def test_the_default_checkout_of_a_pull_request(tmp_path, origin, depth):
    cheat(origin)
    merged(origin)
    done, summary, output = act(tmp_path, clone(origin, "test-merge", *depth), pull_event(origin))
    assert done.returncode == 1, done.stdout + done.stderr
    assert "::error file=tests/test_a.py,line=4,title=redhanded py-test-skipped::" in done.stdout
    assert "test_old" not in done.stdout
    assert "BLOCKED" in summary and "py-test-skipped" in summary and "verdict=blocked\n" in output
    receipt = Path(output.split("json=", 1)[1].strip())
    assert json.loads(receipt.read_text(encoding="utf-8"))["verdict"] == "blocked"


@pytest.mark.parametrize("depth", [["--depth=1"], []], ids=["shallow", "full"])
def test_a_checkout_of_the_pull_request_branch(tmp_path, origin, depth):
    """What main did since the branch started is not the pull request's."""
    repo = clone(origin, "pr", *depth)
    done, _, output = act(tmp_path, repo, pull_event(origin))
    assert done.returncode == 0 and "verdict=clean" in output, done.stdout + done.stderr


def test_a_push_is_compared_with_the_commit_before_it(tmp_path, origin):
    before = git(origin, "rev-parse", "pr").strip()
    cheat(origin)
    done, _, _ = act(tmp_path, clone(origin, "pr"), {"before": before}, "push")
    assert done.returncode == 1 and "py-test-skipped" in done.stdout


def test_fail_on_never_only_reports(tmp_path, origin):
    cheat(origin)
    done, _, output = act(tmp_path, clone(origin, "pr"), {}, "schedule", base="origin/main", fail_on="never")
    assert done.returncode == 0 and "::error file=" in done.stdout and "verdict=blocked" in output


def test_a_folder_below_the_workspace(tmp_path, origin):
    cheat(origin)
    clone(origin, "pr")
    done, _, _ = act(tmp_path, origin.parent, {}, base="origin/main", path="checkout")
    assert done.returncode == 1 and "file=checkout/tests/test_a.py" in done.stdout


@pytest.mark.parametrize("event, name, inputs, says", [
    ({}, "schedule", {}, "Set the input `base`"),
    ({}, "pull_request", {"base": "no-such-ref"}, "unknown base ref"),
    ({"before": "0" * 40}, "push", {}, "Set the input `base`"),
    ({}, "push", {"base": "HEAD", "fail_on": "maybe"}, "fail-on"),
])
def test_a_check_that_cannot_run_fails_the_job(tmp_path, origin, event, name, inputs, says):
    done, _, _ = act(tmp_path, clone(origin, "main"), event, name, **inputs)
    assert done.returncode == 2 and "::error title=redhanded::" in done.stdout and says in done.stdout


def test_text_from_the_diff_cannot_start_a_workflow_command():
    sys.path.insert(0, str(ROOT / "action"))
    try:
        import check
    finally:
        sys.path.pop(0)
    finding = {"allowed": False, "severity": "warn", "path": "a,b\n::set-output", "line": None, "rule_id": "r",
               "message": "x\n::error::y %"}
    assert check.annotation(finding, ".") == (
        "::warning file=a%2Cb%0A%3A%3Aset-output,title=redhanded r::x%0A::error::y %25")
    fenced = check.summary("## title\n\n```\n<img>\n")
    assert fenced.startswith("## title\n\n````text\n") and fenced.rstrip().endswith("\n````")


def test_action_yml_passes_inputs_through_the_environment_only():
    text = (ROOT / "action.yml").read_text(encoding="utf-8")
    script = text.split("run: |", 1)[1]
    assert "${{" not in script and "action/check.py" in script
    assert os.path.isfile(str(ROOT / "action" / "check.py"))
