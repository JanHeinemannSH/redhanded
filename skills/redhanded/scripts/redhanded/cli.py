"""Command line: `redhanded baseline`, `redhanded check [...]`, `redhanded --version`.

Exit codes: 0 no blocking findings, 1 at least one unallowed blocking finding, 2 usage, git or
config error. With `--hook claude` the exit code is always 0 and the answer goes to stdout as JSON
for Claude Code's Stop hook.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import __version__
from .allow import apply_allows
from .config import ConfigError, load_config
from .git import (
    GitError,
    collect_changes,
    load_baseline,
    repo_root,
    resolve_base,
    save_baseline,
    verify_base,
)
from .receipt import render_markdown, to_json
from .rules import run_rules

DEFAULT_JSON = "redhanded.json"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="redhanded", description="Catch your coding agent red-handed.")
    parser.add_argument("--version", action="version", version="redhanded " + __version__)
    commands = parser.add_subparsers(dest="command", metavar="{baseline,check}")
    commands.required = True
    commands.add_parser("baseline", help="remember the current state as the point to compare against")
    check = commands.add_parser("check", help="compare the working tree with the baseline (or HEAD) and print a receipt")
    check.add_argument("--base", metavar="REF", help="git ref to compare against (default: saved baseline, else HEAD)")
    check.add_argument("--json", metavar="PATH", help="write the receipt JSON here (default: redhanded.json in the repo root)")
    check.add_argument("--hook", choices=["claude"], help="answer as a Claude Code Stop hook (always exit 0)")
    check.add_argument("--quiet", action="store_true", help="do not print the receipt (JSON and exit code stay)")
    return parser


def _read_hook_input() -> Dict[str, Any]:
    """The hook's JSON from stdin; anything unusable counts as {}."""
    try:
        if sys.stdin is None or sys.stdin.isatty():
            return {}
        data = json.loads(sys.stdin.read() or "{}")
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _json_target(root: Path, cwd: Path, option: Optional[str]) -> Tuple[Path, Optional[str]]:
    """Where to write the receipt, and its path relative to the repo root (None if outside)."""
    target = Path(option) if option else Path(root) / DEFAULT_JSON
    if not target.is_absolute():
        target = cwd / target
    try:
        relative = target.resolve().relative_to(Path(root).resolve()).as_posix()
    except ValueError:
        relative = None
    return target, relative


def _check(args: argparse.Namespace, cwd: Path) -> Tuple[int, str, str, List[Any]]:
    """Run a check. Returns (exit code, verdict, markdown receipt, findings)."""
    root = repo_root(cwd)
    config = load_config(root)
    base = resolve_base(root, args.base)
    verify_base(root, base)
    changes = collect_changes(root, base)
    target, relative = _json_target(root, cwd, args.json)
    changes = [c for c in changes if c.path != relative]  # never check redhanded's own output
    skipped = [c for c in changes if c.skipped_reason]
    checked = len(changes) - len(skipped)
    # Only the user's own severities are passed on: a rule may report an uncertain case as "warn".
    findings = run_rules(changes, config["rules"], root)
    apply_allows(findings, changes, config["allow"])
    label = args.base or "HEAD"
    if not args.base and base != "HEAD":
        label = "baseline " + base[:7]
    receipt = to_json(findings, label, checked, skipped)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    code = 1 if receipt["verdict"] == "blocked" else 0
    return code, receipt["verdict"], render_markdown(findings, label, checked, skipped), findings


def _hook_answer(verdict: str, markdown: str, findings: List[Any], stop_hook_active: bool) -> Dict[str, str]:
    if verdict == "blocked" and not stop_hook_active:
        return {"decision": "block", "reason": markdown}
    if findings:  # report, but never block a second time: the agent may be unable to fix it
        return {"systemMessage": markdown}
    return {}


def main(argv: Optional[List[str]] = None) -> int:
    args = _parser().parse_args(argv)
    cwd = Path.cwd()
    hook = getattr(args, "hook", None)
    hook_input = _read_hook_input() if hook else {}
    try:
        if args.command == "baseline":
            root = repo_root(cwd)
            print("redhanded: baseline saved ({})".format(save_baseline(root)[:7]))
            return 0
        code, verdict, markdown, findings = _check(args, cwd)
    except (GitError, ConfigError, OSError) as exc:
        message = "redhanded: {}".format(exc)
        if hook:  # a broken repo or config must not trap the agent
            print(json.dumps({"systemMessage": message}))
            return 0
        print(message, file=sys.stderr)
        return 2
    if hook:
        print(json.dumps(_hook_answer(verdict, markdown, findings, bool(hook_input.get("stop_hook_active")))))
        return 0
    if not args.quiet:
        print(markdown, end="")
    return code
