"""Ask mode: the form the user answers when the Stop hook blocks, and what redhanded does with it.

The MCP server (`mcp.py`) calls `decide`; it sends one choice per blocking finding through MCP
elicitation and applies the answer itself, so the agent never decides for the user.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from .config import ConfigError
from .git import GitError, accept_dialog_allows, add_ignored, clear_ask_blocks, mark_ask_unavailable
from .model import Finding

OPTIONS: Dict[str, str] = {
    "fix": "Yes, a real error: fix it and run the tests again",
    "allow": "No, not an error: add an exception to redhanded.config.json",
    "ignore": "Ignore it this time",
}
MAX_FORM_FINDINGS = 10
ALLOW_REASON = "allowed by the user in the redhanded dialog"
NEVER_ALLOW = {"config-changed", "allow-added"}  # a config allow can never excuse these
NOTHING = "redhanded: nothing to decide, no open blocking findings."
Elicit = Callable[[str, Dict[str, Any]], Dict[str, Any]]


def _location(finding: Finding) -> str:
    return finding.path if finding.line is None else "{}:{}".format(finding.path, finding.line)


def _one_line(text: str) -> str:
    return " ".join(text.split())


def open_blocks(findings: List[Finding]) -> List[Finding]:
    """Blocking findings that are neither allowed nor ignored, in receipt order."""
    return [f for f in findings if f.severity == "block" and not f.allowed and not f.ignored]


def _choices(finding: Finding, can_allow: bool) -> List[str]:
    if can_allow and finding.rule_id not in NEVER_ALLOW:
        return ["fix", "allow", "ignore"]
    return ["fix", "ignore"]


def build_form(findings: List[Finding], can_allow: bool) -> Tuple[str, Dict[str, Any], List[Finding]]:
    """(message, requestedSchema, asked findings) for at most MAX_FORM_FINDINGS findings."""
    asked = findings[:MAX_FORM_FINDINGS]
    properties: Dict[str, Any] = {}
    lines = ["redhanded caught your coding agent at {} suspicious change{}. Is it a real error?".format(
        len(findings), "" if len(findings) == 1 else "s")]
    for index, finding in enumerate(asked):
        title = "{} in {}".format(finding.rule_id, _location(finding))
        properties["f{}".format(index)] = {
            "type": "string",
            "title": title,
            "oneOf": [{"const": c, "title": OPTIONS[c]} for c in _choices(finding, can_allow)],
        }
        lines.append("{}. {}: {}".format(index + 1, title, _one_line(finding.message)))
    if len(findings) > len(asked):
        lines.append("{} more count as real errors.".format(len(findings) - len(asked)))
    schema = {"type": "object", "properties": properties, "required": list(properties)}
    return "\n".join(lines), schema, asked


def _block(finding: Finding) -> str:
    return "Rule:     {}\nLocation: {}\nDetail:   {}".format(
        finding.rule_id, _location(finding), _one_line(finding.message))


def _to_fix_text(findings: List[Finding]) -> str:
    return "\n\n".join(_block(f) for f in findings)


def _no_decision(findings: List[Finding]) -> str:
    return ("redhanded: the user made no decision in the form. Treat every finding as a real error. "
            "Fix these, run the tests again, then stop:\n\n" + _to_fix_text(findings))


def apply_answer(root: Path, asked: List[Finding], rest: List[Finding], answer: Dict[str, Any],
                 can_allow: bool) -> str:
    """Apply the user's elicitation answer and return what the agent is told."""
    if not isinstance(answer, dict) or answer.get("action") != "accept":
        mark_ask_unavailable(root)
        return _no_decision(asked + rest)
    content = answer.get("content")
    content = content if isinstance(content, dict) else {}
    allow, ignore, fix = [], [], []
    for index, finding in enumerate(asked):
        choice = content.get("f{}".format(index))
        if choice == "allow" and "allow" in _choices(finding, can_allow):
            allow.append(finding)
        elif choice == "ignore":
            ignore.append(finding)
        else:
            fix.append(finding)
    clear_ask_blocks(root)  # the user decided: the safety cap counts from here
    parts = []
    if allow:
        entries: List[Dict[str, str]] = []
        for finding in allow:
            entry = {"rule": finding.rule_id, "path": finding.path, "reason": ALLOW_REASON}
            if entry not in entries:
                entries.append(entry)
        try:
            accept_dialog_allows(root, entries)
            parts.append("Allowed by the user (added to redhanded.config.json): " +
                         ", ".join("{} in {}".format(f.rule_id, _location(f)) for f in allow) + ".")
        except (ConfigError, GitError) as exc:
            parts.append("Could not add the allows the user chose ({}), so they count as real errors.".format(exc))
            fix = allow + fix
    if ignore:
        add_ignored(root, ignore)
        parts.append("Ignored by the user this time: " +
                     ", ".join("{} in {}".format(f.rule_id, _location(f)) for f in ignore) + ".")
    fix += rest
    if fix:
        parts.append("Real errors, as the user decided. Fix these, run the tests again, then stop:\n\n" +
                     _to_fix_text(fix))
    else:
        parts.append("Nothing left to fix. You may stop now.")
    return "redhanded: " + "\n\n".join(parts)


def decide(cwd: Path, elicit: Optional[Elicit]) -> str:
    """Ask the user about the open blocking findings; `elicit` is None when the client has no forms."""
    from .cli import evaluate  # late import: cli imports this module's neighbours

    root, findings, has_baseline = evaluate(Path(cwd), use_ignored=True)
    blocks = open_blocks(findings)
    if not blocks:
        return NOTHING
    if elicit is None:
        mark_ask_unavailable(root)
        return _no_decision(blocks)
    message, schema, asked = build_form(blocks, has_baseline)
    try:
        answer = elicit(message, schema)
    except Exception:  # noqa: BLE001 - a broken client is no decision
        answer = {"action": "cancel"}
    return apply_answer(root, asked, blocks[len(asked):], answer, has_baseline)
