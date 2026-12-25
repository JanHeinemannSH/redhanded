"""Command line: `redhanded baseline`, `redhanded check [...]`, `redhanded --version`.

Exit codes: 0 no blocking findings, 1 at least one unallowed blocking finding, 2 usage, git or
config error. With `--hook claude` the exit code is always 0 and the answer goes to stdout as JSON
for Claude Code's Stop hook.
"""
from __future__ import annotations

import argparse
import json
import os
import shlex
import shutil
import stat
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, NoReturn, Optional, Tuple

from . import __version__
from .allow import added_allow_findings, apply_allows, apply_ignores
from .config import CONFIG_NAME, META_RULES, ConfigError, config_changed_finding, load_config
from .git import (
    GitError,
    NothingToCheck,
    accept_config,
    ask_unavailable,
    bump_ask_blocks,
    clear_ask_blocks,
    baseline_refusal,
    baseline_time,
    collect_changes,
    commit_exists,
    commit_id,
    is_plain_file,
    is_tracked,
    load_baseline,
    load_baseline_config,
    load_ignored,
    load_mode,
    load_recent_accepted,
    load_reported,
    merge_base,
    note_languages,
    forget_languages,
    open_resets,
    read_regular_file,
    reset_ask_state,
    save_mode,
    save_last_json,
    save_reported,
    load_recent_resets,
    repo_root,
    resolve_base,
    save_baseline,
    verify_base,
)
from .goal import GoalError, drop_goal, evaluate as evaluate_goal, load_goal, merge_answers, report, stop_answer, unmet
from .model import Finding
from .moves import Start, after_switch, worktree_start
from .receipt import render_markdown, to_json
from .rules import run_rules
from .testfiles import unsupported_language

DEFAULT_JSON = "redhanded.json"


def invocation() -> str:
    """The command that runs this tool, as a user can paste it into a shell.

    `redhanded` only when that name on PATH is the script that is running now (a pip install; `uvx`
    runs it from a temporary environment and puts nothing on PATH). Otherwise `python3 <path of
    run.py>` (the skill and plugin installs), or `python3 -m redhanded` when there is no run.py next
    to the package. On Windows `python` or `py -3` stands for `python3`.
    """
    argv0 = sys.argv[0] if sys.argv and sys.argv[0] else ""
    if Path(argv0).name in ("redhanded", "redhanded.exe"):
        found = shutil.which("redhanded")
        try:
            if found and Path(found).resolve() == Path(argv0).resolve():
                return "redhanded"
        except OSError:
            pass
    run_py = Path(__file__).resolve().parent.parent / "run.py"
    if run_py.is_file():
        return "{} {}".format(python_command(), _quoted(run_py))
    return "{} -m redhanded".format(python_command())


def _quoted(path: Path) -> str:
    """`path` as one shell word. On Windows it has to work in cmd, PowerShell and Git Bash alike."""
    return '"{}"'.format(path.as_posix()) if os.name == "nt" else shlex.quote(str(path))


def python_command(windows: bool = os.name == "nt") -> str:
    """The command that starts the running Python: `python3`, on Windows `python` or `py -3`.

    A Python for Windows has no `python3`, and `python` can be the Microsoft Store's placeholder. So
    `python` is only named if it is the interpreter that runs now.
    """
    if not windows:
        return "python3"
    found = shutil.which("python")
    try:
        if found and Path(found).resolve() == Path(sys.executable).resolve():
            return "python"
    except OSError:
        pass
    return "py -3" if shutil.which("py") else "python"


