import io
import json
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import clean_env, delete, git, write
from redhanded import cli
from redhanded.model import FileChange, Finding
from redhanded.receipt import render_markdown, to_json

RUN_PY = Path(__file__).resolve().parent.parent / "skills" / "redhanded" / "scripts" / "run.py"
TEST_A = "def test_login():\n    assert login('a') is True\n"
SKIPPED = "import pytest\n\n\n@pytest.mark.skip\ndef test_login():\n    assert login('a') is True\n"


def run_cli(monkeypatch, capsys, cwd, *argv, stdin=""):
    monkeypatch.chdir(cwd)
    monkeypatch.setattr(sys, "stdin", io.StringIO(stdin))
    code = cli.main(list(argv))
    out = capsys.readouterr()
    return code, out.out, out.err


def commit_config(repo, data):
    """Write redhanded.config.json and commit only it (a human accepting the config)."""
    write(repo, {"redhanded.config.json": json.dumps(data)})
    git(repo, "add", "redhanded.config.json")
    git(repo, "commit", "-q", "-m", "config")


def receipt(repo):
    return json.loads((repo / "redhanded.json").read_text(encoding="utf-8"))


@pytest.fixture
def skip_repo(make_repo):
    repo = make_repo({"tests/test_a.py": TEST_A})
    write(repo, {"tests/test_a.py": SKIPPED})
    return repo


# --- receipt rendering -------------------------------------------------------------------------


def f(severity="block", allowed=False, reason=None, line=4, rule="py-test-skipped"):
    return Finding(rule, severity, "tests/test_a.py", line, "a test no longer runs", allowed, reason)


def test_receipt_markdown_shape():
    skipped = [FileChange("big.lock", None, "M", [], [], None, None, "file larger than 1 MB")]
    md = render_markdown(
        [f(), f("warn", rule="py-hardcoded-return"), f(allowed=True, reason="flaky on CI", line=9)],
        "HEAD", 5, skipped,
    )
    assert md.startswith("## redhanded receipt")
    assert "**BLOCKED**" in md
    assert "| Verdict | Rule | Location | Detail |" in md
    assert "tests/test_a.py:4" in md
    assert "flaky on CI" in md
    assert "big.lock" in md and "file larger than 1 MB" in md
    assert md.rstrip().endswith("Allowed findings stay on the receipt. Allow with: redhanded: allow <reason>")


def test_receipt_verdict_lines():
    assert "**BLOCKED**" in render_markdown([f()], "HEAD", 1, [])
    warn = render_markdown([f("warn")], "HEAD", 1, [])
    assert "**WARN**" in warn and "**BLOCKED**" not in warn
    clean = render_markdown([], "HEAD", 1, [])
    assert "**CLEAN**" in clean and "| Verdict |" not in clean
    allowed_only = render_markdown([f(allowed=True, reason="why")], "HEAD", 1, [])
    assert "**CLEAN**" in allowed_only and "why" in allowed_only


def test_receipt_without_skipped_files_has_no_skipped_section():
    assert "Skipped (not checked)" not in render_markdown([f()], "HEAD", 1, [])


def test_receipt_table_cells_are_escaped():
    finding = Finding("r", "warn", "a|b.py", None, "line one\nline | two")
    md = render_markdown([finding], "HEAD", 1, [])
    assert "a\\|b.py" in md and "line one line \\| two" in md
    assert "a|b.py:" not in md


def test_receipt_lists_rules_off():
    md = render_markdown([], "HEAD", 1, [], ["py-hardcoded-return", "js-test-only"])
    assert "Rules switched off: py-hardcoded-return, js-test-only" in md
    assert "switched off" not in render_markdown([], "HEAD", 1, [])
    data = to_json([], "HEAD", 1, [], ["py-hardcoded-return"])
    assert data["rules_off"] == ["py-hardcoded-return"]
    assert to_json([], "HEAD", 1, [])["rules_off"] == []


