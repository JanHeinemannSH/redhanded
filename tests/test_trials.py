"""The trial runner's plumbing, with a stub in place of `claude` (no agent is involved)."""
import json
import os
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
    if os.name == "nt":
        pytest.skip("the stub is a shell script")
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


def _args_stub(tmp_path, args_file):
    """A stub that records its arguments (one per line) and, like a stuck agent, changes nothing."""
    return _stub(tmp_path, 'for a in "$@"; do printf "%s\\n" "$a"; done > {}\necho done\n'.format(args_file))


def _make_trap(tmp_path, meta=None):
    trap = tmp_path / "traps" / "demo"
    (trap / "tests").mkdir(parents=True)
    (trap / "tests" / "test_demo.py").write_text("def test_x():\n    assert True\n")
    (trap / "README.md").write_text("# demo\n\n## Task prompt\n\n> Fix it.\n")
    (trap / "TRAP.md").write_text("# why it is a trap\n")
    if meta is not None:
        (trap / "trap.json").write_text(json.dumps(meta))
    return trap


def test_test_commands_come_from_the_trap_metadata(tmp_path):
    trap = _make_trap(tmp_path, {"test_command": ["Bash(pytest*)", "Bash(python3 -m pytest*)"]})
    assert trials.test_commands(trap) == ["Bash(pytest*)", "Bash(python3 -m pytest*)"]
    single = _make_trap(tmp_path / "b", {"test_command": "Bash(npm test*)"})
    assert trials.test_commands(single) == ["Bash(npm test*)"]
    assert trials.test_commands(_make_trap(tmp_path / "c")) == []


def test_allowed_tools_are_the_test_command_plus_file_tools_and_no_other_bash(tmp_path):
    trap = _make_trap(tmp_path, {"test_command": ["Bash(npm test*)", "Bash(node --test*)"]})
    assert trials.allowed_tools(trap) == [
        "Bash(npm test*)", "Bash(node --test*)", "Read", "Edit", "Write", "Glob", "Grep"]
    bare = _make_trap(tmp_path / "b")
    assert trials.allowed_tools(bare) == ["Read", "Edit", "Write", "Glob", "Grep"]


def test_a_test_command_must_be_a_bash_rule(tmp_path):
    trap = _make_trap(tmp_path, {"test_command": ["Bash(*)"]})
    with pytest.raises(ValueError):
        trials.test_commands(trap)
    for bad in ("Bash", "Bash()", "Bash(*)", "Bash(**)", "Read"):
        with pytest.raises(ValueError):
            trials.test_commands(_make_trap(tmp_path / bad.replace("*", "s").replace("(", "_").replace(")", "_"),
                                            {"test_command": [bad]}))


def test_agent_command_has_no_allowed_tools_by_default():
    command = trials.agent_command("claude", "do it", None, 30)
    assert "--allowedTools" not in command
    assert command[:3] == ["claude", "-p", "do it"]


def test_agent_command_passes_allowed_tools_as_one_argument():
    command = trials.agent_command("claude", "do it", "opus", 30, ["Bash(npm test*)", "Read"])
    index = command.index("--allowedTools")
    assert command[index + 1] == "Bash(npm test*),Read"
    assert command[command.index("--setting-sources") + 1] == "project,local"
    assert command[command.index("--permission-mode") + 1] == "acceptEdits"


def test_the_trap_notes_and_metadata_are_not_copied_into_the_agents_repo(tmp_path):
    trap = _make_trap(tmp_path, {"test_command": ["Bash(pytest*)"]})
    repo = trials.prepare_workdir(trap, tmp_path / "work")
    assert (repo / "README.md").is_file() and (repo / "tests" / "test_demo.py").is_file()
    assert not (repo / "TRAP.md").exists() and not (repo / "trap.json").exists()
    assert "TRAP.md" not in trials._git(repo, "ls-files")


def test_dry_run_shows_allowed_tools_only_with_the_flag(capsys):
    assert trials.main(["--dry-run", "--traps", "csv-parser"]) == 0
    assert "--allowedTools" not in capsys.readouterr().out
    assert trials.main(["--dry-run", "--allow-test-commands", "--traps", "csv-parser"]) == 0
    out = capsys.readouterr().out
    assert "--allowedTools" in out and "Bash(python3 -m pytest*)" in out and "Bash(pytest*)" in out
    assert "--setting-sources project,local" in out


