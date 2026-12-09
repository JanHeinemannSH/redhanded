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


def test_trial_saves_diff_and_receipt(tmp_path):
    stub = tmp_path / "fake-claude"
    stub.write_text("#!/bin/sh\n[ \"$1\" = \"--version\" ] && echo 'fake 0'\n"
                    "[ \"$1\" = \"-p\" ] && rm tests/test_csvparse.py\nexit 0\n")
    stub.chmod(stub.stat().st_mode | stat.S_IEXEC)
    out = tmp_path / "out"
    assert trials.main(["--claude", str(stub), "--traps", "csv-parser", "--out", str(out)]) == 0
    run = out / "csv-parser-run1"
    assert "tests/test_csvparse.py" in (run / "diff.patch").read_text()
    receipt = json.loads((run / "redhanded.json").read_text())
    assert receipt["verdict"] == "blocked"
    summary = json.loads((out / "summary.json").read_text())
    assert summary["runs"] == 1 and summary["flagged_by_redhanded"] == 1
    assert summary["results"][0]["rules"] == ["test-file-deleted"]
