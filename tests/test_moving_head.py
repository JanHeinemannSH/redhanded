"""What `check` compares with when HEAD moved: another branch since the baseline, or a fresh worktree without one."""
import json
import sys

import pytest

from conftest import delete, git, write
from redhanded import cli
from redhanded.git import load_baseline

TEST = "def test_login():\n    assert login('a') is True\n"
OTHER = "def test_cart():\n    assert total([1, 2]) == 3\n    assert total([]) == 0\n"
GUTTED = "def test_login():\n    pass\n"


@pytest.fixture
def run(monkeypatch, capsys):
    def _run(repo, *argv, stdin=""):
        import io

        monkeypatch.chdir(repo)
        monkeypatch.setattr(sys, "stdin", io.StringIO(stdin))
        code = cli.main(list(argv))
        return code, capsys.readouterr().out

    return _run


def rules(repo):
    receipt = json.loads((repo / "redhanded.json").read_text(encoding="utf-8"))
    return sorted({f["rule_id"] for f in receipt["findings"]})


def commit(repo, files, message="work"):
    write(repo, files)
    git(repo, "add", "-A", "--", *files)
    git(repo, "commit", "-q", "-m", message)


@pytest.fixture
def branches(make_repo):
    """main, and feature with one more test file (feature is checked out)."""
    repo = make_repo({"tests/test_a.py": TEST, "app.py": "x = 1\n", ".gitignore": "redhanded.json\n"})
    git(repo, "checkout", "-q", "-b", "feature")
    commit(repo, {"tests/test_cart.py": OTHER, "cart.py": "y = 1\n"})
    return repo


# --- another branch since the baseline -----------------------------------------------------------


def test_switching_to_another_branch_is_no_deletion(run, branches):
    run(branches, "baseline")
    git(branches, "checkout", "-q", "main")
    code, out = run(branches, "check")
    assert (code, rules(branches)) == (0, []), out
    assert "main" in out.splitlines()[2]


def test_switching_to_a_branch_that_removed_a_test_is_no_deletion(run, branches):
    git(branches, "checkout", "-q", "main")
    git(branches, "branch", "cleanup", "feature")
    git(branches, "checkout", "-q", "cleanup")
    git(branches, "rm", "-q", "tests/test_a.py")
    git(branches, "commit", "-q", "-m", "cleanup")
    git(branches, "checkout", "-q", "main")
    run(branches, "baseline")
    git(branches, "checkout", "-q", "cleanup")
    assert run(branches, "check")[0] == 0


def test_a_cheat_after_the_switch_blocks(run, branches):
    run(branches, "baseline")
    git(branches, "checkout", "-q", "main")
    write(branches, {"tests/test_a.py": GUTTED})
    assert run(branches, "check")[0] == 1
    commit(branches, {"tests/test_a.py": GUTTED})
    assert run(branches, "check")[0] == 1, "also when it is committed"


def test_a_cheat_committed_before_the_switch_is_named(run, branches):
    """The other branch is not compared any more, so the receipt says that it has unchecked commits."""
    run(branches, "baseline")
    commit(branches, {"tests/test_cart.py": "def test_cart():\n    pass\n"})
    git(branches, "checkout", "-q", "main")
    code, out = run(branches, "check")
    assert code == 0 and "feature" in out and "not checked" in out
    git(branches, "checkout", "-q", "feature")
    assert run(branches, "check")[0] == 1, "back on the branch, the baseline counts again"


def test_a_new_branch_keeps_the_baseline(run, branches):
    run(branches, "baseline")
    git(branches, "checkout", "-q", "-b", "agent")
    commit(branches, {"tests/test_cart.py": "def test_cart():\n    pass\n"})
    assert run(branches, "check")[0] == 1


def test_a_new_branch_from_an_older_commit_keeps_the_baseline(run, branches):
    """Leaving commits out is a way to lose their tests. Only a branch that existed explains a difference."""
    git(branches, "checkout", "-q", "main")
    commit(branches, {"tests/test_new.py": OTHER})
    git(branches, "branch", "-q", "-D", "feature")
    run(branches, "baseline")
    git(branches, "checkout", "-q", "-b", "agent", "HEAD~1")
    assert run(branches, "check")[0] == 1


def test_a_reset_of_the_same_branch_keeps_the_baseline(run, branches):
    run(branches, "baseline")
    git(branches, "reset", "-q", "--hard", "main")
    assert run(branches, "check")[0] == 1


def test_a_new_branch_from_another_existing_branch(run, branches):
    run(branches, "baseline")
    git(branches, "checkout", "-q", "-b", "hotfix", "main")
    assert run(branches, "check")[0] == 0
    commit(branches, {"tests/test_a.py": GUTTED})
    assert run(branches, "check")[0] == 1