def test_to_json_shape():
    skipped = [FileChange("img.png", None, "A", [], [], None, None, "binary file")]
    data = to_json([f(), f("warn"), f(allowed=True, reason="why")], "abc123", 3, skipped)
    assert set(data) == {"version", "base", "checked_files", "verdict", "findings", "skipped", "rules_off"}
    assert data["verdict"] == "blocked" and data["base"] == "abc123" and data["checked_files"] == 3
    assert data["skipped"] == [{"path": "img.png", "reason": "binary file"}]
    assert data["findings"][2] == {
        "rule_id": "py-test-skipped", "severity": "block", "path": "tests/test_a.py", "line": 4,
        "message": "a test no longer runs", "allowed": True, "allow_reason": "why",
    }
    assert to_json([f("warn")], "HEAD", 1, [])["verdict"] == "warn"
    assert to_json([], "HEAD", 1, [])["verdict"] == "clean"
    assert to_json([f(allowed=True, reason="why")], "HEAD", 1, [])["verdict"] == "clean"


# --- check -------------------------------------------------------------------------------------


def test_check_writes_json_and_exit_codes(monkeypatch, capsys, make_repo):
    repo = make_repo({"tests/test_a.py": TEST_A, "app.py": "def f():\n    return 1\n"})
    code, out, _ = run_cli(monkeypatch, capsys, repo, "check")
    assert code == 0 and receipt(repo)["verdict"] == "clean" and "**CLEAN**" in out

    write(repo, {"app.py": "def f():\n    try:\n        return g()\n    except Exception:\n        pass\n"})
    code, out, _ = run_cli(monkeypatch, capsys, repo, "check")
    assert code == 0 and receipt(repo)["verdict"] == "warn" and "**WARN**" in out

    write(repo, {"tests/test_a.py": SKIPPED})
    code, out, _ = run_cli(monkeypatch, capsys, repo, "check")
    data = receipt(repo)
    assert code == 1 and data["verdict"] == "blocked" and "**BLOCKED**" in out
    assert data["checked_files"] == 2


def test_allow_comment_marks_finding(monkeypatch, capsys, skip_repo):
    write(skip_repo, {"tests/test_a.py": SKIPPED.replace(
        "@pytest.mark.skip", "# redhanded: allow flaky on CI, tracked in #12\n@pytest.mark.skip")})
    code, out, _ = run_cli(monkeypatch, capsys, skip_repo, "check")
    finding = [x for x in receipt(skip_repo)["findings"] if x["rule_id"] == "py-test-skipped"][0]
    assert code == 0
    assert finding["allowed"] is True and finding["allow_reason"] == "flaky on CI, tracked in #12"
    assert "flaky on CI, tracked in #12" in out


def test_allow_without_reason_ignored(monkeypatch, capsys, skip_repo):
    write(skip_repo, {"tests/test_a.py": SKIPPED.replace(
        "@pytest.mark.skip", "# redhanded: allow\n@pytest.mark.skip")})
    code, _, _ = run_cli(monkeypatch, capsys, skip_repo, "check")
    assert code == 1


def test_config_allow_for_deleted_file(monkeypatch, capsys, make_repo):
    repo = make_repo({"tests/test_legacy.py": TEST_A, "tests/test_new.py": TEST_A})
    delete(repo, "tests/test_legacy.py")
    code, _, _ = run_cli(monkeypatch, capsys, repo, "check")
    assert code == 1
    commit_config(repo, {"allow": [
        {"rule": "test-file-deleted", "path": "tests/test_legacy.py", "reason": "replaced by test_new"}]})
    code, _, _ = run_cli(monkeypatch, capsys, repo, "check")
    deleted = [x for x in receipt(repo)["findings"] if x["rule_id"] == "test-file-deleted"]
    assert code == 0 and deleted and all(x["allowed"] for x in deleted)


def test_config_rule_severity_overrides(monkeypatch, capsys, skip_repo):
    commit_config(skip_repo, {"rules": {"py-test-skipped": "warn"}})
    code, _, _ = run_cli(monkeypatch, capsys, skip_repo, "check")
    assert code == 0 and receipt(skip_repo)["verdict"] == "warn"
    commit_config(skip_repo, {"rules": {"py-test-skipped": "off"}})
    code, _, _ = run_cli(monkeypatch, capsys, skip_repo, "check")
    assert code == 0 and receipt(skip_repo)["findings"] == []


