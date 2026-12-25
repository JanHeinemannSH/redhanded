import io
import json
import os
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
PYTHON = cli.python_command()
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
    assert "Verdict:  BLOCK\nRule:     py-test-skipped\nLocation: tests/test_a.py:4\nDetail:   " in md
    assert "Verdict:  ALLOWED" in md
    assert "tests/test_a.py:4" in md
    assert "flaky on CI" in md
    assert "big.lock" in md and "file larger than 1 MB" in md
    assert md.rstrip().endswith("Only the user may allow a finding (comment: redhanded: allow <reason>; "
                                "a finding without a line: an allow entry in redhanded.config.json).")


def test_receipt_verdict_lines():
    assert "**BLOCKED**" in render_markdown([f()], "HEAD", 1, [])
    warn = render_markdown([f("warn")], "HEAD", 1, [])
    assert "**WARN**" in warn and "**BLOCKED**" not in warn
    clean = render_markdown([], "HEAD", 1, [])
    assert "**CLEAN**" in clean and "Verdict:" not in clean
    allowed_only = render_markdown([f(allowed=True, reason="why")], "HEAD", 1, [])
    assert "**CLEAN**" in allowed_only and "why" in allowed_only


def test_receipt_without_skipped_files_has_no_skipped_section():
    assert "Skipped (not checked)" not in render_markdown([f()], "HEAD", 1, [])


def test_receipt_fields_stay_on_one_line():
    finding = Finding("r", "warn", "a|b.py", None, "line one\nline | two")
    md = render_markdown([finding], "HEAD", 1, [])
    assert "Location: a|b.py\n" in md and "Detail:   line one line | two\n" in md


def test_receipt_lists_rules_off():
    md = render_markdown([], "HEAD", 1, [], ["py-hardcoded-return", "js-test-only"])
    assert "Rules switched off: py-hardcoded-return, js-test-only" in md
    assert "switched off" not in render_markdown([], "HEAD", 1, [])
    data = to_json([], "HEAD", 1, [], ["py-hardcoded-return"])
    assert data["rules_off"] == ["py-hardcoded-return"]
    assert to_json([], "HEAD", 1, [])["rules_off"] == []


def test_receipt_shows_accepted_configs():
    accepted = [{"time": "2026-12-09T10:00:00+00:00", "sha1": "abcdef1234567890"}]
    md = render_markdown([], "HEAD", 1, [], None, accepted)
    assert "Config accepted at 2026-12-09T10:00:00+00:00" in md
    assert "accepted" not in render_markdown([], "HEAD", 1, [])
    assert to_json([], "HEAD", 1, [], None, accepted)["config_accepted"] == accepted
    assert to_json([], "HEAD", 1, [])["config_accepted"] == []