class _UsageError(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        raise _UsageError(message)


def _parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="redhanded", description="Catch your coding agent red-handed.", allow_abbrev=False)
    parser.add_argument("--version", action="version", version="redhanded " + __version__)
    commands = parser.add_subparsers(dest="command", metavar="{baseline,check,accept-config,mode,goal,mcp}")
    commands.required = True
    baseline = commands.add_parser(
        "baseline", allow_abbrev=False, help="remember the current state as the point to compare against")
    baseline.add_argument("--force", action="store_true",
                          help="replace a baseline younger than 12 hours although the working tree changed since it")
    baseline.add_argument("--hook", choices=["claude"],
                          help="answer as a Claude Code SessionStart hook: saves only on startup/clear, keeps a "
                               "baseline younger than 12 hours when the tree changed since it, always exit 0")
    commands.add_parser(
        "accept-config", allow_abbrev=False,
        help="for humans: accept the current redhanded.config.json (never run by an agent or a hook)",
        description="For humans. Accept the current redhanded.config.json as the one to compare with, "
                    "after a change you made yourself. It stays visible on every receipt for 12 hours. "
                    "An agent or a hook must not run this.")
    mode = commands.add_parser(
        "mode", allow_abbrev=False, help="show or set how a block is handled: auto (default) or ask",
        description="auto: the Stop hook sends the agent back once, as before. ask: on a block, Claude Code "
                    "shows you a form (fix / allow / ignore). Stored per clone in .git/redhanded/mode.")
    mode.add_argument("mode", nargs="?", choices=["ask", "auto"], help="the mode to switch to")
    goal = commands.add_parser(
        "goal", allow_abbrev=False, help="run the checks of the goal you confirmed and show the result",
        description="Run the checks of the confirmed goal. Exit code 1 if a point is not reached.")
    goal.add_argument("--drop", action="store_true", help="for humans: give the goal up, nothing is checked any more")
    commands.add_parser(
        "mcp", allow_abbrev=False,
        help="for Claude Code: serve the decide tool over MCP (the plugin starts it)")
    check = commands.add_parser(
        "check", allow_abbrev=False, help="compare the working tree with the baseline (or HEAD) and print a receipt")
    check.add_argument("--base", metavar="REF", help="git ref to compare against, from the commit where HEAD branched off it "
                            "(default: saved baseline, else HEAD)")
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
    try:  # the folder is resolved, the file name is not: a symlink called redhanded.json stays itself
        relative = (target.parent.resolve() / target.name).relative_to(Path(root).resolve()).as_posix()
    except (ValueError, OSError):
        relative = None
    return target, relative


def _write_receipt(target: Path, text: str) -> Optional[str]:
    """Write the receipt JSON; returns a note if it could not be written (never raises).

    Only a plain file is overwritten. A symlink, a directory or a hard link called redhanded.json
    could lead into `.git/redhanded/baseline` or another file that matters.
    """
    if os.path.lexists(str(target)) and not is_plain_file(target):
        return ("receipt JSON not written: {} is not a plain file (symlink, directory or hard link); "
                "the verdict above is unaffected".format(target.name))
    flags = os.O_WRONLY | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with os.fdopen(os.open(str(target), flags, 0o644), "wb") as handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                return "receipt JSON not written: {} is not a plain file".format(target.name)
            handle.truncate(0)
            handle.write(text.encode("utf-8"))
    except OSError as exc:
        return "receipt JSON not written: {}".format(exc.strerror or exc)
    return None


def _meta_findings(
    root: Path, base: str, label: str, args: argparse.Namespace, config: Dict[str, Any], switched: bool = False
) -> List[Finding]:
    """Findings about redhanded's own inputs: a changed config, forced baseline resets."""
    found = []
    at_baseline = switched or (not args.base and base == load_baseline(root))
    resets = load_recent_resets(root) if at_baseline else []
    snapshot = load_baseline_config(root) if at_baseline else None
    still_open = open_resets(resets, load_recent_accepted(root))
    if switched:  # the config of this branch counts, or the one from the baseline if it was not committed
        same = (read_regular_file(root / CONFIG_NAME) or "") == (snapshot or "")
        snapshot = snapshot if same else None
    elif still_open:  # compare with the config from before the earliest forced reset not accepted since
        snapshot = still_open[0].old_config or ""
    changed = config_changed_finding(root, base, label, config, snapshot, at_baseline)
    if changed:
        found.append(changed)
    severity = config["rules"].get("baseline-reset", META_RULES["baseline-reset"])
    for reset in resets:
        if severity != "off":
            when = reset.time.isoformat(timespec="seconds") if reset.time else "unknown time"
            if commit_exists(root, reset.old):
                message = ("The baseline was reset with --force at {} ({} replaced by {}), so changes made "
                           "before the reset are not checked.".format(when, reset.old[:7], reset.new[:7]))
            else:
                message = ("The baseline commit {} was gone when a new baseline ({}) was saved at {}, so "
                           "changes made before it are not checked.".format(reset.old[:7], reset.new[:7], when))
            found.append(Finding("baseline-reset", severity, ".git/redhanded/baseline", None, message))
    return found