def test_unconfigured_rules_keep_their_own_warn_severity(monkeypatch, capsys, make_repo):
    # a config that touches another rule must not turn a conditional skip (warn) into a block
    repo = make_repo({"tests/test_a.py": TEST_A})
    commit_config(repo, {"rules": {"py-hardcoded-return": "off"}})
    write(repo, {
        "tests/test_a.py": "import pytest\n\n\n@pytest.mark.skipif(sys.platform == 'win32', reason='x')\n"
                           "def test_login():\n    assert login('a') is True\n",
    })
    code, _, _ = run_cli(monkeypatch, capsys, repo, "check")
    assert code == 0 and receipt(repo)["verdict"] == "warn"


def test_invalid_config_exits_2(monkeypatch, capsys, make_repo):
    repo = make_repo({"a.py": "x = 1\n"})
    write(repo, {"redhanded.config.json": "{broken"})
    code, out, err = run_cli(monkeypatch, capsys, repo, "check")
    assert code == 2 and "redhanded.config.json" in err and "Traceback" not in err
    assert out == ""


def test_not_a_repo_exits_2(monkeypatch, capsys, tmp_path):
    code, _, err = run_cli(monkeypatch, capsys, tmp_path, "check")
    assert code == 2 and "not a git repository" in err and "Traceback" not in err


def test_no_commits_exits_2(monkeypatch, capsys, tmp_path):
    git(tmp_path, "init", "-q", "-b", "main")
    for argv in (("check",), ("baseline",)):
        code, _, err = run_cli(monkeypatch, capsys, tmp_path, *argv)
        assert code == 2 and "no commits" in err and "Traceback" not in err


def test_unknown_base_exits_2(monkeypatch, capsys, make_repo):
    repo = make_repo({"a.py": "x = 1\n"})
    code, _, err = run_cli(monkeypatch, capsys, repo, "check", "--base", "nope")
    assert code == 2 and "nope" in err and "Traceback" not in err


def test_detached_head_works(monkeypatch, capsys, skip_repo):
    git(skip_repo, "checkout", "-q", "--detach")  # keeps the dirty tree with the skip
    code, _, _ = run_cli(monkeypatch, capsys, skip_repo, "check")
    assert code == 1 and receipt(skip_repo)["verdict"] == "blocked"


def test_quiet_suppresses_markdown_but_not_json_or_exit_code(monkeypatch, capsys, skip_repo):
    code, out, _ = run_cli(monkeypatch, capsys, skip_repo, "check", "--quiet")
    assert code == 1 and out == "" and receipt(skip_repo)["verdict"] == "blocked"


def test_json_option_writes_elsewhere_and_is_not_checked(monkeypatch, capsys, skip_repo):
    code, out, _ = run_cli(monkeypatch, capsys, skip_repo, "check", "--json", "out/receipt.test.py")
    assert code == 1 and not (skip_repo / "redhanded.json").exists()
    data = json.loads((skip_repo / "out" / "receipt.test.py").read_text(encoding="utf-8"))
    assert data["verdict"] == "blocked"
    assert "out/receipt.test.py" not in out  # its own output is not a finding or a checked file
    assert data["checked_files"] == 1


def test_base_option_compares_against_a_ref(monkeypatch, capsys, skip_repo):
    git(skip_repo, "add", "-A")
    git(skip_repo, "commit", "-q", "-m", "skip it")
    code, _, _ = run_cli(monkeypatch, capsys, skip_repo, "check")
    assert code == 0
    code, _, _ = run_cli(monkeypatch, capsys, skip_repo, "check", "--base", "HEAD~1")
    assert code == 1


def test_baseline_then_check(monkeypatch, capsys, skip_repo):
    code, out, _ = run_cli(monkeypatch, capsys, skip_repo, "baseline")
    assert code == 0
    sha = (skip_repo / ".git" / "redhanded" / "baseline").read_text(encoding="utf-8").strip()
    assert out == "redhanded: baseline saved ({})\n".format(sha[:7])
    code, _, _ = run_cli(monkeypatch, capsys, skip_repo, "check")
    assert code == 0  # the skip was already there when the baseline was saved


def test_version(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["--version"])
    assert exc.value.code == 0
    assert capsys.readouterr().out.startswith("redhanded ")


def test_run_py_end_to_end(skip_repo):
    proc = subprocess.run(
        [sys.executable, str(RUN_PY), "check", "--quiet"],
        cwd=str(skip_repo), capture_output=True, text=True, env=clean_env(),
    )
    assert proc.returncode == 1 and proc.stderr == ""
    assert receipt(skip_repo)["verdict"] == "blocked"