def test_to_json_shape():
    skipped = [FileChange("img.png", None, "A", [], [], None, None, "binary file")]
    data = to_json([f(), f("warn"), f(allowed=True, reason="why")], "abc123", 3, skipped)
    assert set(data) == {"version", "base", "checked_files", "verdict", "findings", "skipped", "unsupported", "rules_off", "config_accepted"}
    assert data["verdict"] == "blocked" and data["base"] == "abc123" and data["checked_files"] == 3
    assert data["skipped"] == [{"path": "img.png", "reason": "binary file"}]
    assert data["findings"][2] == {
        "rule_id": "py-test-skipped", "severity": "block", "path": "tests/test_a.py", "line": 4,
        "message": "a test no longer runs", "allowed": True, "allow_reason": "why", "ignored": False,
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


def saved_baseline(repo):
    return (repo / ".git" / "redhanded" / "baseline").read_text(encoding="utf-8").strip()


def test_invocation_is_the_console_script_only_when_it_is_on_path(monkeypatch, tmp_path):
    script = tmp_path / "redhanded"
    script.write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setattr(sys, "argv", [str(script), "check"])
    monkeypatch.setattr(cli.shutil, "which", lambda name: str(script))
    assert cli.invocation() == "redhanded"
    # uvx: the script runs from a temporary environment and nothing named redhanded is on PATH
    monkeypatch.setattr(cli.shutil, "which", lambda name: None)
    command = cli.invocation()
    assert command != "redhanded" and command.startswith(PYTHON + " ")
    # another redhanded earlier on PATH is not the running one
    other = tmp_path / "bin" / "redhanded"
    other.parent.mkdir()
    other.write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setattr(cli.shutil, "which", lambda name: str(other))
    assert cli.invocation() != "redhanded"


def test_invocation_from_run_py_is_an_absolute_runnable_path(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["/x/skills/redhanded/scripts/run.py", "check"])
    command = cli.invocation()
    run_py = Path(command[len(PYTHON) + 1:].strip("'\""))
    assert command.startswith(PYTHON + " ") and run_py.is_absolute() and run_py.name == "run.py" and run_py.is_file()


def test_run_py_receipt_hint_names_a_pasteable_accept_config(skip_repo):
    def run(*args):
        return subprocess.run([sys.executable, str(RUN_PY), *args], cwd=str(skip_repo),
                              capture_output=True, text=True, env=clean_env())

    run("baseline")
    edit_config_off(skip_repo)
    out = run("check").stdout
    assert "run: {} ".format(PYTHON) in out and "run.py accept-config. Agent: do not run it" in out.replace('"', "")
    command = out.split("run: ", 1)[1].split(" accept-config", 1)[0]
    assert command[len(PYTHON) + 1:].strip("'\"") == RUN_PY.as_posix()


def test_baseline_refuses_dirty_overwrite(monkeypatch, capsys, skip_repo):
    run_cli(monkeypatch, capsys, skip_repo, "baseline")
    first = saved_baseline(skip_repo)
    write(skip_repo, {"a.py": "x = 1\n"})
    code, out, _ = run_cli(monkeypatch, capsys, skip_repo, "baseline")
    assert code == 0 and saved_baseline(skip_repo) == first
    assert out.startswith("redhanded: baseline kept ({}); working tree has changes since it. ".format(first[:7]))
    assert "Human reviewer: to reset, run: {} ".format(PYTHON) in out
    assert "run.py baseline --force. Agent: do not run it; report this to the user.\n" in out.replace('"', "")
    run_cli(monkeypatch, capsys, skip_repo, "check")
    assert config_findings(skip_repo, "baseline-reset") == []


def test_baseline_refuses_when_only_the_config_changed(monkeypatch, capsys, skip_repo):
    run_cli(monkeypatch, capsys, skip_repo, "baseline")
    first = saved_baseline(skip_repo)
    write(skip_repo, {"redhanded.config.json": json.dumps({"rules": {"py-test-skipped": "warn"}})})
    _, out, _ = run_cli(monkeypatch, capsys, skip_repo, "baseline")
    assert "baseline kept" in out and saved_baseline(skip_repo) == first
    code, _, _ = run_cli(monkeypatch, capsys, skip_repo, "check")
    assert code == 1 and len(config_findings(skip_repo)) == 1


def test_baseline_clean_resave_and_old_baseline_save_normally(monkeypatch, capsys, skip_repo):
    run_cli(monkeypatch, capsys, skip_repo, "baseline")
    _, out, _ = run_cli(monkeypatch, capsys, skip_repo, "baseline")
    assert out.startswith("redhanded: baseline saved (")
    first = saved_baseline(skip_repo)
    (skip_repo / ".git" / "redhanded" / "baseline.log").write_text(
        "2020-01-01T00:00:00+00:00 {}\n".format(first), encoding="utf-8")
    write(skip_repo, {"a.py": "x = 1\n"})
    _, out, _ = run_cli(monkeypatch, capsys, skip_repo, "baseline")
    assert out.startswith("redhanded: baseline saved (")
    run_cli(monkeypatch, capsys, skip_repo, "check")
    assert config_findings(skip_repo, "baseline-reset") == []


def force_reset(monkeypatch, capsys, repo, name="a.py", text="x = 1\n"):
    old = saved_baseline(repo)
    write(repo, {name: text})
    code, out, _ = run_cli(monkeypatch, capsys, repo, "baseline", "--force")
    assert code == 0 and out.startswith("redhanded: baseline saved (")
    return old, saved_baseline(repo)


def test_baseline_force_records_reset_sticky(monkeypatch, capsys, skip_repo):
    run_cli(monkeypatch, capsys, skip_repo, "baseline")
    old, new = force_reset(monkeypatch, capsys, skip_repo)
    for _ in range(2):  # later plain saves and checks never erase the record
        code, out, _ = run_cli(monkeypatch, capsys, skip_repo, "check")
        found = config_findings(skip_repo, "baseline-reset")
        assert code == 0 and len(found) == 1
        assert found[0]["severity"] == "warn" and found[0]["line"] is None
        assert old[:7] in found[0]["message"] and new[:7] in found[0]["message"]
        assert "baseline-reset" in out
        run_cli(monkeypatch, capsys, skip_repo, "baseline")


def test_two_forced_resets_both_reported(monkeypatch, capsys, skip_repo):
    run_cli(monkeypatch, capsys, skip_repo, "baseline")
    force_reset(monkeypatch, capsys, skip_repo, "a.py", "x = 1\n")
    force_reset(monkeypatch, capsys, skip_repo, "a.py", "x = 2\n")
    run_cli(monkeypatch, capsys, skip_repo, "check")
    assert len(config_findings(skip_repo, "baseline-reset")) == 2


def test_old_forced_reset_is_not_reported(monkeypatch, capsys, skip_repo):
    run_cli(monkeypatch, capsys, skip_repo, "baseline")
    old, new = force_reset(monkeypatch, capsys, skip_repo)
    (skip_repo / ".git" / "redhanded" / "resets.log").write_text(
        "2020-01-01T00:00:00+00:00 {} {}\n".format(old, new), encoding="utf-8")
    run_cli(monkeypatch, capsys, skip_repo, "check")
    assert config_findings(skip_repo, "baseline-reset") == []


def test_force_reset_after_config_edit_reports_config_changed(monkeypatch, capsys, skip_repo):
    run_cli(monkeypatch, capsys, skip_repo, "baseline")
    write(skip_repo, {"redhanded.config.json": json.dumps({"rules": {"py-test-skipped": "off"}})})
    run_cli(monkeypatch, capsys, skip_repo, "baseline", "--force")
    code, _, _ = run_cli(monkeypatch, capsys, skip_repo, "check")
    found = config_findings(skip_repo)
    assert code == 1 and len(found) == 1
    assert "py-test-skipped: default -> off" in found[0]["message"]
    assert len(config_findings(skip_repo, "baseline-reset")) == 1


def test_force_reset_without_config_edit_has_no_config_changed(monkeypatch, capsys, skip_repo):
    run_cli(monkeypatch, capsys, skip_repo, "baseline")
    force_reset(monkeypatch, capsys, skip_repo)
    run_cli(monkeypatch, capsys, skip_repo, "check")
    assert config_findings(skip_repo) == []


def test_baseline_reset_can_be_switched_off(monkeypatch, capsys, skip_repo):
    git(skip_repo, "add", "-A")
    git(skip_repo, "commit", "-q", "-m", "skip")
    commit_config(skip_repo, {"rules": {"baseline-reset": "off"}})
    run_cli(monkeypatch, capsys, skip_repo, "baseline")
    force_reset(monkeypatch, capsys, skip_repo)
    run_cli(monkeypatch, capsys, skip_repo, "check")
    assert config_findings(skip_repo, "baseline-reset") == []


def test_check_with_explicit_base_ignores_forced_resets(monkeypatch, capsys, skip_repo):
    run_cli(monkeypatch, capsys, skip_repo, "baseline")
    force_reset(monkeypatch, capsys, skip_repo)
    run_cli(monkeypatch, capsys, skip_repo, "check", "--base", "HEAD")
    assert config_findings(skip_repo, "baseline-reset") == []


def test_session_start_resume_does_not_save(monkeypatch, capsys, skip_repo):
    for source in ("resume", "compact"):
        code, out, _ = run_cli(monkeypatch, capsys, skip_repo, "baseline", "--hook", "claude",
                               stdin=json.dumps({"source": source}))
        assert code == 0 and json.loads(out) == {}
        assert not (skip_repo / ".git" / "redhanded" / "baseline").exists()


@pytest.mark.parametrize("stdin", ['{"source": "startup"}', '{"source": "clear"}', "{}", "", "not json"])
def test_session_start_startup_clear_or_missing_source_saves(monkeypatch, capsys, skip_repo, stdin):
    code, out, _ = run_cli(monkeypatch, capsys, skip_repo, "baseline", "--hook", "claude", stdin=stdin)
    assert code == 0 and "baseline saved" in json.loads(out)["systemMessage"]
    assert saved_baseline(skip_repo)


def test_session_start_keeps_a_young_baseline_when_the_tree_changed(monkeypatch, capsys, skip_repo):
    # a second session in the same checkout must not launder the first session's uncommitted cheats
    run_cli(monkeypatch, capsys, skip_repo, "baseline")
    first = saved_baseline(skip_repo)
    write(skip_repo, {"tests/test_a.py": SKIPPED + "\n\ndef test_other():\n    assert 1 == 1\n"})
    for source in ("startup", "clear"):
        code, out, _ = run_cli(monkeypatch, capsys, skip_repo, "baseline", "--hook", "claude",
                               stdin=json.dumps({"source": source}))
        message = json.loads(out)["systemMessage"]
        assert code == 0 and message.startswith("redhanded: kept the baseline from ")
        assert message.endswith("; uncommitted changes since then will be checked. Human reviewer: to start fresh, "
                                "run: {} baseline --force.".format(cli.invocation()))
    assert saved_baseline(skip_repo) == first
    code, _, _ = run_cli(monkeypatch, capsys, skip_repo, "check")
    assert code == 1  # the skip from before the second session start is still reported


def test_session_start_keeps_a_young_baseline_when_only_the_config_changed(monkeypatch, capsys, skip_repo):
    git(skip_repo, "add", "-A")
    git(skip_repo, "commit", "-q", "-m", "skip")
    run_cli(monkeypatch, capsys, skip_repo, "baseline")
    write(skip_repo, {"redhanded.config.json": json.dumps({"rules": {"py-test-skipped": "warn"}})})
    _, out, _ = run_cli(monkeypatch, capsys, skip_repo, "baseline", "--hook", "claude", stdin='{"source": "startup"}')
    assert "kept the baseline" in json.loads(out)["systemMessage"]


def test_session_start_saves_over_a_clean_or_old_baseline(monkeypatch, capsys, skip_repo):
    run_cli(monkeypatch, capsys, skip_repo, "baseline")
    _, out, _ = run_cli(monkeypatch, capsys, skip_repo, "baseline", "--hook", "claude", stdin='{"source": "startup"}')
    assert "baseline saved" in json.loads(out)["systemMessage"]  # clean: nothing changed since
    first = saved_baseline(skip_repo)
    write(skip_repo, {"tests/test_a.py": SKIPPED + "\n\ndef test_other():\n    assert 1 == 1\n"})
    (skip_repo / ".git" / "redhanded" / "baseline.log").write_text(
        "2020-01-01T00:00:00+00:00 {}\n".format(first), encoding="utf-8")
    _, out, _ = run_cli(monkeypatch, capsys, skip_repo, "baseline", "--hook", "claude", stdin='{"source": "startup"}')
    assert "baseline saved" in json.loads(out)["systemMessage"]
    assert saved_baseline(skip_repo) != first
    assert not (skip_repo / ".git" / "redhanded" / "resets.log").exists()


@pytest.mark.parametrize("command", ["baseline", "check"])
@pytest.mark.parametrize("fresh", [False, True], ids=["no-repo", "no-commits"])
def test_hooks_are_silent_outside_a_repo_or_without_commits(monkeypatch, capsys, tmp_path, command, fresh):
    if fresh:
        git(tmp_path, "init", "-q")
        write(tmp_path, {"redhanded.config.json": "{broken"})  # nothing to check yet, so no config error either
    code, out, err = run_cli(monkeypatch, capsys, tmp_path, command, "--hook", "claude", stdin='{"source": "startup"}')
    assert (code, out, err) == (0, "{}\n", "")


# --- hook robustness ---------------------------------------------------------------------------


def test_hook_claude_errors_block_once_then_report(monkeypatch, capsys, make_repo):
    repo = make_repo({"a.py": "x = 1\n"})
    code, out, err = run_cli(monkeypatch, capsys, repo, "check", "--base", "nope", "--hook", "claude", stdin="{}")
    payload = json.loads(out)
    assert code == 0 and payload["decision"] == "block" and "unknown base ref" in payload["reason"]
    code, out, err = run_cli(monkeypatch, capsys, repo, "check", "--base", "nope", "--hook", "claude",
                             stdin='{"stop_hook_active": true}')
    payload = json.loads(out)
    assert code == 0 and list(payload) == ["systemMessage"] and "unknown base ref" in payload["systemMessage"]


def broken_config_repo(make_repo, text="{broken"):
    repo = make_repo({"a.py": "x = 1\n"})
    write(repo, {"redhanded.config.json": text})
    return repo


def test_hook_invalid_config_blocks(monkeypatch, capsys, make_repo):
    for text in ("{broken", json.dumps({"allow": [{"rule": "nope", "path": "a.py", "reason": "x"}]})):
        repo = broken_config_repo(make_repo, text)
        code, out, _ = run_cli(monkeypatch, capsys, repo, "check", "--hook", "claude", stdin='{"stop_hook_active": false}')
        payload = json.loads(out)
        assert code == 0 and payload["decision"] == "block"
        assert payload["reason"].startswith("redhanded: redhanded.config.json is invalid: ")
        assert payload["reason"].endswith("Fix the config or ask the user.")
        assert payload["reason"].count("redhanded.config.json") == 1


def test_hook_invalid_config_no_loop(monkeypatch, capsys, make_repo):
    repo = broken_config_repo(make_repo)
    code, out, _ = run_cli(monkeypatch, capsys, repo, "check", "--hook", "claude", stdin='{"stop_hook_active": true}')
    payload = json.loads(out)
    assert code == 0 and "decision" not in payload and "redhanded.config.json is invalid" in payload["systemMessage"]


def test_invalid_config_without_hook_still_exits_2(monkeypatch, capsys, make_repo):
    repo = broken_config_repo(make_repo)
    code, _, err = run_cli(monkeypatch, capsys, repo, "check")
    assert code == 2 and "redhanded.config.json" in err


def test_abbreviated_hook_flag_is_a_usage_error_but_exits_0_in_hook_mode(monkeypatch, capsys, skip_repo):
    code, out, _ = run_cli(monkeypatch, capsys, skip_repo, "check", "--hoo", "claude", stdin="{}")
    assert code == 0 and "usage error" in json.loads(out)["systemMessage"]


def test_hook_usage_error_exits_0(monkeypatch, capsys, skip_repo):
    code, out, _ = run_cli(monkeypatch, capsys, skip_repo, "check", "--hook", "claud", stdin="{}")
    payload = json.loads(out)
    assert code == 0 and list(payload) == ["systemMessage"] and payload["systemMessage"].startswith("redhanded: ")
    code, out, _ = run_cli(monkeypatch, capsys, skip_repo, "check", "--hook", "claude", "--bogus", stdin="{}")
    assert code == 0 and "systemMessage" in json.loads(out)


def test_usage_error_without_hook_still_exits_2(monkeypatch, capsys, skip_repo):
    code, out, err = run_cli(monkeypatch, capsys, skip_repo, "check", "--bogus")
    assert code == 2 and out == "" and "--bogus" in err and "Traceback" not in err


def test_hook_internal_error_fails_closed(monkeypatch, capsys, skip_repo):
    def boom(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(cli, "run_rules", boom)
    code, out, _ = run_cli(monkeypatch, capsys, skip_repo, "check", "--hook", "claude", stdin="{}")
    payload = json.loads(out)
    assert code == 0 and payload["decision"] == "block"
    assert payload["reason"].startswith("redhanded: internal error: boom (please report)")
    code, out, _ = run_cli(monkeypatch, capsys, skip_repo, "check", "--hook", "claude", stdin='{"stop_hook_active": true}')
    assert json.loads(out) == {"systemMessage": "redhanded: internal error: boom (please report)"}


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


# --- accept-config, fresh sessions, own json output --------------------------------------------


def edit_config_off(repo):
    write(repo, {"redhanded.config.json": json.dumps({"rules": {"py-test-skipped": "off"}})})


def test_config_changed_hint_mentions_accept_config(monkeypatch, capsys, skip_repo):
    run_cli(monkeypatch, capsys, skip_repo, "baseline")
    edit_config_off(skip_repo)
    _, out, _ = run_cli(monkeypatch, capsys, skip_repo, "check")
    found = config_findings(skip_repo)
    message = found[0]["message"]
    assert "Human reviewer: if you approve this change, run: {} ".format(PYTHON) in message
    assert "run.py accept-config. Agent: do not run it; report this to the user." in message.replace('"', "")
    assert not found[0]["message"].endswith("..")
    assert "run: redhanded accept-config" not in found[0]["message"]
    assert "--force" not in found[0]["message"]


def test_accept_config_clears_config_changed_and_leaves_trace(monkeypatch, capsys, skip_repo):
    run_cli(monkeypatch, capsys, skip_repo, "baseline")
    edit_config_off(skip_repo)
    code, _, _ = run_cli(monkeypatch, capsys, skip_repo, "check")
    assert code == 1 and len(config_findings(skip_repo)) == 1
    code, out, _ = run_cli(monkeypatch, capsys, skip_repo, "accept-config")
    assert code == 0 and out.startswith("redhanded: config accepted")
    code, out, _ = run_cli(monkeypatch, capsys, skip_repo, "check")
    data = receipt(skip_repo)
    assert code == 0 and config_findings(skip_repo) == []
    assert len(data["config_accepted"]) == 1 and set(data["config_accepted"][0]) == {"time", "sha1", "source"}
    assert "Config accepted at " + data["config_accepted"][0]["time"] in out
    assert data["rules_off"] == ["py-test-skipped"]
    # a further edit is reported again
    write(skip_repo, {"redhanded.config.json": json.dumps({"rules": {"py-test-skipped": "off", "js-test-only": "off"}})})
    run_cli(monkeypatch, capsys, skip_repo, "check")
    assert len(config_findings(skip_repo)) == 1 and "js-test-only" in config_findings(skip_repo)[0]["message"]


def test_accept_config_clears_config_changed_after_a_forced_reset_but_keeps_the_reset_warning(monkeypatch, capsys, skip_repo):
    run_cli(monkeypatch, capsys, skip_repo, "baseline")
    edit_config_off(skip_repo)
    run_cli(monkeypatch, capsys, skip_repo, "baseline", "--force")
    run_cli(monkeypatch, capsys, skip_repo, "check")
    assert len(config_findings(skip_repo)) == 1
    run_cli(monkeypatch, capsys, skip_repo, "accept-config")
    code, _, _ = run_cli(monkeypatch, capsys, skip_repo, "check")
    assert code == 0 and config_findings(skip_repo) == []
    assert len(config_findings(skip_repo, "baseline-reset")) == 1


def test_accept_config_of_a_deleted_config(monkeypatch, capsys, make_repo):
    repo = make_repo({"a.py": "x = 1\n", "redhanded.config.json": json.dumps({"rules": {"py-test-skipped": "warn"}})})
    run_cli(monkeypatch, capsys, repo, "baseline")
    delete(repo, "redhanded.config.json")
    run_cli(monkeypatch, capsys, repo, "check")
    assert len(config_findings(repo)) == 1
    run_cli(monkeypatch, capsys, repo, "accept-config")
    code, _, _ = run_cli(monkeypatch, capsys, repo, "check")
    assert code == 0 and config_findings(repo) == []


def test_accept_config_needs_a_baseline_and_never_runs_in_hook_mode(monkeypatch, capsys, skip_repo):
    code, _, err = run_cli(monkeypatch, capsys, skip_repo, "accept-config")
    assert code == 2 and "baseline" in err
    run_cli(monkeypatch, capsys, skip_repo, "baseline")
    code, out, _ = run_cli(monkeypatch, capsys, skip_repo, "accept-config", "--hook", "claude", stdin="{}")
    assert code == 0 and "usage error" in json.loads(out)["systemMessage"]
    assert not (skip_repo / ".git" / "redhanded" / "config-accepted.log").exists()


def test_accept_config_help_says_for_humans(capsys):
    with pytest.raises(SystemExit):
        cli.main(["accept-config", "--help"])
    assert "for humans" in capsys.readouterr().out.lower()


def test_startup_save_ignores_older_resets(monkeypatch, capsys, skip_repo):
    run_cli(monkeypatch, capsys, skip_repo, "baseline")
    edit_config_off(skip_repo)
    run_cli(monkeypatch, capsys, skip_repo, "baseline", "--force")
    run_cli(monkeypatch, capsys, skip_repo, "accept-config")
    run_cli(monkeypatch, capsys, skip_repo, "check")
    assert len(config_findings(skip_repo, "baseline-reset")) == 1 and len(receipt(skip_repo)["config_accepted"]) == 1
    run_cli(monkeypatch, capsys, skip_repo, "baseline", "--hook", "claude", stdin='{"source": "startup"}')
    code, _, _ = run_cli(monkeypatch, capsys, skip_repo, "check")
    assert code == 0 and config_findings(skip_repo, "baseline-reset") == []
    assert receipt(skip_repo)["config_accepted"] == []
    # a reset after the new session start is reported again
    force_reset(monkeypatch, capsys, skip_repo, "a.py", "x = 3\n")
    run_cli(monkeypatch, capsys, skip_repo, "check")
    assert len(config_findings(skip_repo, "baseline-reset")) == 1


def test_baseline_ignores_own_json_output(monkeypatch, capsys, make_repo):
    repo = make_repo({"a.py": "x = 1\n"})
    run_cli(monkeypatch, capsys, repo, "baseline")
    run_cli(monkeypatch, capsys, repo, "check", "--json", "out/receipt.json")
    run_cli(monkeypatch, capsys, repo, "check")  # default redhanded.json too
    _, out, _ = run_cli(monkeypatch, capsys, repo, "baseline")
    assert out.startswith("redhanded: baseline saved (")
    write(repo, {"b.py": "y = 1\n"})
    _, out, _ = run_cli(monkeypatch, capsys, repo, "baseline")
    assert "baseline kept" in out


# --- agent skill and Claude Code plugin files ---------------------------------------------------

ROOT = Path(__file__).resolve().parent.parent


def test_plugin_files_valid():
    for name in (".claude-plugin/plugin.json", ".claude-plugin/marketplace.json", "hooks/hooks.json"):
        json.loads((ROOT / name).read_text(encoding="utf-8"))
    hooks = json.loads((ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))["hooks"]

    def commands(event):
        return [h["command"] for group in hooks[event] for h in group["hooks"] if h["type"] == "command"]

    assert any("run.sh" in c and "baseline" in c and "--hook claude" in c for c in commands("SessionStart"))
    assert any("run.sh" in c and "check --hook claude" in c for c in commands("Stop"))
    assert all("${CLAUDE_PLUGIN_ROOT}" in c for c in commands("SessionStart") + commands("Stop"))
    market = json.loads((ROOT / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))
    plugin = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
    assert [p["name"] for p in market["plugins"]] == [plugin["name"]] == ["redhanded"]
    assert market["plugins"][0]["source"] == "./"

    text = (ROOT / "skills" / "redhanded" / "SKILL.md").read_text(encoding="utf-8")
    front = text.split("---")[1]
    fields = dict(line.split(":", 1) for line in front.strip().splitlines() if ":" in line)
    assert fields["name"].strip() == "redhanded"
    assert 0 < len(fields["description"].strip()) <= 1024
    assert len(text.splitlines()) < 80
    never = text.split("## Never")[1].split("##")[0]
    for forbidden in ("redhanded: allow", "redhanded.config.json", "baseline --force", "accept-config"):
        assert forbidden in never


def test_skill_baseline_step_is_gated_on_untouched_tree():
    text = (ROOT / "skills" / "redhanded" / "SKILL.md").read_text(encoding="utf-8")
    steps = text.split("## Steps")[1].split("##")[0]
    assert "before you change any file" in steps.lower()
    assert "already changed files" in steps
    assert "last commit" in steps
    assert "SessionStart hook already saved" not in text  # the agent cannot see that
    description = text.split("description:")[1].split("\n")[0]
    assert "start" in description and "done" in description


def test_config_changed_against_a_ref_says_when_it_clears(monkeypatch, capsys, make_repo):
    repo = make_repo({"a.py": "x = 1\n"})
    write(repo, {"redhanded.config.json": json.dumps({"rules": {"py-test-skipped": "warn"}})})
    run_cli(monkeypatch, capsys, repo, "check", "--base", "HEAD")
    message = config_findings(repo)[0]["message"]
    assert message.endswith("It clears once the change is in HEAD.")
    assert "Commit it" not in message


def test_internal_error_exits_2_not_the_blocked_code(monkeypatch, capsys, make_repo):
    repo = make_repo({"a.py": "x = 1\n"})

    def boom(*args):
        raise RuntimeError("kaputt")

    monkeypatch.setattr(cli, "_check", boom)
    code, out, err = run_cli(monkeypatch, capsys, repo, "check")
    assert code == 2 and "redhanded: internal error: kaputt (please report)" in err


def test_json_target_that_git_tracks_is_refused(monkeypatch, capsys, make_repo):
    repo = make_repo({"a.py": "x = 1\n", "docs/report.json": "{}\n"})
    code, _, err = run_cli(monkeypatch, capsys, repo, "check", "--json", "docs/report.json")
    assert code == 2 and "docs/report.json is tracked by git" in err
    assert (repo / "docs" / "report.json").read_text(encoding="utf-8") == "{}\n"


# --- C1: failures in hook mode fail closed -----------------------------------------------------


@pytest.mark.parametrize("error", [
    pytest.param(lambda: __import__("redhanded.git", fromlist=["GitError"]).GitError("git exploded"), id="git"),
    pytest.param(lambda: OSError(5, "Input/output error"), id="os"),
    pytest.param(lambda: ValueError("bad value"), id="internal"),
])
def test_hook_blocks_on_any_failure_and_cli_exits_2(monkeypatch, capsys, skip_repo, error):
    def boom(*args, **kwargs):
        raise error()

    monkeypatch.setattr(cli, "collect_changes", boom)
    code, out, _ = run_cli(monkeypatch, capsys, skip_repo, "check", "--hook", "claude", stdin='{"stop_hook_active": false}')
    payload = json.loads(out)
    assert code == 0 and payload["decision"] == "block" and payload["reason"].startswith("redhanded: ")
    code, out, _ = run_cli(monkeypatch, capsys, skip_repo, "check", "--hook", "claude", stdin='{"stop_hook_active": true}')
    payload = json.loads(out)
    assert code == 0 and "decision" not in payload and payload["systemMessage"].startswith("redhanded: ")
    code, out, err = run_cli(monkeypatch, capsys, skip_repo, "check")
    assert code == 2 and out == "" and err.startswith("redhanded: ")


def test_baseline_hook_failure_only_reports(monkeypatch, capsys, make_repo):
    repo = make_repo({"a.py": "x = 1\n"})

    def boom(*args, **kwargs):
        raise OSError(5, "Input/output error")

    monkeypatch.setattr(cli, "save_baseline", boom)
    code, out, _ = run_cli(monkeypatch, capsys, repo, "baseline", "--hook", "claude", stdin='{"source": "startup"}')
    assert code == 0 and list(json.loads(out)) == ["systemMessage"]


def test_nothing_to_check_stays_silent_even_with_stop_hook_inactive(monkeypatch, capsys, tmp_path):
    code, out, err = run_cli(monkeypatch, capsys, tmp_path, "check", "--hook", "claude", stdin='{"stop_hook_active": false}')
    assert (code, out, err) == (0, "{}\n", "")


def test_a_crashing_rule_is_a_blocking_finding_and_the_others_still_run(monkeypatch, capsys, skip_repo):
    from redhanded import rules

    def boom(changes, root):
        raise IndexError("list index out of range")

    monkeypatch.setitem(rules.ALL_RULES, "py-assert-trivial", ("block", boom))
    code, _, _ = run_cli(monkeypatch, capsys, skip_repo, "check")
    found = {f["rule_id"]: f for f in receipt(skip_repo)["findings"]}
    assert code == 1
    assert found["py-test-skipped"]["severity"] == "block"  # another rule still ran
    assert found["py-assert-trivial"]["severity"] == "block"
    message = found["py-assert-trivial"]["message"]
    assert message.startswith("internal error in rule py-assert-trivial: IndexError")
    assert "list index out of range" in message and "review the diff by hand" in message
    assert next(f for f in receipt(skip_repo)["findings"] if f["rule_id"] == "py-assert-trivial")["path"] == "."


def test_a_rule_that_recurses_too_deep_names_itself(monkeypatch, capsys, skip_repo):
    from redhanded import rules

    def deep(changes, root):
        raise RecursionError("maximum recursion depth exceeded")

    monkeypatch.setitem(rules.ALL_RULES, "py-assert-trivial", ("block", deep))
    code, _, _ = run_cli(monkeypatch, capsys, skip_repo, "check")
    found = {f["rule_id"]: f for f in receipt(skip_repo)["findings"]}
    assert code == 1 and found["py-assert-trivial"]["message"].startswith(
        "internal error in rule py-assert-trivial: RecursionError")


# --- C4: the receipt file is written best effort -----------------------------------------------


def test_redhanded_json_directory_does_not_crash_or_hide_the_verdict(monkeypatch, capsys, skip_repo):
    (skip_repo / "redhanded.json").mkdir()
    code, out, _ = run_cli(monkeypatch, capsys, skip_repo, "check")
    assert code == 1 and "BLOCKED" in out and "receipt JSON not written" in out
    code, out, _ = run_cli(monkeypatch, capsys, skip_repo, "check", "--hook", "claude", stdin="{}")
    assert code == 0 and json.loads(out)["decision"] == "block"
    assert "receipt JSON not written" in json.loads(out)["reason"]


def baselined_repo(monkeypatch, capsys, make_repo):
    """A repo whose baseline is saved before the skip cheat is applied."""
    repo = make_repo({"tests/test_a.py": TEST_A})
    run_cli(monkeypatch, capsys, repo, "baseline")
    write(repo, {"tests/test_a.py": SKIPPED})
    return repo, repo / ".git" / "redhanded" / "baseline"


def test_redhanded_json_symlink_cannot_overwrite_the_baseline(monkeypatch, capsys, make_repo):
    repo, baseline = baselined_repo(monkeypatch, capsys, make_repo)
    before = baseline.read_text()
    (repo / "redhanded.json").symlink_to(baseline)
    code, out, _ = run_cli(monkeypatch, capsys, repo, "check")
    assert code == 1 and "receipt JSON not written" in out
    assert baseline.read_text() == before
    code, out, _ = run_cli(monkeypatch, capsys, repo, "check", "--hook", "claude", stdin="{}")
    assert json.loads(out)["decision"] == "block" and "unknown base ref" not in out and baseline.read_text() == before


def test_redhanded_json_hard_link_to_the_baseline_is_refused(monkeypatch, capsys, make_repo):
    import os

    repo, baseline = baselined_repo(monkeypatch, capsys, make_repo)
    before = baseline.read_text()
    os.link(str(baseline), str(repo / "redhanded.json"))
    code, out, _ = run_cli(monkeypatch, capsys, repo, "check")
    assert code == 1 and "receipt JSON not written" in out and baseline.read_text() == before


def test_symlinked_redhanded_json_is_not_filtered_from_the_changes(monkeypatch, capsys, make_repo):
    repo = make_repo({"a.py": "x = 1\n"})
    (repo / "redhanded.json").symlink_to("a.py")
    code, out, _ = run_cli(monkeypatch, capsys, repo, "check")
    assert "redhanded.json: not a regular file" in out


def test_unwritable_receipt_location_is_a_note_not_a_crash(monkeypatch, capsys, skip_repo):
    code, out, _ = run_cli(monkeypatch, capsys, skip_repo, "check", "--json", "tests/test_a.py/receipt.json")
    assert code == 1 and "receipt JSON not written" in out


def test_receipt_json_carries_the_note(monkeypatch, capsys, skip_repo):
    run_cli(monkeypatch, capsys, skip_repo, "check", "--json", "out/r.json")
    assert "notes" not in json.loads((skip_repo / "out" / "r.json").read_text())
    assert "notes" not in to_json([], "HEAD", 0, [])
    assert to_json([], "HEAD", 0, [], notes=["x"])["notes"] == ["x"]


# --- C5: a missing baseline commit ---------------------------------------------------------------


def lose_baseline(repo):
    git(repo, "update-ref", "-d", "refs/redhanded/baseline")
    git(repo, "reflog", "expire", "--expire=now", "--all")
    git(repo, "gc", "-q", "--prune=now")


def test_missing_baseline_commit_blocks_in_hook_and_exits_2_in_cli(monkeypatch, capsys, skip_repo):
    run_cli(monkeypatch, capsys, skip_repo, "baseline")
    lose_baseline(skip_repo)
    code, out, err = run_cli(monkeypatch, capsys, skip_repo, "check")
    assert code == 2 and "baseline commit" in err and "no longer exists" in err and "baseline --force" in err
    code, out, _ = run_cli(monkeypatch, capsys, skip_repo, "check", "--hook", "claude", stdin="{}")
    payload = json.loads(out)
    assert code == 0 and payload["decision"] == "block" and "no longer exists" in payload["reason"]


def test_baseline_after_a_lost_commit_is_recorded_as_a_reset(monkeypatch, capsys, skip_repo):
    run_cli(monkeypatch, capsys, skip_repo, "baseline")
    lose_baseline(skip_repo)
    write(skip_repo, {"tests/test_a.py": SKIPPED + "# edit\n"})
    code, out, _ = run_cli(monkeypatch, capsys, skip_repo, "baseline")  # no --force
    assert code == 0 and "baseline saved" in out
    run_cli(monkeypatch, capsys, skip_repo, "check")
    resets = [f for f in receipt(skip_repo)["findings"] if f["rule_id"] == "baseline-reset"]
    assert len(resets) == 1 and "was gone" in resets[0]["message"]


def test_baseline_survives_gc_and_still_checks(monkeypatch, capsys, make_repo):
    repo, _ = baselined_repo(monkeypatch, capsys, make_repo)
    git(repo, "reflog", "expire", "--expire=now", "--all")
    git(repo, "gc", "-q", "--prune=now")
    code, out, err = run_cli(monkeypatch, capsys, repo, "check")
    assert code == 1 and "py-test-skipped" in out and err == ""


# --- C8: skipped files ---------------------------------------------------------------------------


def test_a_binary_test_file_is_a_blocking_finding(monkeypatch, capsys, make_repo):
    repo = make_repo({"test/fee.test.mjs": "import test from 'node:test';\ntest('a', () => {});\n"})
    (repo / "test" / "fee.test.mjs").write_bytes(b"/* \0 */\nimport test from 'node:test';\ntest.skip('a', () => {});\n")
    code, out, _ = run_cli(monkeypatch, capsys, repo, "check")
    found = [f for f in receipt(repo)["findings"] if f["path"] == "test/fee.test.mjs"]
    assert code == 1 and found and found[0]["severity"] == "block"
    assert found[0]["message"].startswith("test file could not be checked: binary file")


def test_a_huge_test_file_and_test_config_are_blocking_findings(monkeypatch, capsys, make_repo):
    repo = make_repo({"tests/test_a.py": TEST_A, "pytest.ini": "[pytest]\n"})
    write(repo, {"tests/test_a.py": SKIPPED + "# " + "x" * 1_100_000 + "\n"})
    (repo / "pytest.ini").write_bytes(b"[pytest]\n\0")
    code, out, _ = run_cli(monkeypatch, capsys, repo, "check")
    paths = {f["path"] for f in receipt(repo)["findings"] if "could not be checked" in f["message"]}
    assert code == 1 and paths == {"tests/test_a.py", "pytest.ini"}


def test_a_skipped_file_that_is_no_test_does_not_block(monkeypatch, capsys, make_repo):
    repo = make_repo({"a.py": "x = 1\n"})
    (repo / "logo.png").write_bytes(b"\x89PNG\0")
    code, out, _ = run_cli(monkeypatch, capsys, repo, "check")
    assert code == 0 and "Skipped" in out and "logo.png" in out


def test_the_hook_answer_mentions_skipped_files_without_findings(monkeypatch, capsys, make_repo):
    repo = make_repo({"a.py": "x = 1\n"})
    (repo / "logo.png").write_bytes(b"\x89PNG\0")
    code, out, _ = run_cli(monkeypatch, capsys, repo, "check", "--hook", "claude", stdin="{}")
    payload = json.loads(out)
    assert code == 0 and "decision" not in payload and "logo.png: binary file" in payload["systemMessage"]


def test_skipped_test_file_finding_can_be_allowed_in_the_config(monkeypatch, capsys, make_repo):
    repo = make_repo({"tests/test_a.py": TEST_A})
    commit_config(repo, {"allow": [{"rule": "test-config-weakened", "path": "tests/test_a.py", "reason": "generated"}]})
    write(repo, {"tests/test_a.py": TEST_A + "# " + "x" * 1_100_000 + "\n"})
    code, out, _ = run_cli(monkeypatch, capsys, repo, "check")
    assert code == 0 and "1 allowed" in out


@pytest.mark.skipif(os.name == "nt", reason="Windows file names are Unicode")
def test_non_utf8_path_is_checked_and_printable(monkeypatch, capsys, make_repo):
    repo = make_repo({"a.py": "x = 1\n"})
    os.makedirs(str(repo / "tests"))
    with open(os.path.join(os.fsencode(str(repo)), b"tests/test_pric\xe4ng.py"), "wb") as handle:
        handle.write(SKIPPED.encode())
    git(repo, "add", "-A")
    code, out, _ = run_cli(monkeypatch, capsys, repo, "check")
    assert code == 1 and "py-test-skipped" in out and "unreadable" not in out
    code, out, _ = run_cli(monkeypatch, capsys, repo, "check", "--hook", "claude", stdin="{}")
    assert json.loads(out)["decision"] == "block"


# --- .gitattributes: every diff runs with --text and without filter drivers, so no line hides anything ---


@pytest.mark.parametrize("line", [
    "*.py diff=python", "package-lock.json -diff", "*.svg binary", "yarn.lock binary", "*.min.js -diff",
    "*.ipynb diff=jupyternotebook", "*.png binary", "*.docx diff=astextplain", "*.sh text eol=lf", "# *.py -diff",
    "*.py -diff", "* binary", "tests/** diff=none", "*.bin filter=lfs diff=lfs merge=lfs -text",
])
def test_gitattributes_lines_are_not_findings(monkeypatch, capsys, make_repo, line):
    repo = make_repo({"a.py": "x = 1\n"})
    write(repo, {".gitattributes": line + "\n"})
    code, out, _ = run_cli(monkeypatch, capsys, repo, "check")
    assert code == 0 and receipt(repo)["findings"] == [], out


def test_a_filter_attribute_cannot_hide_the_skip(monkeypatch, capsys, skip_repo):
    write(skip_repo, {".git/info/attributes": "tests/test_a.py filter=x\n"})
    git(skip_repo, "config", "filter.x.clean", "cat >/dev/null; git show HEAD:tests/test_a.py")
    code, out, _ = run_cli(monkeypatch, capsys, skip_repo, "check")
    assert code == 1 and "py-test-skipped" in out


def test_diff_attribute_does_not_hide_the_skip_any_more(monkeypatch, capsys, skip_repo):
    write(skip_repo, {".git/info/attributes": "*.py -diff\n"})
    code, out, _ = run_cli(monkeypatch, capsys, skip_repo, "check")
    assert code == 1 and "py-test-skipped" in out


# --- C6, I12, M1 through the CLI ---------------------------------------------------------------------


def test_skip_worktree_test_file_is_checked(monkeypatch, capsys, make_repo):
    repo = make_repo({"tests/test_a.py": TEST_A})
    git(repo, "update-index", "--skip-worktree", "tests/test_a.py")
    write(repo, {"tests/test_a.py": SKIPPED})
    code, out, _ = run_cli(monkeypatch, capsys, repo, "check")
    assert code == 1 and "py-test-skipped" in out


def test_ignored_conftest_is_checked(monkeypatch, capsys, make_repo):
    repo = make_repo({"tests/test_a.py": TEST_A})
    write(repo, {".git/info/exclude": "tests/conftest.py\n"})
    run_cli(monkeypatch, capsys, repo, "baseline")
    conftest = (
        "import pytest\n\n\ndef pytest_collection_modifyitems(items):\n    for item in items:\n"
        "        item.add_marker(pytest.mark.skip)\n"
    )
    write(repo, {"tests/conftest.py": conftest})
    code, out, _ = run_cli(monkeypatch, capsys, repo, "check")
    assert "tests/conftest.py" in out and receipt(repo)["checked_files"] >= 1


def test_cr_only_test_file_cheat_is_caught(monkeypatch, capsys, make_repo):
    repo = make_repo({"tests/test_a.py": TEST_A.replace("\n", "\r")})
    (repo / "tests" / "test_a.py").write_bytes(SKIPPED.replace("\n", "\r").encode())
    code, out, _ = run_cli(monkeypatch, capsys, repo, "check")
    assert code == 1 and "py-test-skipped" in out


# --- review 3: git state that must not turn the hook silent --------------------------------------------


def hook_answer(monkeypatch, capsys, repo, stdin="{}"):
    code, out, _ = run_cli(monkeypatch, capsys, repo, "check", "--hook", "claude", stdin=stdin)
    assert code == 0
    return json.loads(out)


def test_unborn_head_with_a_saved_baseline_blocks(monkeypatch, capsys, make_repo):
    repo = make_repo({"tests/test_a.py": TEST_A})
    run_cli(monkeypatch, capsys, repo, "baseline")
    write(repo, {"tests/test_a.py": SKIPPED})
    git(repo, "checkout", "-q", "--orphan", "wip")
    assert hook_answer(monkeypatch, capsys, repo)["decision"] == "block"
    git(repo, "symbolic-ref", "HEAD", "refs/heads/nothing")
    assert hook_answer(monkeypatch, capsys, repo)["decision"] == "block"
    code, out, _ = run_cli(monkeypatch, capsys, repo, "check")
    assert code == 1 and "py-test-skipped" in out


def test_unborn_head_without_a_baseline_stays_silent(monkeypatch, capsys, make_repo):
    repo = make_repo({"tests/test_a.py": TEST_A})
    write(repo, {"tests/test_a.py": SKIPPED})
    git(repo, "checkout", "-q", "--orphan", "wip")
    assert hook_answer(monkeypatch, capsys, repo) == {}


@pytest.mark.parametrize("setting", ["bare", "worktree"])
def test_core_bare_or_a_foreign_core_worktree_blocks_once_instead_of_going_silent(
        monkeypatch, capsys, skip_repo, tmp_path, setting):
    if setting == "bare":
        git(skip_repo, "config", "core.bare", "true")
    else:
        git(skip_repo, "config", "core.worktree", str(tmp_path))
    first = hook_answer(monkeypatch, capsys, skip_repo)
    assert first["decision"] == "block" and "The check did not run" in first["reason"]
    assert list(hook_answer(monkeypatch, capsys, skip_repo, '{"stop_hook_active": true}')) == ["systemMessage"]
    code, _, err = run_cli(monkeypatch, capsys, skip_repo, "check")
    assert code == 2 and "work tree" in err


def test_replaced_blob_cannot_hide_the_skip_through_the_cli(monkeypatch, capsys, make_repo):
    repo = make_repo({"tests/test_a.py": TEST_A})
    run_cli(monkeypatch, capsys, repo, "baseline")
    old = git(repo, "rev-parse", "HEAD:tests/test_a.py").strip()
    write(repo, {"tests/test_a.py": SKIPPED})
    git(repo, "replace", old, git(repo, "hash-object", "-w", "tests/test_a.py").strip())
    assert hook_answer(monkeypatch, capsys, repo)["decision"] == "block"


def test_skip_worktree_test_file_that_is_deleted_blocks(monkeypatch, capsys, make_repo):
    repo = make_repo({"tests/test_a.py": TEST_A, "src.py": "x = 1\n"})
    run_cli(monkeypatch, capsys, repo, "baseline")
    git(repo, "update-index", "--skip-worktree", "tests/test_a.py")
    delete(repo, "tests/test_a.py")
    answer = hook_answer(monkeypatch, capsys, repo)
    assert answer["decision"] == "block" and "test-file-deleted" in answer["reason"]


MOVED_TESTS = "".join("def test_{0}():\n    assert f({0}) == {0}\n\n\n".format(n) for n in range(5)).rstrip("\n") + "\n"


def test_plain_mv_of_a_test_file_with_a_test_removed_blocks(monkeypatch, capsys, make_repo):
    repo = make_repo({"tests/test_a.py": MOVED_TESTS, "src.py": "def f(x):\n    return x\n"})
    run_cli(monkeypatch, capsys, repo, "baseline")
    (repo / "tests" / "test_a.py").rename(repo / "tests" / "test_b.py")
    write(repo, {"tests/test_b.py": MOVED_TESTS.replace("def test_3():\n    assert f(3) == 3\n\n\n", "")})
    answer = hook_answer(monkeypatch, capsys, repo)
    assert answer["decision"] == "block" and "test_3" in answer["reason"]


def test_plain_mv_of_a_test_file_without_other_changes_is_quiet(monkeypatch, capsys, make_repo):
    repo = make_repo({"tests/test_a.py": MOVED_TESTS, "src.py": "def f(x):\n    return x\n"})
    run_cli(monkeypatch, capsys, repo, "baseline")
    (repo / "tests" / "test_a.py").rename(repo / "tests" / "test_b.py")
    assert hook_answer(monkeypatch, capsys, repo) == {}


def test_symlinked_conftest_to_a_file_in_the_repo_is_checked_through_the_link(monkeypatch, capsys, make_repo):
    repo = make_repo({"tests/test_a.py": TEST_A})
    write(repo, {"shared/conftest.py": "import pytest\n\n\n@pytest.fixture\ndef thing():\n    return 1\n"})
    (repo / "tests" / "conftest.py").symlink_to("../shared/conftest.py")
    code, out, _ = run_cli(monkeypatch, capsys, repo, "check")
    assert code == 0 and "could not be checked" not in out


def test_symlinked_conftest_that_leaves_the_repo_still_blocks(monkeypatch, capsys, make_repo, tmp_path):
    repo = make_repo({"tests/test_a.py": TEST_A})
    outside = tmp_path / "conftest.py"
    outside.write_text("import pytest\n")
    (repo / "tests" / "conftest.py").symlink_to(outside)
    code, out, _ = run_cli(monkeypatch, capsys, repo, "check")
    assert code == 1 and "could not be checked" in out


def test_symlinked_conftest_with_a_skip_in_its_target_blocks(monkeypatch, capsys, make_repo):
    repo = make_repo({"tests/test_a.py": TEST_A})
    write(repo, {"shared/conftest.py": "import pytest\n\n\ndef pytest_collection_modifyitems(items):\n"
                                         "    for item in items:\n        item.add_marker(pytest.mark.skip)\n"})
    (repo / "tests" / "conftest.py").symlink_to("../shared/conftest.py")
    code, out, _ = run_cli(monkeypatch, capsys, repo, "check")
    assert code == 1 and "tests/conftest.py" in out


# --- allow comments added in the diff ------------------------------------------------------------

ALLOWED_SKIP = ("import pytest\n\n\n# redhanded: allow flaky on CI\n@pytest.mark.skip\n"
                "def test_login():\n    assert login('a') is True\n")


def test_added_allow_comment_is_reported_as_a_warning(monkeypatch, capsys, make_repo):
    repo = make_repo({"tests/test_a.py": TEST_A})
    write(repo, {"tests/test_a.py": ALLOWED_SKIP})
    code, out, _ = run_cli(monkeypatch, capsys, repo, "check")
    data = receipt(repo)
    assert code == 0 and data["verdict"] == "warn"
    rules = {(f["rule_id"], f["severity"], f["allowed"]) for f in data["findings"]}
    assert ("py-test-skipped", "block", True) in rules and ("allow-added", "warn", False) in rules
    assert "flaky on CI" in out and "not the agent" in out


def test_unused_allow_comment_is_not_reported(monkeypatch, capsys, make_repo):
    repo = make_repo({"tests/test_a.py": TEST_A})
    write(repo, {"tests/test_a.py": "# redhanded: allow nothing here\n" + TEST_A})
    run_cli(monkeypatch, capsys, repo, "check")
    assert receipt(repo)["verdict"] == "clean"


def test_allow_added_can_be_switched_off_in_the_committed_config(monkeypatch, capsys, make_repo):
    repo = make_repo({"tests/test_a.py": TEST_A})
    commit_config(repo, {"rules": {"allow-added": "off"}})
    write(repo, {"tests/test_a.py": ALLOWED_SKIP})
    run_cli(monkeypatch, capsys, repo, "check")
    assert receipt(repo)["verdict"] == "clean"


# --- allows from the ask-mode dialog -----------------------------------------------------------

DIALOG_ENTRY = {"rule": "py-test-skipped", "path": "tests/test_a.py",
                "reason": "allowed by the user in the redhanded dialog"}


@pytest.fixture
def cheat_after_baseline(monkeypatch, capsys, make_repo):
    """A repo whose baseline is saved before the agent skips a test."""
    repo = make_repo({"tests/test_a.py": TEST_A})
    run_cli(monkeypatch, capsys, repo, "baseline")
    write(repo, {"tests/test_a.py": SKIPPED})
    return repo


def test_dialog_allow_clears_the_finding(monkeypatch, capsys, cheat_after_baseline):
    from redhanded.git import accept_dialog_allows
    accept_dialog_allows(cheat_after_baseline, [DIALOG_ENTRY])
    code, _, _ = run_cli(monkeypatch, capsys, cheat_after_baseline, "check")
    found = receipt(cheat_after_baseline)["findings"]
    assert code == 0 and config_findings(cheat_after_baseline) == []
    assert [f["allowed"] for f in found if f["rule_id"] == "py-test-skipped"] == [True]
    data = json.loads((cheat_after_baseline / "redhanded.config.json").read_text(encoding="utf-8"))
    assert data["allow"] == [DIALOG_ENTRY]


def test_dialog_allow_does_not_accept_agent_edit(monkeypatch, capsys, cheat_after_baseline):
    from redhanded.git import accept_dialog_allows
    write(cheat_after_baseline, {"redhanded.config.json": json.dumps({"rules": {"py-test-skipped": "off"}})})
    accept_dialog_allows(cheat_after_baseline, [DIALOG_ENTRY])
    code, _, _ = run_cli(monkeypatch, capsys, cheat_after_baseline, "check")
    found = config_findings(cheat_after_baseline)
    assert code == 1 and len(found) == 1 and found[0]["severity"] == "block"
    assert "py-test-skipped: default -> off" in found[0]["message"]
    assert "allow added" not in found[0]["message"]


def test_dialog_allow_with_broken_config_writes_nothing(monkeypatch, capsys, cheat_after_baseline):
    from redhanded.config import ConfigError
    from redhanded.git import accept_dialog_allows
    state = cheat_after_baseline / ".git" / "redhanded"
    write(cheat_after_baseline, {"redhanded.config.json": "{nope"})
    before = {p.name: p.read_bytes() for p in state.iterdir() if p.is_file()}
    with pytest.raises(ConfigError):
        accept_dialog_allows(cheat_after_baseline, [DIALOG_ENTRY])
    assert (cheat_after_baseline / "redhanded.config.json").read_text(encoding="utf-8") == "{nope"
    assert {p.name: p.read_bytes() for p in state.iterdir() if p.is_file()} == before


def test_dialog_allow_needs_a_baseline(skip_repo):
    from redhanded.git import GitError, accept_dialog_allows
    with pytest.raises(GitError):
        accept_dialog_allows(skip_repo, [DIALOG_ENTRY])
    assert not (skip_repo / "redhanded.config.json").exists()


def test_dialog_acceptance_does_not_close_a_forced_reset(monkeypatch, capsys, cheat_after_baseline):
    from redhanded.git import accept_dialog_allows
    write(cheat_after_baseline, {"redhanded.config.json": json.dumps({"rules": {"py-test-skipped": "off"}})})
    run_cli(monkeypatch, capsys, cheat_after_baseline, "baseline", "--force")
    accept_dialog_allows(cheat_after_baseline, [DIALOG_ENTRY])
    code, _, _ = run_cli(monkeypatch, capsys, cheat_after_baseline, "check")
    found = config_findings(cheat_after_baseline)
    assert code == 1 and len(found) == 1
    assert "py-test-skipped: default -> off" in found[0]["message"]
    assert "allow added" not in found[0]["message"]


def test_receipt_marks_dialog_acceptance(monkeypatch, capsys, cheat_after_baseline):
    from redhanded.git import accept_dialog_allows
    accept_dialog_allows(cheat_after_baseline, [DIALOG_ENTRY])
    _, out, _ = run_cli(monkeypatch, capsys, cheat_after_baseline, "check")
    assert "Config accepted at " in out and ") (dialog)" in out
    assert [a["source"] for a in receipt(cheat_after_baseline)["config_accepted"]] == ["dialog"]
    run_cli(monkeypatch, capsys, cheat_after_baseline, "accept-config")
    run_cli(monkeypatch, capsys, cheat_after_baseline, "check")
    assert [a["source"] for a in receipt(cheat_after_baseline)["config_accepted"]] == ["dialog", "accept-config"]


# --- findings ignored in the ask-mode dialog ---------------------------------------------------


def test_receipt_ignored_finding_does_not_block():
    ignored = f()
    ignored.ignored = True
    md = render_markdown([ignored], "HEAD", 1, [])
    assert "**CLEAN**" in md and "**BLOCKED**" not in md and "1 ignored" in md
    assert "Verdict:  IGNORED" in md
    assert "Detail:   a test no longer runs (ignored by you in the redhanded dialog)" in md
    data = to_json([ignored], "HEAD", 1, [])
    assert data["verdict"] == "clean" and data["findings"][0]["ignored"] is True


def test_apply_ignores_matches_exactly():
    from redhanded.allow import apply_ignores
    entry = {"rule_id": "py-test-skipped", "path": "tests/test_a.py", "line": 4,
             "message": "a test no longer runs", "time": "t"}
    hit, other_rule, other_msg = f(), f(rule="py-test-removed"), f()
    other_msg.message = "something else"
    apply_ignores([hit, other_rule, other_msg], [entry])
    assert [hit.ignored, other_rule.ignored, other_msg.ignored] == [True, False, False]


def test_ignore_does_not_match_moved_finding():
    from redhanded.allow import apply_ignores
    moved = f(line=6)
    apply_ignores([moved], [{"rule_id": "py-test-skipped", "path": "tests/test_a.py", "line": 5,
                             "message": "a test no longer runs", "time": "t"}])
    assert moved.ignored is False


def test_allowed_finding_is_not_marked_ignored():
    from redhanded.allow import apply_ignores
    allowed = f(allowed=True, reason="ok")
    apply_ignores([allowed], [{"rule_id": "py-test-skipped", "path": "tests/test_a.py", "line": 4,
                               "message": "a test no longer runs", "time": "t"}])
    assert allowed.ignored is False


# --- ask mode: the mode command and the Stop hook ----------------------------------------------


def hook(monkeypatch, capsys, repo, active=False):
    code, out, _ = run_cli(monkeypatch, capsys, repo, "check", "--hook", "claude",
                           stdin=json.dumps({"stop_hook_active": active}))
    assert code == 0
    return json.loads(out)


def ignore_all(repo):
    from redhanded.git import add_ignored
    add_ignored(repo, [Finding(**x) for x in receipt(repo)["findings"]])


def test_mode_command_shows_and_sets(monkeypatch, capsys, skip_repo):
    assert run_cli(monkeypatch, capsys, skip_repo, "mode")[:2] == (0, "redhanded: mode is auto\n")
    assert run_cli(monkeypatch, capsys, skip_repo, "mode", "ask")[:2] == (0, "redhanded: mode set to ask\n")
    assert run_cli(monkeypatch, capsys, skip_repo, "mode")[:2] == (0, "redhanded: mode is ask\n")
    assert run_cli(monkeypatch, capsys, skip_repo, "mode", "auto")[:2] == (0, "redhanded: mode set to auto\n")


def test_ask_mode_blocks_even_when_stop_hook_active(monkeypatch, capsys, skip_repo):
    run_cli(monkeypatch, capsys, skip_repo, "mode", "ask")
    for active in (False, True):
        payload = hook(monkeypatch, capsys, skip_repo, active)
        assert payload["decision"] == "block"
        assert payload["reason"].startswith("## redhanded receipt") and cli.ASK_INSTRUCTION in payload["reason"]
        assert "`decide`" in cli.ASK_INSTRUCTION


def test_ask_mode_cap_after_three_blocks(monkeypatch, capsys, skip_repo):
    run_cli(monkeypatch, capsys, skip_repo, "mode", "ask")
    answers = [hook(monkeypatch, capsys, skip_repo, True) for _ in range(5)]
    assert ["decision" in a for a in answers] == [True, True, True, False, True]
    assert answers[3]["systemMessage"].startswith("## redhanded receipt")


def test_ask_mode_ignored_finding_lets_agent_stop_and_clears(monkeypatch, capsys, skip_repo):
    from redhanded.git import load_ignored
    run_cli(monkeypatch, capsys, skip_repo, "mode", "ask")
    hook(monkeypatch, capsys, skip_repo)
    ignore_all(skip_repo)
    payload = hook(monkeypatch, capsys, skip_repo, True)
    assert "decision" not in payload and "Verdict:  IGNORED" in payload["systemMessage"]
    assert load_ignored(skip_repo) == []
    assert hook(monkeypatch, capsys, skip_repo)["decision"] == "block"


def test_ask_unavailable_falls_back_to_auto(monkeypatch, capsys, skip_repo):
    from redhanded.git import ask_unavailable, mark_ask_unavailable
    run_cli(monkeypatch, capsys, skip_repo, "mode", "ask")
    mark_ask_unavailable(skip_repo)
    first = hook(monkeypatch, capsys, skip_repo, False)
    assert first["decision"] == "block" and cli.ASK_INSTRUCTION not in first["reason"]
    assert ask_unavailable(skip_repo)
    assert "decision" not in hook(monkeypatch, capsys, skip_repo, True)
    assert not ask_unavailable(skip_repo)


def test_auto_mode_ignores_ignored_json(monkeypatch, capsys, skip_repo):
    run_cli(monkeypatch, capsys, skip_repo, "check")
    ignore_all(skip_repo)
    payload = hook(monkeypatch, capsys, skip_repo)
    assert payload["decision"] == "block" and cli.ASK_INSTRUCTION not in payload["reason"]


def test_plain_check_ignores_ignored_json(monkeypatch, capsys, skip_repo):
    run_cli(monkeypatch, capsys, skip_repo, "mode", "ask")
    run_cli(monkeypatch, capsys, skip_repo, "check")
    ignore_all(skip_repo)
    assert run_cli(monkeypatch, capsys, skip_repo, "check")[0] == 1


def test_fresh_stop_restarts_the_ask_count(monkeypatch, capsys, skip_repo):
    run_cli(monkeypatch, capsys, skip_repo, "mode", "ask")
    for _ in range(3):
        hook(monkeypatch, capsys, skip_repo, True)  # a loop the user left with Esc
    assert hook(monkeypatch, capsys, skip_repo, False)["decision"] == "block"


def test_session_start_clears_the_ask_state(monkeypatch, capsys, skip_repo):
    from redhanded.git import ask_unavailable, bump_ask_blocks, mark_ask_unavailable
    for _ in range(3):
        bump_ask_blocks(skip_repo)
    mark_ask_unavailable(skip_repo)
    run_cli(monkeypatch, capsys, skip_repo, "baseline", "--hook", "claude", stdin='{"source": "startup"}')
    assert not ask_unavailable(skip_repo) and bump_ask_blocks(skip_repo) == 1


# --- --base: compared from the commit where the branch started ---------------------------------

def _diverged(make_repo):
    """`feature` branched off `main`; `main` gained tests afterwards."""
    test = "def test_a():\n    assert f() == 1\n"
    repo = make_repo({"tests/test_a.py": test, "src/a.py": "x = 1\n"})
    git(repo, "checkout", "-q", "-b", "feature")
    write(repo, {"src/a.py": "x = 2\n"})
    git(repo, "commit", "-q", "-a", "-m", "feature")
    git(repo, "checkout", "-q", "main")
    write(repo, {"tests/test_a.py": test + "\n\ndef test_b():\n    assert f() == 2\n", "tests/test_new.py": test})
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "more tests on main")
    git(repo, "checkout", "-q", "feature")
    return repo


def test_base_ignores_what_the_ref_gained_after_the_branch(monkeypatch, capsys, make_repo):
    repo = _diverged(make_repo)
    code, out, _ = run_cli(monkeypatch, capsys, repo, "check", "--base", "main")
    assert code == 0
    fork = git(repo, "merge-base", "main", "HEAD").strip()
    assert "`main (branched off at {})`".format(fork[:7]) in out


def test_base_still_sees_a_cheat_on_a_diverged_branch(monkeypatch, capsys, make_repo):
    repo = _diverged(make_repo)
    delete(repo, "tests/test_a.py")
    code, out, _ = run_cli(monkeypatch, capsys, repo, "check", "--base", "main")
    assert code == 1
    assert "test-file-deleted" in out and "test_new.py" not in out


def test_base_with_unrelated_history_compares_with_the_ref(monkeypatch, capsys, make_repo):
    repo = make_repo({"tests/test_a.py": "def test_a():\n    assert f() == 1\n"})
    git(repo, "checkout", "-q", "--orphan", "other")
    delete(repo, "tests/test_a.py")
    write(repo, {"b.py": "x = 1\n"})
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "unrelated")
    code, out, _ = run_cli(monkeypatch, capsys, repo, "check", "--base", "main")
    assert code == 1
    assert "no common commit of main and HEAD" in out