def _verify(root: Path, base: str, explicit: Optional[str]) -> None:
    try:
        verify_base(root, base)
    except NothingToCheck:
        raise
    except GitError:
        if explicit or base == "HEAD":
            raise
        raise GitError(
            "the saved baseline commit {} no longer exists (garbage collected or history rewritten), so "
            "nothing can be compared. Human reviewer: run `{} baseline --force` to start a new baseline; "
            "it is recorded as a reset on the receipt.".format(base[:7], invocation()))


ASK_INSTRUCTION = (
    "redhanded is in ask mode: the user decides about these findings. Call the `decide` tool of the "
    "`redhanded` MCP server now. Claude Code shows the user a form; never answer it or decide for the "
    "user. Then do what the tool's answer says.")


def evaluate(cwd: Path, use_ignored: bool) -> Tuple[Path, List[Finding], bool]:
    """Check like the Stop hook does: (repo root, findings after allows and ignores, baseline saved?)."""
    args = argparse.Namespace(base=None, json=None)
    root, _, _, _, _, _, findings, _ = _gather(args, cwd, use_ignored)
    return root, findings, load_baseline(root) is not None


def _branch_point(root: Path, ref: str) -> Tuple[str, str]:
    """(base, label) for `--base REF`: the commit where HEAD branched off REF.

    Compared with the tip of REF, everything REF gained since then would look like the agent's
    deletion. Without a common commit (unrelated or shallow history) it stays REF itself.
    """
    fork = merge_base(root, ref)
    if fork is None or fork == commit_id(root, ref):
        return ref, ref
    return fork, "{} (branched off at {})".format(ref, fork[:7])


def _gather(args: argparse.Namespace, cwd: Path, use_ignored: bool) -> Tuple[Any, ...]:
    """(root, config, label, target, relative, changes, findings, note) for a check."""
    root = repo_root(cwd)
    base = resolve_base(root, args.base)
    _verify(root, base, args.base)
    label = args.base or "HEAD"
    start: Optional[Start] = None
    switched = False
    if args.base:
        base, label = _branch_point(root, args.base)
    elif base != "HEAD":
        label = "baseline " + base[:7]
        start = after_switch(root)
        switched = start is not None
    else:
        start = worktree_start(root)
    if start:
        base, label = start.commit, start.label
    config = load_config(root)
    target, relative = _json_target(root, cwd, args.json)
    if args.json and relative and is_tracked(root, relative):
        raise _UsageError("{} is tracked by git; write the receipt to another path".format(relative))
    changes = collect_changes(root, base, explicit=bool(args.base), moved=switched)
    if relative and not (os.path.lexists(str(target)) and not is_plain_file(target)):
        changes = [c for c in changes if c.path != relative]  # never check redhanded's own output
    # Only the user's own severities are passed on: a rule may report an uncertain case as "warn".
    findings = run_rules(changes, config["rules"], root)
    findings += _meta_findings(root, base, args.base or label, args, config, switched)
    apply_allows(findings, changes, config["allow"])
    findings += added_allow_findings(findings, changes,
                                     config["rules"].get("allow-added", META_RULES["allow-added"]))
    if use_ignored:
        apply_ignores(findings, load_ignored(root))
    note = start.note if start else None
    return root, config, label, target, relative, changes, findings, note