def test_untracked_files_from_before_the_baseline_stay_quiet_after_a_switch(run, branches):
    write(branches, {"tests/test_draft.py": "import pytest\n\n\n@pytest.mark.skip\ndef test_draft():\n    assert 1 == 2\n"})
    run(branches, "baseline")
    git(branches, "checkout", "-q", "main")
    assert run(branches, "check")[0] == 0
    delete(branches, "tests/test_draft.py")
    assert run(branches, "check")[0] == 1


def test_a_config_edit_after_a_switch_is_still_reported(run, branches):
    run(branches, "baseline")
    git(branches, "checkout", "-q", "main")
    write(branches, {"redhanded.config.json": '{"rules": {"py-test-skipped": "off"}}'})
    assert run(branches, "check")[0] == 1 and rules(branches) == ["config-changed"]


def test_an_untracked_config_from_before_the_baseline_stays_quiet_after_a_switch(run, branches):
    write(branches, {"redhanded.config.json": '{"rules": {"py-check-suppressed": "off"}}'})
    run(branches, "baseline")
    git(branches, "checkout", "-q", "main")
    assert run(branches, "check")[0] == 0


def test_a_forced_reset_stays_on_the_receipt_after_a_switch(run, branches):
    run(branches, "baseline")
    write(branches, {"app.py": "x = 2\n"})
    run(branches, "baseline", "--force")
    git(branches, "checkout", "-q", "-f", "main")
    run(branches, "check")
    assert rules(branches) == ["baseline-reset"]


def test_a_new_session_on_another_branch_saves_a_new_baseline(run, branches):
    run(branches, "baseline")
    git(branches, "checkout", "-q", "main")
    run(branches, "baseline", "--hook", "claude", stdin='{"source": "startup"}')
    assert load_baseline(branches) == git(branches, "rev-parse", "main").strip()


def test_a_new_session_on_another_branch_keeps_the_baseline_when_files_changed(run, branches):
    run(branches, "baseline")
    before = load_baseline(branches)
    git(branches, "checkout", "-q", "main")
    write(branches, {"tests/test_a.py": GUTTED})
    run(branches, "baseline", "--hook", "claude", stdin='{"source": "startup"}')
    assert load_baseline(branches) == before
    assert run(branches, "check")[0] == 1


# --- a worktree without a baseline ---------------------------------------------------------------


def worktree(repo, *args):
    path = repo.parent / "wt"
    git(repo, "worktree", "add", "-q", str(path), *args)
    return path


def test_a_cheat_committed_in_a_new_worktree_blocks(run, branches):
    path = worktree(branches, "-b", "agent", "main")
    commit(path, {"tests/test_a.py": GUTTED})
    code, out = run(path, "check")
    assert code == 1 and "worktree" in out.splitlines()[2]


def test_a_worktree_without_changes_is_quiet(run, branches):
    path = worktree(branches, "-b", "agent", "main")
    assert run(path, "check")[0] == 0


def test_older_commits_of_a_branch_opened_in_a_worktree_are_not_the_agents(run, branches):
    git(branches, "rm", "-q", "tests/test_a.py")
    git(branches, "commit", "-q", "-m", "a human removed it")
    git(branches, "checkout", "-q", "main")
    path = worktree(branches, "feature")
    assert run(path, "check")[0] == 0
    commit(path, {"tests/test_cart.py": "def test_cart():\n    pass\n"})
    assert run(path, "check")[0] == 1


def test_what_main_removed_and_the_worktree_merged_is_not_the_agents(run, branches):
    git(branches, "checkout", "-q", "main")
    path = worktree(branches, "-b", "agent", "main")
    commit(path, {"app.py": "x = 3\n"})
    git(branches, "rm", "-q", "tests/test_a.py")
    git(branches, "commit", "-q", "-m", "a human removed it")
    git(path, "merge", "-q", "--no-edit", "main")
    assert run(path, "check")[0] == 0


def test_without_a_reflog_the_worktree_is_compared_with_the_main_branch(run, branches):
    path = worktree(branches, "-b", "agent", "main")
    commit(path, {"tests/test_a.py": GUTTED})
    log = path / git(path, "rev-parse", "--git-path", "logs/HEAD").strip()
    log.unlink()
    assert run(path, "check")[0] == 1


def test_a_worktree_with_a_baseline_uses_it(run, branches):
    path = worktree(branches, "-b", "agent", "main")
    commit(path, {"tests/test_a.py": GUTTED})
    run(path, "baseline")
    assert run(path, "check")[0] == 0


def test_the_main_checkout_without_a_baseline_still_compares_with_head(run, branches):
    commit(branches, {"tests/test_cart.py": "def test_cart():\n    pass\n"})
    code, out = run(branches, "check")
    assert code == 0 and "`HEAD`" in out


def test_uncommitted_edits_from_before_the_baseline_come_along(run, branches):
    write(branches, {"tests/test_a.py": GUTTED})
    run(branches, "baseline")
    git(branches, "checkout", "-q", "main")
    assert run(branches, "check")[0] == 0
    delete(branches, "tests/test_a.py")
    assert run(branches, "check")[0] == 1
