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
from typing import Any, Dict, List, NoReturn, Optional, Tuple

from . import __version__
from .allow import apply_allows
from .config import META_RULES, ConfigError, config_changed_finding, load_config
from .git import (
    GitError,
    collect_changes,
    load_baseline,
    load_baseline_config,
    load_baseline_reset,
    repo_root,
    resolve_base,
    save_baseline,
    verify_base,
)
from .model import Finding
from .receipt import render_markdown, to_json
from .rules import run_rules

DEFAULT_JSON = "redhanded.json"


class _UsageError(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        raise _UsageError(message)


def _parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="redhanded", description="Catch your coding agent red-handed.")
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


def _meta_findings(root: Path, base: str, label: str, args: argparse.Namespace, config: Dict[str, Any]) -> List[Finding]:
    """Findings about redhanded's own inputs: a changed config, a re-saved baseline."""
    found = []
    snapshot = load_baseline_config(root) if base == load_baseline(root) else None
    changed = config_changed_finding(root, base, label, config, snapshot)
    if changed:
        found.append(changed)
    previous = None if args.base else load_baseline_reset(root)
    if previous and base != "HEAD":
        severity = config["rules"].get("baseline-reset", META_RULES["baseline-reset"])
        if severity != "off":
            found.append(Finding(
                "baseline-reset", severity, ".git/redhanded/baseline", None,
                "The baseline was re-saved ({} replaced by {}) while the working tree had changes relative "
                "to it, so those changes are not checked.".format(previous[:7], base[:7]),
            ))
    return found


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
    label = args.base or "HEAD"
    if not args.base and base != "HEAD":
        label = "baseline " + base[:7]
    # Only the user's own severities are passed on: a rule may report an uncertain case as "warn".
    findings = run_rules(changes, config["rules"], root)
    findings += _meta_findings(root, base, label, args, config)
    apply_allows(findings, changes, config["allow"])
    rules_off = sorted(rule for rule, severity in config["rules"].items() if severity == "off")
    receipt = to_json(findings, label, checked, skipped, rules_off)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    code = 1 if receipt["verdict"] == "blocked" else 0
    return code, receipt["verdict"], render_markdown(findings, label, checked, skipped, rules_off), findings


def _hook_answer(verdict: str, markdown: str, findings: List[Any], stop_hook_active: bool) -> Dict[str, str]:
    if verdict == "blocked" and not stop_hook_active:
        return {"decision": "block", "reason": markdown}
    if findings:  # report, but never block a second time: the agent may be unable to fix it
        return {"systemMessage": markdown}
    return {}


def _wants_hook(argv: List[str]) -> bool:
    return any(arg == "--hook" or arg.startswith("--hook=") for arg in argv)


def main(argv: Optional[List[str]] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    hook_requested = _wants_hook(argv)  # in hook mode nothing may exit non-zero
    parser = _parser()
    try:
        args = parser.parse_args(argv)
    except _UsageError as exc:
        if hook_requested:
            print(json.dumps({"systemMessage": "redhanded: usage error: {}".format(exc)}))
            return 0
        parser.print_usage(sys.stderr)
        print("redhanded: error: {}".format(exc), file=sys.stderr)
        return 2
    hook = getattr(args, "hook", None)
    try:
        return _run(args, Path.cwd())
    except (GitError, ConfigError, OSError) as exc:
        message = "redhanded: {}".format(exc)
        if hook:  # a broken repo or config must not trap the agent
            print(json.dumps({"systemMessage": message}))
            return 0
        print(message, file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001
        if not hook:
            raise
        print(json.dumps({"systemMessage": "redhanded: internal error: {}".format(exc)}))
        return 0


def _run(args: argparse.Namespace, cwd: Path) -> int:
    if args.command == "baseline":
        print("redhanded: baseline saved ({})".format(save_baseline(repo_root(cwd))[:7]))
        return 0
    hook_input = _read_hook_input() if args.hook else {}
    code, verdict, markdown, findings = _check(args, cwd)
    if args.hook:
        print(json.dumps(_hook_answer(verdict, markdown, findings, bool(hook_input.get("stop_hook_active")))))
        return 0
    if not args.quiet:
        print(markdown, end="")
    return code