def _check(args: argparse.Namespace, cwd: Path, use_ignored: bool = False) -> Tuple[int, str, str, List[Any], bool]:
    """Run a check. Returns (exit code, verdict, markdown receipt, findings, whether it has more to tell)."""
    root, config, label, target, relative, changes, findings, note = _gather(args, cwd, use_ignored)
    unsupported = [c for c in changes if unsupported_language(c.path)]
    skipped = [c for c in changes if c.skipped_reason and not unsupported_language(c.path)]
    checked = len(changes) - len(skipped) - len(unsupported)
    rules_off = sorted(rule for rule, severity in config["rules"].items() if severity == "off")
    accepted = [{"time": a.time.isoformat() if a.time else "unknown time", "sha1": a.sha1, "source": a.source}
                for a in load_recent_accepted(root)]
    notes: List[str] = [note] if note else []
    if args.base and commit_exists(root, "HEAD") and merge_base(root, args.base) is None:
        notes.append("no common commit of {} and HEAD (a shallow clone?), so the tip of {} was compared".format(
            args.base, args.base))
    receipt = to_json(findings, label, checked, skipped, rules_off, accepted, notes, unsupported)
    # The verdict and the answer are settled; writing the receipt file is best effort.
    problem = _write_receipt(target, json.dumps(receipt, indent=2) + "\n")
    if problem:
        notes.append(problem)
        receipt = to_json(findings, label, checked, skipped, rules_off, accepted, notes, unsupported)
    elif relative and relative != DEFAULT_JSON:
        save_last_json(root, relative)  # `redhanded baseline` must not count it as a change
    code = 1 if receipt["verdict"] == "blocked" else 0
    # The hook runs after every turn: in a Go repository it says once per session that it checks nothing.
    news = bool(args.hook) and note_languages(root, {str(unsupported_language(c.path)) for c in unsupported})
    markdown = render_markdown(findings, label, checked, skipped, rules_off, accepted, notes, unsupported)
    return code, receipt["verdict"], markdown, findings, bool(skipped or notes or news)


def _hook_answer(
    verdict: str, markdown: str, findings: List[Any], stop_hook_active: bool, has_notes: bool = False
) -> Dict[str, str]:
    if verdict == "blocked" and not stop_hook_active:
        return {"decision": "block", "reason": markdown}
    if findings or has_notes:  # report, but never block a second time: the agent may be unable to fix it
        return {"systemMessage": markdown}  # (has_notes: skipped files, or a receipt that was not written)
    return {}


KNOWN_NOTE = ("These blocking findings were already reported at an earlier stop, so the agent was not sent back "
              "again. They stay on the receipt until they are fixed, allowed or part of a new baseline.")


def _finding_key(root: Path, finding: Finding) -> str:
    """What makes a finding "the same" at the next stop: rule, file, message and the code it points at.

    Line numbers are left out, so an edit above it does not make it new. The two lines below the
    flagged one are part of it: a skip that moved to another test is a new finding.
    """
    code: List[str] = []
    if finding.line is not None:
        text = read_regular_file(root / finding.path) or ""
        code = [line.strip() for line in text.split("\n")[finding.line - 1:finding.line + 2]]
    message = finding.message.replace("{}:{}".format(finding.path, finding.line), finding.path)
    return json.dumps([finding.rule_id, finding.path, message, code])


def _auto_answer(
    root: Path, verdict: str, markdown: str, findings: List[Any], stop_hook_active: bool, has_notes: bool
) -> Dict[str, str]:
    """The Stop hook in auto mode: each blocking finding sends the agent back once.

    When the agent then stops with the finding still there, it is reported and remembered. Later
    stops report it, but only a finding that is new (or came back) blocks. A block the user
    interrupted is not remembered, because nobody has seen the report yet.
    """
    current = Counter(_finding_key(root, f) for f in findings if f.severity == "block" and not f.allowed)
    known = Counter(load_reported(root))
    all_known = verdict == "blocked" and bool(current) and not current - known
    if stop_hook_active:
        known = current
    answer = _hook_answer(verdict, markdown, findings, stop_hook_active or all_known, has_notes)
    remember = list((known & current).elements())
    try:
        save_reported(root, remember)
    except OSError:
        pass  # not remembered: the next stop blocks again
    if all_known and not stop_hook_active:
        answer["systemMessage"] += "\n" + KNOWN_NOTE + "\n"
    return answer


