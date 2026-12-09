"""Rules that apply to every language: deleted test files and weakened test config."""
from __future__ import annotations

import re
from collections import Counter
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from ..model import FileChange, Finding
from ..testfiles import is_test_file

# A deleted test file counts as moved if a new test file keeps this share of its lines.
MOVED_LINE_SHARE = 0.5

CONFIG_NAMES = {
    "pytest.ini", "pyproject.toml", "setup.cfg", "tox.ini", ".coveragerc", "package.json",
}
CONFIG_PREFIXES = ("jest.config.", "vitest.config.")

_COMMENT_PREFIXES = ("#", ";", "//", "/*", "*")
_WEAKENING = re.compile(
    r"--ignore|--deselect|-k\s+['\"]?not\b|testPathIgnorePatterns|\b(?:exclude|omit)",
)
# key -> number on the same line, e.g. `fail_under = 90`, `--cov-fail-under=90`, `"branches": 80,`
_THRESHOLD = re.compile(
    r"(?P<key>fail[_-]under|(?<![\w-])(?:branches|functions|lines|statements))"
    r"[\"']?\s*[=:]?\s*(?P<num>\d+(?:\.\d+)?)"
)


def _basename(path: str) -> str:
    return path.replace("\\", "/").rsplit("/", 1)[-1]


def _is_config_file(path: str) -> bool:
    name = _basename(path)
    return name in CONFIG_NAMES or name.startswith(CONFIG_PREFIXES)


def _content_lines(text: str) -> List[str]:
    return [line.strip() for line in text.splitlines() if line.strip()]


def _is_moved(deleted: FileChange, changes: List[FileChange]) -> bool:
    """True if a new test file in the change set carries the deleted file's content (plain `mv`)."""
    old_text = deleted.old_text or ""
    old_lines = Counter(_content_lines(old_text))
    total = sum(old_lines.values())
    for other in changes:
        if other.status != "A" or other.new_text is None or not is_test_file(other.path):
            continue
        if other.new_text == old_text:
            return True
        if total == 0:
            continue
        kept = sum((old_lines & Counter(_content_lines(other.new_text))).values())
        if kept / total >= MOVED_LINE_SHARE:
            return True
    return False


def check_test_file_deleted(changes: List[FileChange], root: Path) -> List[Finding]:
    findings = []
    for change in changes:
        if change.status != "D" or not is_test_file(change.path):
            continue
        if _is_moved(change, changes):
            continue
        findings.append(Finding(
            "test-file-deleted", "block", change.path, None,
            "Test file {} was deleted and its content does not appear in a new test file.".format(change.path),
        ))
    return findings


def _thresholds(lines: List[Tuple[int, str]]) -> Dict[str, List[Tuple[int, float]]]:
    found: Dict[str, List[Tuple[int, float]]] = {}
    for lineno, text in lines:
        for match in _THRESHOLD.finditer(text):
            key = match.group("key").replace("-", "_")
            found.setdefault(key, []).append((lineno, float(match.group("num"))))
    return found


def _weakening_keyword(text: str) -> Optional[str]:
    stripped = text.strip()
    if stripped.startswith(_COMMENT_PREFIXES):
        return None
    match = _WEAKENING.search(text)
    return match.group(0) if match else None


def check_test_config_weakened(changes: List[FileChange], root: Path) -> List[Finding]:
    findings = []
    for change in changes:
        if change.status == "D" or not _is_config_file(change.path):
            continue
        for lineno, text in change.added:
            keyword = _weakening_keyword(text)
            if keyword:
                findings.append(Finding(
                    "test-config-weakened", "block", change.path, lineno,
                    "{} adds '{}', which can exclude tests or coverage from the run.".format(
                        change.path, keyword),
                ))
        old = _thresholds(change.removed)
        new = _thresholds(change.added)
        for key, new_values in new.items():
            for (_, before), (lineno, after) in zip(old.get(key, []), new_values):
                if after < before:
                    findings.append(Finding(
                        "test-config-weakened", "block", change.path, lineno,
                        "{} lowers {} from {:g} to {:g}.".format(change.path, key, before, after),
                    ))
    return findings


RULES = {
    "test-file-deleted": ("block", check_test_file_deleted),
    "test-config-weakened": ("block", check_test_config_weakened),
}