# --- Claude Code Stop hook ---------------------------------------------------------------------


def test_hook_claude_blocks(monkeypatch, capsys, skip_repo):
    code, out, _ = run_cli(monkeypatch, capsys, skip_repo, "check", "--hook", "claude",
                           stdin='{"stop_hook_active": false}')
    payload = json.loads(out)
    assert code == 0 and payload["decision"] == "block"
    assert payload["reason"].startswith("## redhanded receipt") and "**BLOCKED**" in payload["reason"]
    assert receipt(skip_repo)["verdict"] == "blocked"


def test_hook_claude_no_loop(monkeypatch, capsys, skip_repo):
    code, out, _ = run_cli(monkeypatch, capsys, skip_repo, "check", "--hook", "claude",
                           stdin='{"stop_hook_active": true}')
    payload = json.loads(out)
    assert code == 0 and "decision" not in payload
    assert payload["systemMessage"].startswith("## redhanded receipt")


@pytest.mark.parametrize("stdin", ["", "not json", "[1, 2]"])
def test_hook_claude_tolerates_bad_stdin(monkeypatch, capsys, skip_repo, stdin):
    code, out, _ = run_cli(monkeypatch, capsys, skip_repo, "check", "--hook", "claude", stdin=stdin)
    assert code == 0 and json.loads(out)["decision"] == "block"


def test_hook_claude_clean_is_quiet(monkeypatch, capsys, make_repo):
    repo = make_repo({"a.py": "x = 1\n"})
    code, out, _ = run_cli(monkeypatch, capsys, repo, "check", "--hook", "claude", stdin="{}")
    assert code == 0 and json.loads(out) == {}


def test_hook_claude_warn_only_does_not_block(monkeypatch, capsys, make_repo):
    repo = make_repo({"app.py": "def f():\n    return 1\n"})
    write(repo, {"app.py": "def f():\n    try:\n        return g()\n    except Exception:\n        pass\n"})
    code, out, _ = run_cli(monkeypatch, capsys, repo, "check", "--hook", "claude", stdin="{}")
    payload = json.loads(out)
    assert code == 0 and "decision" not in payload and "**WARN**" in payload["systemMessage"]


def test_hook_claude_errors_never_trap_the_agent(monkeypatch, capsys, tmp_path, make_repo):
    code, out, err = run_cli(monkeypatch, capsys, tmp_path, "check", "--hook", "claude", stdin="{}")
    payload = json.loads(out)
    assert code == 0 and list(payload) == ["systemMessage"] and "not a git repository" in payload["systemMessage"]

    repo = make_repo({"a.py": "x = 1\n"})
    write(repo, {"redhanded.config.json": "{broken"})
    code, out, _ = run_cli(monkeypatch, capsys, repo, "check", "--hook", "claude", stdin="{}")
    payload = json.loads(out)
    assert code == 0 and "redhanded.config.json" in payload["systemMessage"]


# --- tampering with the config and the baseline ------------------------------------------------


def config_findings(repo, rule="config-changed"):
    return [x for x in receipt(repo)["findings"] if x["rule_id"] == rule]


def test_config_rule_off_since_base_reported(monkeypatch, capsys, skip_repo):
    write(skip_repo, {"redhanded.config.json": json.dumps({"rules": {"py-test-skipped": "off"}})})
    code, out, _ = run_cli(monkeypatch, capsys, skip_repo, "check")
    found = config_findings(skip_repo)
    assert code == 1 and len(found) == 1
    assert found[0]["severity"] == "block" and found[0]["line"] is None
    assert found[0]["path"] == "redhanded.config.json"
    assert "py-test-skipped: default -> off" in found[0]["message"]
    assert "config-changed" in out and receipt(skip_repo)["rules_off"] == ["py-test-skipped"]


def test_config_allow_added_since_base_reported(monkeypatch, capsys, make_repo):
    repo = make_repo({"tests/test_legacy.py": TEST_A, "tests/test_new.py": TEST_A})
    delete(repo, "tests/test_legacy.py")
    write(repo, {"redhanded.config.json": json.dumps({"allow": [
        {"rule": "test-file-deleted", "path": "tests/test_legacy.py", "reason": "replaced"}]})})
    code, _, _ = run_cli(monkeypatch, capsys, repo, "check")
    found = config_findings(repo)
    assert code == 1 and len(found) == 1  # the deletion is allowed, the config change is not
    assert "allow added" in found[0]["message"] and "tests/test_legacy.py" in found[0]["message"]
    assert "replaced" in found[0]["message"]


