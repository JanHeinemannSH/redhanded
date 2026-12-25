"""The receipt: what redhanded reports, as markdown for people and agents and as JSON."""
from __future__ import annotations

from dataclasses import asdict
from typing import Any, Dict, List, Optional

from . import __version__
from .model import FileChange, Finding
from .testfiles import unsupported_language

MAX_LISTED = 10  # unsupported files named on the receipt; the JSON has all of them
FOOTER = ("Allowed findings stay on the receipt. Only the user may allow a finding "
          "(comment: redhanded: allow <reason>; a finding without a line: an allow entry in redhanded.config.json).")


def _verdict(findings: List[Finding], unsupported: bool = False) -> str:
    open_findings = [f for f in findings if not f.allowed and not f.ignored]
    if any(f.severity == "block" for f in open_findings):
        return "blocked"
    if open_findings:
        return "warn"
    return "unsupported" if unsupported else "clean"  # nobody looked at those files


def _one_line(text: str) -> str:
    return " ".join(text.split())


def _location(finding: Finding) -> str:
    return finding.path if finding.line is None else "{}:{}".format(finding.path, finding.line)


def render_markdown(
    findings: List[Finding],
    base: str,
    checked_files: int,
    skipped: List[FileChange],
    rules_off: Optional[List[str]] = None,
    config_accepted: Optional[List[Dict[str, str]]] = None,
    notes: Optional[List[str]] = None,
    unsupported: Optional[List[FileChange]] = None,
) -> str:
    open_findings = [f for f in findings if not f.allowed and not f.ignored]
    blocks = sum(1 for f in open_findings if f.severity == "block")
    warns = len(open_findings) - blocks
    allowed = sum(1 for f in findings if f.allowed)
    ignored = sum(1 for f in findings if f.ignored and not f.allowed)
    verdict = _verdict(findings, bool(unsupported))
    parts = []
    if blocks:
        parts.append("{} blocking".format(blocks))
    if warns:
        parts.append("{} warning{}".format(warns, "" if warns == 1 else "s"))
    if allowed:
        parts.append("{} allowed".format(allowed))
    if ignored:
        parts.append("{} ignored".format(ignored))
    summary = ", ".join(parts) if parts else "no findings"
    lines = [
        "## redhanded receipt",
        "",
        "**{}**: {} ({} file{} checked against `{}`)".format(
            verdict.upper(), summary, checked_files, "" if checked_files == 1 else "s", base),
        "",
    ]
    if rules_off:
        lines += ["Rules switched off: {}".format(", ".join(rules_off)), ""]
    for entry in config_accepted or []:
        dialog = " (dialog)" if entry.get("source") == "dialog" else ""
        lines += ["Config accepted at {} (sha1 {}){}".format(entry["time"], entry["sha1"][:7], dialog), ""]
    if findings:
        for f in findings:
            if f.allowed:
                label, detail = "ALLOWED", "{} (allowed: {})".format(f.message, f.allow_reason)
            elif f.ignored:
                label, detail = "IGNORED", "{} (ignored by you in the redhanded dialog)".format(f.message)
            else:
                label, detail = f.severity.upper(), f.message
            lines += [
                "Verdict:  {}".format(label),
                "Rule:     {}".format(_one_line(f.rule_id)),
                "Location: {}".format(_one_line(_location(f))),
                "Detail:   {}".format(_one_line(detail)),
                "",
            ]
    if unsupported:
        lines.append("Language not supported (not checked, review by hand):")
        lines += ["- {}: {}".format(c.path, unsupported_language(c.path)) for c in unsupported[:MAX_LISTED]]
        if len(unsupported) > MAX_LISTED:
            lines.append("- and {} more".format(len(unsupported) - MAX_LISTED))
        lines.append("")
    if skipped:
        lines.append("Skipped (not checked):")
        lines += ["- {}: {}".format(c.path, c.skipped_reason) for c in skipped]
        lines.append("")
    for note in notes or []:
        lines += ["Note: {}".format(note), ""]
    lines.append(FOOTER)
    return "\n".join(lines) + "\n"


def to_json(
    findings: List[Finding],
    base: str,
    checked_files: int,
    skipped: List[FileChange],
    rules_off: Optional[List[str]] = None,
    config_accepted: Optional[List[Dict[str, str]]] = None,
    notes: Optional[List[str]] = None,
    unsupported: Optional[List[FileChange]] = None,
) -> Dict[str, Any]:
    receipt: Dict[str, Any] = {
        "version": __version__,
        "base": base,
        "checked_files": checked_files,
        "verdict": _verdict(findings, bool(unsupported)),
        "findings": [asdict(f) for f in findings],
        "skipped": [{"path": c.path, "reason": c.skipped_reason} for c in skipped],
        "unsupported": [{"path": c.path, "language": unsupported_language(c.path)} for c in unsupported or []],
        "rules_off": list(rules_off or []),
        "config_accepted": list(config_accepted or []),
    }
    if notes:  # only when there is something to say, so the shape stays the same otherwise
        receipt["notes"] = list(notes)
    return receipt