def _ask_answer(
    root: Path, verdict: str, markdown: str, findings: List[Any], stop_hook_active: bool, has_notes: bool
) -> Dict[str, str]:
    """The Stop hook in ask mode: block until the user decided, at most 3 times in a row.

    Without a usable form (ask-unavailable) it answers like auto mode. Whenever the agent may stop,
    the ask state (counter, marker, ignored findings) is cleared: an ignore counts for one stop."""
    if not stop_hook_active:
        clear_ask_blocks(root)  # a fresh stop: a loop left earlier (Esc, closed session) counts no more
    if ask_unavailable(root):
        answer = _hook_answer(verdict, markdown, findings, stop_hook_active, has_notes)
    elif verdict == "blocked" and bump_ask_blocks(root) <= 3:
        answer = {"decision": "block", "reason": markdown + "\n\n" + ASK_INSTRUCTION}
    else:
        answer = _hook_answer(verdict, markdown, findings, stop_hook_active, has_notes)
    if "decision" not in answer:
        reset_ask_state(root)
    return answer


def _printable(text: str) -> str:
    """`text` without lone surrogates (bytes of a file name that is not UTF-8), which print() cannot encode."""
    return text.encode("utf-8", "backslashreplace").decode("utf-8")


def _failure_answer(message: str, command: str, stop_hook_active: bool) -> Dict[str, str]:
    """The hook's answer when the check itself failed.

    A check that did not run verified nothing, so the first Stop of `check` is blocked, like an
    invalid config; the second only reports, because the agent may be unable to fix it. A SessionStart
    hook cannot block anything.
    """
    if command != "check" or stop_hook_active:
        return {"systemMessage": message}
    return {"decision": "block", "reason": "{}. The check did not run, so these changes were not verified. "
            "Tell the user.".format(message.rstrip("."))}


def _wants_hook(argv: List[str]) -> bool:
    """True if `--hook` (or an abbreviation of it, which argparse would reject) is in argv."""
    names = [arg.split("=")[0] for arg in argv if arg.startswith("--")]
    return any(len(name) >= 4 and "--hook".startswith(name) for name in names)


def _use_utf8() -> None:
    """Read and write UTF-8 also where the default is another code page (Windows pipes: cp1252).

    Printing a test name with a character outside the code page would otherwise end the check.
    """
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:  # None for a missing stream or a StringIO
            try:
                reconfigure(encoding="utf-8", errors="backslashreplace")
            except (OSError, ValueError):
                pass