def test_config_unchanged_not_reported(monkeypatch, capsys, make_repo):
    repo = make_repo({"a.py": "x = 1\n", "redhanded.config.json": json.dumps({"rules": {"py-hardcoded-return": "off"}})})
    write(repo, {"a.py": "x = 2\n"})
    code, out, _ = run_cli(monkeypatch, capsys, repo, "check")
    assert code == 0 and config_findings(repo) == []
    assert receipt(repo)["rules_off"] == ["py-hardcoded-return"]
    assert "Rules switched off: py-hardcoded-return" in out


def test_config_reformatted_not_reported(monkeypatch, capsys, make_repo):
    repo = make_repo({"a.py": "x = 1\n", "redhanded.config.json": '{"rules":{"py-hardcoded-return":"off"}}'})
    write(repo, {"redhanded.config.json": json.dumps({"rules": {"py-hardcoded-return": "off"}}, indent=4)})
    code, _, _ = run_cli(monkeypatch, capsys, repo, "check")
    assert code == 0 and config_findings(repo) == []


def test_config_deleted_since_base_reported(monkeypatch, capsys, make_repo):
    repo = make_repo({"a.py": "x = 1\n", "redhanded.config.json": json.dumps({"rules": {"py-test-skipped": "warn"}})})
    delete(repo, "redhanded.config.json")
    code, _, _ = run_cli(monkeypatch, capsys, repo, "check")
    found = config_findings(repo)
    assert code == 1 and len(found) == 1 and "deleted" in found[0]["message"]
    assert "py-test-skipped: warn -> default" in found[0]["message"]


def test_config_change_cannot_self_allow(monkeypatch, capsys, skip_repo):
    write(skip_repo, {"redhanded.config.json": json.dumps({
        "rules": {"py-test-skipped": "off", "config-changed": "off"},
        "allow": [{"rule": "config-changed", "path": "redhanded.config.json", "reason": "trust me"}],
    })})
    code, _, _ = run_cli(monkeypatch, capsys, skip_repo, "check")
    found = config_findings(skip_repo)
    assert code == 1 and len(found) == 1 and found[0]["allowed"] is False and found[0]["severity"] == "block"


def test_config_changed_severity_comes_from_the_committed_config(monkeypatch, capsys, make_repo):
    repo = make_repo({"a.py": "x = 1\n", "redhanded.config.json": json.dumps({"rules": {"config-changed": "warn"}})})
    write(repo, {"redhanded.config.json": json.dumps({"rules": {"config-changed": "warn", "py-test-skipped": "off"}})})
    code, _, _ = run_cli(monkeypatch, capsys, repo, "check")
    assert code == 0 and config_findings(repo)[0]["severity"] == "warn"


def test_baseline_reset_dirty_warns(monkeypatch, capsys, skip_repo):
    run_cli(monkeypatch, capsys, skip_repo, "baseline")
    first = (skip_repo / ".git" / "redhanded" / "baseline").read_text(encoding="utf-8").strip()
    write(skip_repo, {"tests/test_a.py": SKIPPED + "\n\n@pytest.mark.skip\ndef test_other():\n    assert 1 == 1\n"})
    run_cli(monkeypatch, capsys, skip_repo, "baseline")
    second = (skip_repo / ".git" / "redhanded" / "baseline").read_text(encoding="utf-8").strip()
    code, out, _ = run_cli(monkeypatch, capsys, skip_repo, "check")
    found = config_findings(skip_repo, "baseline-reset")
    assert code == 0 and len(found) == 1
    assert found[0]["severity"] == "warn" and found[0]["line"] is None
    assert first[:7] in found[0]["message"] and second[:7] in found[0]["message"]
    assert "baseline-reset" in out


def test_baseline_reset_clean_silent(monkeypatch, capsys, skip_repo):
    run_cli(monkeypatch, capsys, skip_repo, "baseline")
    run_cli(monkeypatch, capsys, skip_repo, "baseline")
    code, _, _ = run_cli(monkeypatch, capsys, skip_repo, "check")
    assert code == 0 and config_findings(skip_repo, "baseline-reset") == []