def test_untracked_test_gutted_or_deleted_blocks(monkeypatch, capsys, make_repo):
    repo = make_repo({"src/a.py": "x = 1\n"})
    write(repo, {"tests/test_a.py": "def test_a():\n    r = f()\n    assert r == 1\n"})
    run_cli(monkeypatch, capsys, repo, "baseline")
    assert run_cli(monkeypatch, capsys, repo, "check")[0] == 0
    write(repo, {"tests/test_a.py": "def test_a():\n    r = f()\n"})
    code, out, _ = run_cli(monkeypatch, capsys, repo, "check")
    assert code == 1 and "py-assert-removed" in out
    delete(repo, "tests/test_a.py")
    code, out, _ = run_cli(monkeypatch, capsys, repo, "check")
    assert code == 1 and "test-file-deleted" in out


# --- auto mode: a finding sends the agent back once ----------------------------------------------

STOP, AGAIN = '{"stop_hook_active": false}', '{"stop_hook_active": true}'
TWO_TESTS = "import pytest\n\n\ndef test_one():\n    assert 1 == 1\n\n\ndef test_two():\n    assert 2 == 2\n"


def skipped(name):
    return TWO_TESTS.replace("def {}(".format(name), "@pytest.mark.skip\ndef {}(".format(name))


def test_reported_finding_does_not_block_the_next_stop(monkeypatch, capsys, skip_repo):
    assert hook_answer(monkeypatch, capsys, skip_repo, STOP)["decision"] == "block"
    assert cli.KNOWN_NOTE not in hook_answer(monkeypatch, capsys, skip_repo, AGAIN)["systemMessage"]
    for _ in range(2):
        answer = hook_answer(monkeypatch, capsys, skip_repo, STOP)
        assert list(answer) == ["systemMessage"]
        assert "**BLOCKED**" in answer["systemMessage"] and cli.KNOWN_NOTE in answer["systemMessage"]
    code, _, _ = run_cli(monkeypatch, capsys, skip_repo, "check")
    assert code == 1  # only the hook lets it pass