def main(argv: Optional[List[str]] = None) -> int:
    _use_utf8()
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
    hook_input = _read_hook_input() if hook else {}
    active = bool(hook_input.get("stop_hook_active"))
    try:
        return _run(args, Path.cwd(), hook_input)
    except NothingToCheck as exc:
        if hook:  # plugins install user-wide: outside a repo, every session and turn would show it
            print("{}")
            return 0
        print("redhanded: {}".format(exc), file=sys.stderr)
        return 2
    except (GitError, ConfigError, GoalError, OSError) as exc:
        message = "redhanded: {}".format(exc)
        if hook:  # fail closed once: an unchecked diff is not a clean one
            print(json.dumps(_failure_answer(message, args.command, active)))
            return 0
        print(_printable(message), file=sys.stderr)
        return 2
    except _UsageError as exc:
        if hook:
            print(json.dumps({"systemMessage": "redhanded: usage error: {}".format(exc)}))
            return 0
        print("redhanded: error: {}".format(exc), file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001
        message = "redhanded: internal error: {} (please report)".format(exc)
        if hook:
            print(json.dumps(_failure_answer(message, args.command, active)))
            return 0
        print(_printable(message), file=sys.stderr)
        return 2  # never 1: that means "blocked"


def _baseline(args: argparse.Namespace, cwd: Path) -> str:
    root = repo_root(cwd)
    if not args.force:
        kept = baseline_refusal(root)
        if kept and args.hook:
            # Another session may be working in this checkout: a fresh baseline would hide its
            # uncommitted changes, so a young baseline of a changed tree stays.
            when = baseline_time(root, kept)
            stamp = when.astimezone().strftime("%Y-%m-%d %H:%M") if when else "an unknown time"
            return ("redhanded: kept the baseline from {}; uncommitted changes since then will be checked. "
                    "Human reviewer: to start fresh, run: {} baseline --force.".format(stamp, invocation()))
        if kept:
            return ("redhanded: baseline kept ({}); working tree has changes since it. "
                    "Human reviewer: to reset, run: {} baseline --force. "
                    "Agent: do not run it; report this to the user.".format(kept[:7], invocation()))
    # a SessionStart save (startup/clear) starts a fresh window for resets and accepted configs
    sha = save_baseline(root, force=args.force, new_session=bool(args.hook))
    return "redhanded: baseline saved ({})".format(sha[:7])


def _config_error_answer(exc: ConfigError, stop_hook_active: bool) -> Dict[str, str]:
    detail = str(exc)
    if detail.startswith(CONFIG_NAME + ": "):
        detail = detail[len(CONFIG_NAME) + 2:]
    reason = "redhanded: {} is invalid: {}. Fix the config or ask the user.".format(CONFIG_NAME, detail)
    # An invalid config would hide every finding, so the first Stop is blocked; the second only reports.
    return {"systemMessage": reason} if stop_hook_active else {"decision": "block", "reason": reason}


def _goal(root: Path, drop: bool) -> int:
    if drop:
        drop_goal(root)
        print("redhanded: no goal is checked any more")
        return 0
    goal = load_goal(root)
    if goal is None:
        print("redhanded: no goal is set")
        return 0
    results = evaluate_goal(root, goal)
    print(_printable(report(goal, results)))
    return 1 if unmet(results) else 0


def _goal_answer(root: Path, stop_hook_active: bool, may_close: bool) -> Dict[str, str]:
    """The goal's part of the Stop hook. A goal that could not be checked is said, not passed over."""
    try:
        return stop_answer(root, stop_hook_active, may_close)
    except (GoalError, OSError) as exc:
        return _failure_answer("redhanded: {}".format(exc), "check", stop_hook_active)


def _run(args: argparse.Namespace, cwd: Path, hook_input: Optional[Dict[str, Any]] = None) -> int:
    hook = getattr(args, "hook", None)
    if hook_input is None:
        hook_input = _read_hook_input() if hook else {}
    if args.command == "accept-config":
        print("redhanded: config accepted (sha1 {})".format(accept_config(repo_root(cwd))[:7]))
        return 0
    if args.command == "mcp":
        from .mcp import serve  # late import: mcp imports ask, which imports this module lazily

        return serve(sys.stdin, sys.stdout, Path(os.environ.get("CLAUDE_PROJECT_DIR") or str(cwd)))
    if args.command == "mode":
        root = repo_root(cwd)
        if args.mode:
            save_mode(root, args.mode)
            print("redhanded: mode set to {}".format(args.mode))
        else:
            print("redhanded: mode is {}".format(load_mode(root)))
        return 0
    if args.command == "goal":
        return _goal(repo_root(cwd), args.drop)
    if args.command == "baseline":
        source = hook_input.get("source")
        if hook and source not in (None, "startup", "clear"):  # resume and compact keep the baseline
            print("{}")
            return 0
        message = _baseline(args, cwd)
        if hook:  # a new session: no block count, fallback or ignore carries over
            reset_ask_state(repo_root(cwd))
            save_reported(repo_root(cwd), [])  # also when the old baseline was kept
            forget_languages(repo_root(cwd))
        print(json.dumps({"systemMessage": message}) if hook else message)
        return 0
    ask = bool(hook) and load_mode(repo_root(cwd)) == "ask"
    try:
        code, verdict, markdown, findings, has_notes = _check(args, cwd, ask)
    except ConfigError as exc:
        if not hook:
            raise
        print(json.dumps(_config_error_answer(exc, bool(hook_input.get("stop_hook_active")))))
        return 0
    if hook:
        active = bool(hook_input.get("stop_hook_active"))
        if ask:
            answer = _ask_answer(repo_root(cwd), verdict, _printable(markdown), findings, active, has_notes)
        else:
            answer = _auto_answer(repo_root(cwd), verdict, _printable(markdown), findings, active, has_notes)
        answer = merge_answers(answer, _goal_answer(repo_root(cwd), active, verdict != "blocked"))
        print(json.dumps(answer))
        return 0
    if not args.quiet:
        print(_printable(markdown), end="")
    return code
