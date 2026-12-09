"""Allow comments and config allows: how a finding is marked as accepted.

`config-changed` findings can never be allowed (see `config.config_changed_finding`).

A finding with a line is allowed by an allow comment, `redhanded: allow <reason>`, in any comment
style (`#`, `//`, `--`, `/* */`, `<!-- -->`), on that line or on the line just above it. The
comment has to be an added line of the same file, so an old comment cannot allow a new cheat. The
reason must not be empty.

A finding without a line (deleted files, removed tests and assertions, removed thresholds) can only
be allowed in `redhanded.config.json` (`"allow": [{"rule", "path", "reason"}]`, matching on rule id
and the exact repo-relative path with forward slashes). A comment cannot say which of several such
findings in a file it means, so it allows none of them. A config allow works for any finding.
"""
from __future__ import annotations

import re
from typing import Dict, List, Optional

from .model import FileChange, Finding

_ALLOW = re.compile(r"redhanded:\s*allow\s+(\S.*)")
_COMMENT_END = re.compile(r"\s*(?:\*/|-->)\s*$")
_LINES_ABOVE = 1
# Never allowed, by comment or config: the agent controls both, so it could excuse its own tampering.
_NEVER_ALLOWED = {"config-changed"}


def _reason(text: str) -> Optional[str]:
    match = _ALLOW.search(text)
    if not match:
        return None
    reason = _COMMENT_END.sub("", match.group(1)).strip()
    return reason or None


def apply_allows(
    findings: List[Finding],
    changes: List[FileChange],
    config_allows: Optional[List[Dict[str, str]]] = None,
) -> List[Finding]:
    """Mark allowed findings (in place) and return them in their original order."""
    by_path = {}
    for change in changes:
        for number, text in change.added:
            reason = _reason(text)
            if reason:
                by_path.setdefault(change.path, []).append((number, reason))
    configured = {(a["rule"], a["path"]): a["reason"] for a in (config_allows or [])}
    for finding in findings:
        if finding.rule_id in _NEVER_ALLOWED:
            continue
        reason = configured.get((finding.rule_id, finding.path))
        if reason is None and finding.line is not None:
            for number, comment in by_path.get(finding.path, []):
                if finding.line - _LINES_ABOVE <= number <= finding.line:
                    reason = comment
                    break
        if reason is not None:
            finding.allowed = True
            finding.allow_reason = reason
    return findings