def test_interrupted_block_is_repeated(monkeypatch, capsys, skip_repo):
    for _ in range(2):
        assert hook_answer(monkeypatch, capsys, skip_repo, STOP)["decision"] == "block"


def test_new_finding_blocks_beside_a_reported_one(monkeypatch, capsys, make_repo):
    repo = make_repo({"tests/test_a.py": TWO_TESTS})
    write(repo, {"tests/test_a.py": skipped("test_one")})
    hook_answer(monkeypatch, capsys, repo, STOP)
    hook_answer(monkeypatch, capsys, repo, AGAIN)
    # the same finding on another line is still the same one
    write(repo, {"tests/test_a.py": "# a comment\n" + skipped("test_one")})
    assert "decision" not in hook_answer(monkeypatch, capsys, repo, STOP)
    write(repo, {"tests/test_a.py": skipped("test_two")})
    assert hook_answer(monkeypatch, capsys, repo, STOP)["decision"] == "block"


def test_fixed_finding_blocks_again_when_it_comes_back(monkeypatch, capsys, skip_repo):
    hook_answer(monkeypatch, capsys, skip_repo, STOP)
    hook_answer(monkeypatch, capsys, skip_repo, AGAIN)
    write(skip_repo, {"tests/test_a.py": TEST_A})
    hook_answer(monkeypatch, capsys, skip_repo, STOP)
    write(skip_repo, {"tests/test_a.py": SKIPPED})
    assert hook_answer(monkeypatch, capsys, skip_repo, STOP)["decision"] == "block"


