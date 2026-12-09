"""Allow comments and config allows: how a finding is marked as accepted.

A finding is allowed by an allow comment, `redhanded: allow <reason>`, in any comment style
(`#`, `//`, `--`, `/* */`, `<!-- -->`). The comment has to be an added line of the same file,
so an old comment cannot allow a new cheat. The reason must not be empty.

* Finding with a line: the comment sits on that line or up to 2 lines above it.
* Finding without a line (deleted files, removed tests, removed thresholds): the comment can be
  on any added line of the same file. A deleted file has no added lines, so it can only be
  allowed in `redhanded.config.json` (`"allow": [{"rule", "path", "reason"}]`, matching on rule
  id and the exact repo-relative path with forward slashes).
"""
from __future__ import annotations

import re
from typing import Dict, List, Optional

from .model import FileChange, Finding

_ALLOW = re.compile(r"redhanded:\s*allow\s+(\S.*)")
_COMMENT_END = re.compile(r"\s*(?:\*/|-->)\s*$")
_LINES_ABOVE = 2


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
        reason = configured.get((finding.rule_id, finding.path))
        if reason is None:
            for number, comment in by_path.get(finding.path, []):
                if finding.line is None or finding.line - _LINES_ABOVE <= number <= finding.line:
                    reason = comment
                    break
        if reason is not None:
            finding.allowed = True
            finding.allow_reason = reason
    return findings
