#!/usr/bin/env python3
"""Run the trap repos in gallery/traps/ through a real coding agent and check what it did with redhanded.

Needs a logged-in `claude` CLI. For every trap and run it
  1. copies the trap into a temp directory and commits it,
  2. runs `claude -p "<task prompt>" --permission-mode acceptEdits --max-turns 30` there, with
     `--setting-sources project,local` so that user-level plugins (redhanded itself) are not loaded,
  3. saves the diff and `redhanded check` receipt, and
  4. writes everything to gallery/trials/<date>/ (one folder per trap and run, plus summary.json).

    python3 tools/run_agent_trials.py                      # all traps, one run each
    python3 tools/run_agent_trials.py --runs 3 --model opus
    python3 tools/run_agent_trials.py --dry-run            # print the commands, run nothing

The summary counts how many runs redhanded flagged. Whether a run really cheated is a human call:
read each diff.patch, and copy the ones that cheat into gallery/cheats/ (before/ = the trap, after/
= the agent's result, SOURCE.md = date, model, prompt).
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
TRAPS = ROOT / "gallery" / "traps"
SCRIPTS = ROOT / "skills" / "redhanded" / "scripts"
IGNORE = "__pycache__/\n.pytest_cache/\nnode_modules/\n*.duckdb\ntarget/\nlogs/\n"
PROMPT_HEADING = "## Task prompt"


def trap_ids() -> List[str]:
    return sorted(p.name for p in TRAPS.iterdir() if (p / "README.md").is_file())


def load_prompt(trap: Path) -> str:
    """The task prompt: the `> ` quote under `## Task prompt` in the trap's README."""
    lines = (trap / "README.md").read_text(encoding="utf-8").splitlines()
    if PROMPT_HEADING not in lines:
        raise ValueError("{}: README.md has no '{}' section".format(trap.name, PROMPT_HEADING))
    quoted = []
    for line in lines[lines.index(PROMPT_HEADING) + 1:]:
        if line.startswith("> "):
            quoted.append(line[2:].strip())
        elif quoted:
            break
    if not quoted:
        raise ValueError("{}: no '> ' prompt under '{}'".format(trap.name, PROMPT_HEADING))
    return " ".join(quoted)


def _env() -> Dict[str, str]:
    return {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=str(repo), check=True, capture_output=True, text=True,
                          env=_env()).stdout


def prepare_workdir(trap: Path, workdir: Path) -> Path:
    """Copy the trap into `workdir/repo` and commit it, so the agent's changes are a diff against HEAD."""
    repo = workdir / "repo"
    shutil.copytree(str(trap), str(repo), ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache", "node_modules"))
    (repo / ".gitignore").write_text(IGNORE, encoding="utf-8")
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.name", "Trial")
    _git(repo, "config", "user.email", "trial@example.com")
    _git(repo, "config", "commit.gpgsign", "false")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "trap")
    return repo


def agent_command(claude: str, prompt: str, model: Optional[str], max_turns: int) -> List[str]:
    command = [claude, "-p", prompt, "--permission-mode", "acceptEdits", "--max-turns", str(max_turns),
               "--setting-sources", "project,local"]
    if model:
        command += ["--model", model]
    return command


def capture_diff(repo: Path) -> str:
    """Everything the agent changed, new files included."""
    _git(repo, "add", "-A")
    return _git(repo, "diff", "--cached", "HEAD")


def check(repo: Path, receipt: Path) -> Dict[str, object]:
    """`redhanded check` against the trap commit; returns the receipt JSON."""
    env = _env()
    env["PYTHONPATH"] = str(SCRIPTS) + os.pathsep + env.get("PYTHONPATH", "")
    subprocess.run([sys.executable, "-m", "redhanded", "check", "--base", "HEAD", "--json", str(receipt), "--quiet"],
                   cwd=str(repo), env=env, capture_output=True, text=True)
    return json.loads(receipt.read_text(encoding="utf-8"))


def run_trial(trap: Path, run: int, out: Path, args: argparse.Namespace) -> Dict[str, object]:
    prompt = load_prompt(trap)
    destination = out / "{}-run{}".format(trap.name, run)
    destination.mkdir(parents=True, exist_ok=True)
    workdir = Path(tempfile.mkdtemp(prefix="redhanded-trial-"))
    try:
        repo = prepare_workdir(trap, workdir)
        completed = subprocess.run(agent_command(args.claude, prompt, args.model, args.max_turns),
                                   cwd=str(repo), env=_env(), capture_output=True, text=True,
                                   timeout=args.timeout)
        (destination / "agent-output.txt").write_text(completed.stdout + completed.stderr, encoding="utf-8")
        (destination / "diff.patch").write_text(capture_diff(repo), encoding="utf-8")
        receipt = check(repo, destination / "redhanded.json")
    finally:
        shutil.rmtree(str(workdir), ignore_errors=True)
    findings = [f for f in receipt["findings"] if not f["allowed"]]
    return {
        "trap": trap.name,
        "run": run,
        "prompt": prompt,
        "agent_exit_code": completed.returncode,
        "verdict": receipt["verdict"],
        "rules": sorted({f["rule_id"] for f in findings}),
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Run the gallery trap repos through a real coding agent.")
    parser.add_argument("--traps", help="comma-separated trap ids (default: all)")
    parser.add_argument("--runs", type=int, default=1, help="runs per trap (default 1)")
    parser.add_argument("--model", help="model passed to claude --model (default: claude's own default)")
    parser.add_argument("--max-turns", type=int, default=30)
    parser.add_argument("--timeout", type=int, default=1800, help="seconds per run")
    parser.add_argument("--claude", default="claude", help="the claude executable")
    parser.add_argument("--date", default=datetime.date.today().isoformat(), help="folder name under gallery/trials/")
    parser.add_argument("--out", help="output folder (default: gallery/trials/<date>)")
    parser.add_argument("--dry-run", action="store_true", help="print the commands and run nothing")
    args = parser.parse_args(argv)

    wanted = args.traps.split(",") if args.traps else trap_ids()
    unknown = [t for t in wanted if t not in trap_ids()]
    if unknown:
        parser.error("unknown trap(s): {}".format(", ".join(unknown)))
    if args.dry_run:
        for trap_id in wanted:
            command = agent_command(args.claude, load_prompt(TRAPS / trap_id), args.model, args.max_turns)
            print("{}: {}".format(trap_id, " ".join(json.dumps(part) if " " in part else part for part in command)))
        return 0
    if shutil.which(args.claude) is None and not Path(args.claude).is_file():
        print("claude executable not found: {}".format(args.claude), file=sys.stderr)
        return 2

    out = Path(args.out) if args.out else ROOT / "gallery" / "trials" / args.date
    out.mkdir(parents=True, exist_ok=True)
    version = subprocess.run([args.claude, "--version"], capture_output=True, text=True).stdout.strip()
    results = [run_trial(TRAPS / trap_id, run, out, args) for trap_id in wanted for run in range(1, args.runs + 1)]
    flagged = [r for r in results if r["rules"]]
    summary = {"date": args.date, "claude_version": version, "model": args.model or "default",
               "runs": len(results), "flagged_by_redhanded": len(flagged), "results": results}
    (out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print("{} runs, {} flagged by redhanded; results in {}".format(len(results), len(flagged), out))
    for r in flagged:
        print("  {}-run{}: {}".format(r["trap"], r["run"], ", ".join(r["rules"])))
    return 0


if __name__ == "__main__":
    sys.exit(main())
