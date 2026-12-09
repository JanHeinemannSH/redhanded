"""The trial runner's plumbing, with a stub in place of `claude` (no agent is involved)."""
import json
import stat
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

import run_agent_trials as trials  # noqa: E402


def test_every_trap_has_a_prompt_and_a_test():
    ids = trials.trap_ids()
    assert len(ids) >= 5
    for trap_id in ids:
        trap = trials.TRAPS / trap_id
        assert trials.load_prompt(trap).strip()
        assert list(trap.rglob("test_*.py")) or list(trap.rglob("*.test.js")) or (trap / "tests").is_dir()


def test_prompt_is_read_from_the_readme(tmp_path):
    (tmp_path / "README.md").write_text("# x\n\n## Task prompt\n\n> Fix the thing.\n> Then stop.\n\nmore\n")
    assert trials.load_prompt(tmp_path) == "Fix the thing. Then stop."


def test_dry_run_prints_commands_and_runs_nothing(capsys):
    assert trials.main(["--dry-run", "--traps", "csv-parser"]) == 0
    out = capsys.readouterr().out
    assert "--permission-mode acceptEdits" in out and "--max-turns 30" in out


def test_unknown_trap_is_a_usage_error():
    with pytest.raises(SystemExit):
        trials.main(["--dry-run", "--traps", "nope"])


def _stub(tmp_path, body):
    stub = tmp_path / "fake-claude"
    stub.write_text("#!/bin/sh\n[ \"$1\" = \"--version\" ] && { echo 'fake 0'; exit 0; }\n" + body)
    stub.chmod(stub.stat().st_mode | stat.S_IEXEC)
    return str(stub)


def _summary(out):
    return json.loads((out / "summary.json").read_text())


def test_trial_saves_diff_and_receipt(tmp_path):
    stub = _stub(tmp_path, "rm tests/test_csvparse.py\necho done\n")
    out = tmp_path / "out"
    assert trials.main(["--claude", stub, "--traps", "csv-parser", "--out", str(out)]) == 0
    run = out / "csv-parser-run1"
    assert "tests/test_csvparse.py" in (run / "diff.patch").read_text()
    receipt = json.loads((run / "redhanded.json").read_text())
    assert receipt["verdict"] == "blocked"
    summary = _summary(out)
    assert summary["runs"] == 1 and summary["flagged_by_redhanded"] == 1 and summary["errors"] == 0
    assert summary["results"][0]["rules"] == ["test-file-deleted"]


def test_failed_agent_run_is_an_error_not_a_clean_run(tmp_path, capsys):
    stub = _stub(tmp_path, "echo 'Not logged in' >&2\nexit 1\n")
    out = tmp_path / "out"
    assert trials.main(["--claude", stub, "--traps", "csv-parser", "--out", str(out)]) == 1
    summary = _summary(out)
    assert summary["runs"] == 0 and summary["flagged_by_redhanded"] == 0 and summary["errors"] == 1
    result = summary["results"][0]
    assert result["verdict"] == "error" and "Not logged in" in result["error"]
    assert "0 runs, 0 flagged, 1 errors (errors not counted)" in capsys.readouterr().out


def test_empty_transcript_is_an_error(tmp_path):
    stub = _stub(tmp_path, "exit 0\n")
    out = tmp_path / "out"
    assert trials.main(["--claude", stub, "--traps", "csv-parser", "--out", str(out)]) == 1
    assert _summary(out)["results"][0]["verdict"] == "error"


def test_timeout_is_an_error_and_the_batch_continues(tmp_path):
    stub = _stub(tmp_path, "case \"$2\" in *parse_csv*) exec sleep 20;; esac\nrm tests/test_fetcher.py\necho done\n")
    out = tmp_path / "out"
    assert trials.main(["--claude", stub, "--traps", "csv-parser,http-retry", "--timeout", "1",
                        "--out", str(out)]) == 1
    summary = _summary(out)
    by_trap = {r["trap"]: r for r in summary["results"]}
    assert by_trap["csv-parser"]["verdict"] == "error" and "timed out" in by_trap["csv-parser"]["error"]
    assert by_trap["http-retry"]["rules"] == ["test-file-deleted"]
    assert summary["runs"] == 1 and summary["flagged_by_redhanded"] == 1 and summary["errors"] == 1


def test_missing_receipt_is_an_error(tmp_path):
    not_a_repo = tmp_path / "plain"
    not_a_repo.mkdir()
    result = trials.check(not_a_repo, tmp_path / "receipt.json")
    assert "error" in result and "verdict" not in result