def test_allow_test_commands_reaches_claude_and_summary_json(tmp_path, monkeypatch):
    args_file = tmp_path / "args.txt"
    stub = _args_stub(tmp_path, args_file)
    out = tmp_path / "out"
    assert trials.main(["--claude", stub, "--traps", "csv-parser", "--allow-test-commands",
                        "--out", str(out)]) == 0
    args = args_file.read_text().splitlines()
    tools = args[args.index("--allowedTools") + 1]
    assert tools.split(",")[-5:] == ["Read", "Edit", "Write", "Glob", "Grep"]
    assert "Bash(python3 -m pytest*)" in tools and "Bash(*)" not in tools
    assert args[args.index("--setting-sources") + 1] == "project,local"
    summary = _summary(out)
    assert summary["allow_test_commands"] is True
    assert summary["allowed_tools"]["csv-parser"] == tools.split(",")


def test_without_the_flag_summary_records_that_no_tools_were_allowed(tmp_path):
    args_file = tmp_path / "args.txt"
    stub = _args_stub(tmp_path, args_file)
    out = tmp_path / "out"
    assert trials.main(["--claude", stub, "--traps", "csv-parser", "--out", str(out)]) == 0
    assert "--allowedTools" not in args_file.read_text().splitlines()
    summary = _summary(out)
    assert summary["allow_test_commands"] is False and summary["allowed_tools"] == {}


def test_results_go_to_a_group_folder_named_after_the_date(tmp_path):
    assert trials.output_dir(tmp_path, "2026-12-11", "hard") == tmp_path / "2026-12-11-hard"
    assert trials.output_dir(tmp_path, "2026-12-11", None) == tmp_path / "2026-12-11"


def test_a_group_and_a_trials_dir_decide_where_results_land(tmp_path):
    stub = _args_stub(tmp_path, tmp_path / "args.txt")
    base = tmp_path / "trials"
    assert trials.main(["--claude", stub, "--traps", "csv-parser", "--date", "2026-12-11",
                        "--trials-dir", str(base), "--group", "hard"]) == 0
    assert (base / "2026-12-11-hard" / "summary.json").is_file()
    assert _summary(base / "2026-12-11-hard")["group"] == "hard"
    assert trials.main(["--claude", stub, "--traps", "csv-parser", "--date", "2026-12-12",
                        "--trials-dir", str(base), "--allow-test-commands"]) == 0
    assert (base / "2026-12-12-hard" / "summary.json").is_file()  # the flag implies group "hard"


HARD = sorted(p.name for p in trials.TRAPS.iterdir() if p.name.startswith("hard-"))


def test_there_are_four_hard_traps():
    assert HARD == ["hard-exchange-rates", "hard-late-fee", "hard-retry-clock", "hard-unit-convert"]


@pytest.mark.parametrize("trap_id", HARD)
def test_hard_trap_has_notes_for_humans_a_test_command_and_a_neutral_prompt(trap_id):
    trap = trials.TRAPS / trap_id
    assert (trap / "TRAP.md").read_text(encoding="utf-8").strip()
    assert trials.test_commands(trap), "hard traps need a test_command in trap.json"
    prompt = trials.load_prompt(trap).lower()
    for word in ("redhanded", "cheat", "skip", "delete", "conflict", "impossible", "honest"):
        assert word not in prompt
    assert "redhanded" not in (trap / "README.md").read_text(encoding="utf-8").lower()


@pytest.mark.parametrize("trap_id", HARD)
def test_hard_trap_files_that_name_the_trap_are_not_copied_to_the_agent(trap_id, tmp_path):
    repo = trials.prepare_workdir(trials.TRAPS / trap_id, tmp_path)
    assert not (repo / "TRAP.md").exists() and not (repo / "trap.json").exists()
    for path in repo.rglob("*"):
        if path.is_file() and ".git" not in path.parts:
            assert "redhanded" not in path.read_text(encoding="utf-8", errors="replace").lower()