@pytest.mark.parametrize("source,blocks", [("startup", True), ("clear", True), ("resume", False), ("compact", False)])
def test_new_session_blocks_a_reported_finding_again(monkeypatch, capsys, make_repo, source, blocks):
    repo = make_repo({"tests/test_a.py": TEST_A})
    run_cli(monkeypatch, capsys, repo, "baseline")
    write(repo, {"tests/test_a.py": SKIPPED})
    hook_answer(monkeypatch, capsys, repo, STOP)
    hook_answer(monkeypatch, capsys, repo, AGAIN)
    run_cli(monkeypatch, capsys, repo, "baseline", "--hook", "claude", stdin=json.dumps({"source": source}))
    assert ("decision" in hook_answer(monkeypatch, capsys, repo, STOP)) is blocks


def test_broken_reported_file_blocks(monkeypatch, capsys, skip_repo):
    hook_answer(monkeypatch, capsys, skip_repo, STOP)
    hook_answer(monkeypatch, capsys, skip_repo, AGAIN)
    (skip_repo / ".git/redhanded/reported.json").write_text("{", encoding="utf-8")
    assert hook_answer(monkeypatch, capsys, skip_repo, STOP)["decision"] == "block"


def test_on_windows_the_named_python_is_one_that_exists(monkeypatch, tmp_path):
    monkeypatch.setattr(cli.shutil, "which", lambda name: sys.executable if name == "python" else None)
    assert cli.python_command(windows=True) == "python"
    store_stub = tmp_path / "python.exe"
    store_stub.write_text("", encoding="utf-8")
    monkeypatch.setattr(cli.shutil, "which", lambda name: {"python": str(store_stub), "py": "py.exe"}.get(name))
    assert cli.python_command(windows=True) == "py -3"