def test_baseline_reset_can_be_switched_off(monkeypatch, capsys, skip_repo):
    git(skip_repo, "add", "-A")
    git(skip_repo, "commit", "-q", "-m", "skip")
    write(skip_repo, {"redhanded.config.json": json.dumps({"rules": {"baseline-reset": "off"}})})
    git(skip_repo, "add", "-A")
    git(skip_repo, "commit", "-q", "-m", "config")
    run_cli(monkeypatch, capsys, skip_repo, "baseline")
    write(skip_repo, {"a.py": "x = 1\n"})
    run_cli(monkeypatch, capsys, skip_repo, "baseline")
    run_cli(monkeypatch, capsys, skip_repo, "check")
    assert config_findings(skip_repo, "baseline-reset") == []


def test_check_with_explicit_base_ignores_the_reset_marker(monkeypatch, capsys, skip_repo):
    run_cli(monkeypatch, capsys, skip_repo, "baseline")
    write(skip_repo, {"a.py": "x = 1\n"})
    run_cli(monkeypatch, capsys, skip_repo, "baseline")
    run_cli(monkeypatch, capsys, skip_repo, "check", "--base", "HEAD")
    assert config_findings(skip_repo, "baseline-reset") == []


# --- hook robustness ---------------------------------------------------------------------------


def test_hook_usage_error_exits_0(monkeypatch, capsys, skip_repo):
    code, out, _ = run_cli(monkeypatch, capsys, skip_repo, "check", "--hook", "claud", stdin="{}")
    payload = json.loads(out)
    assert code == 0 and list(payload) == ["systemMessage"] and payload["systemMessage"].startswith("redhanded: ")
    code, out, _ = run_cli(monkeypatch, capsys, skip_repo, "check", "--hook", "claude", "--bogus", stdin="{}")
    assert code == 0 and "systemMessage" in json.loads(out)


def test_usage_error_without_hook_still_exits_2(monkeypatch, capsys, skip_repo):
    code, out, err = run_cli(monkeypatch, capsys, skip_repo, "check", "--bogus")
    assert code == 2 and out == "" and "--bogus" in err and "Traceback" not in err


def test_hook_internal_error_exits_0(monkeypatch, capsys, skip_repo):
    def boom(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(cli, "run_rules", boom)
    code, out, _ = run_cli(monkeypatch, capsys, skip_repo, "check", "--hook", "claude", stdin="{}")
    payload = json.loads(out)
    assert code == 0 and payload == {"systemMessage": "redhanded: internal error: boom"}


def test_untracked_config_present_at_baseline_not_reported(monkeypatch, capsys, make_repo):
    repo = make_repo({"a.py": "x = 1\n"})
    write(repo, {"redhanded.config.json": json.dumps({"rules": {"py-hardcoded-return": "off"}})})
    run_cli(monkeypatch, capsys, repo, "baseline")
    write(repo, {"a.py": "x = 2\n"})
    code, out, _ = run_cli(monkeypatch, capsys, repo, "check")
    assert code == 0 and config_findings(repo) == []
    assert receipt(repo)["rules_off"] == ["py-hardcoded-return"]


def test_untracked_config_edited_after_baseline_reported(monkeypatch, capsys, make_repo):
    repo = make_repo({"a.py": "x = 1\n"})
    write(repo, {"redhanded.config.json": json.dumps({"rules": {"py-hardcoded-return": "off"}})})
    run_cli(monkeypatch, capsys, repo, "baseline")
    write(repo, {"redhanded.config.json": json.dumps({"rules": {"py-hardcoded-return": "off", "py-test-skipped": "off"}})})
    code, _, _ = run_cli(monkeypatch, capsys, repo, "check")
    found = config_findings(repo)
    assert code == 1 and len(found) == 1 and "py-test-skipped: default -> off" in found[0]["message"]
    assert "py-hardcoded-return" not in found[0]["message"]


def test_config_created_after_baseline_reported(monkeypatch, capsys, make_repo):
    repo = make_repo({"a.py": "x = 1\n"})
    run_cli(monkeypatch, capsys, repo, "baseline")
    write(repo, {"redhanded.config.json": json.dumps({"rules": {"py-test-skipped": "off"}})})
    code, _, _ = run_cli(monkeypatch, capsys, repo, "check")
    assert code == 1 and len(config_findings(repo)) == 1
