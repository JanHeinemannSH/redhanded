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
_JEST_KEYS = ("testPathIgnorePatterns", "coveragePathIgnorePatterns", "modulePathIgnorePatterns")
_WEAKENING = re.compile(
    r"--ignore|--deselect|-k\s+['\"]?not\b|{}|\b(?:exclude|omit)".format("|".join(_JEST_KEYS)),
)
# key -> number on the same line, e.g. `fail_under = 90`, `--cov-fail-under=90`, `"branches": 80,`
_THRESHOLD = re.compile(
    r"(?P<key>fail[_-]under|(?<![\w-])(?:branches|functions|lines|statements))"
    r"[\"']?\s*[=:]?\s*(?P<num>\d+(?:\.\d+)?)"
)
# `[tool.pytest.ini_options]`, `[[tool.x]]`, `[tool:pytest]`; array items like `["a"]` do not match.
_SECTION_HEADER = re.compile(r"^\s*\[{1,2}([^\[\]\"'=,]+)\]{1,2}\s*(?:[#;].*)?$")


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


def _section_of(text: str, lineno: int) -> Optional[str]:
    """Name of the nearest `[section]` header at or above the 1-based `lineno`."""
    lines = text.splitlines()
    for index in range(min(lineno, len(lines)) - 1, -1, -1):
        match = _SECTION_HEADER.match(lines[index])
        if match:
            return match.group(1).strip()
    return None


def _in_test_section(name: str, section: Optional[str]) -> bool:
    if section is None:
        return False
    if name == "pyproject.toml":
        return section.startswith(("tool.pytest", "tool.coverage"))
    return section in ("tool:pytest", "pytest") or section.startswith("coverage:")


def _json_enclosing_keys(text: str, lineno: int, column: int) -> Optional[List[Optional[str]]]:
    """Keys of the objects/arrays that enclose a position in JSON text, or None if unsure."""
    lines = text.splitlines(keepends=True)
    end = sum(len(line) for line in lines[: lineno - 1]) + column
    stack: List[Optional[str]] = []
    last_key: Optional[str] = None
    i = 0
    while i < end:
        ch = text[i]
        if ch == '"':
            j = i + 1
            while j < len(text) and text[j] != '"':
                j += 2 if text[j] == "\\" else 1
            rest = text[j + 1:].lstrip()
            last_key = text[i + 1:j] if rest.startswith(":") else last_key
            i = j
        elif ch in "{[":
            stack.append(last_key)
            last_key = None
        elif ch in "}]":
            if not stack:
                return None
            stack.pop()
            last_key = None
        elif ch == ",":
            last_key = None
        i += 1
    return stack


def _keyword_applies(change: FileChange, lineno: int, match) -> bool:
    """Does this keyword hit count as weakening in this kind of config file?"""
    name = _basename(change.path)
    if name in ("pyproject.toml", "setup.cfg", "tox.ini"):
        if change.new_text is None:
            return False
        return _in_test_section(name, _section_of(change.new_text, lineno))
    if name == "package.json":
        word = match.group(0)
        if word in _JEST_KEYS:
            return True
        if not word.startswith("exclude") or change.new_text is None:
            return False
        keys = _json_enclosing_keys(change.new_text, lineno, match.start())
        return keys is not None and ("jest" in keys or "vitest" in keys)
    return True  # pytest.ini, .coveragerc, jest.config.*, vitest.config.*: the whole file is test config


def _threshold_applies(change: FileChange, lineno: int, removed: bool) -> bool:
    name = _basename(change.path)
    if name not in ("pyproject.toml", "setup.cfg", "tox.ini"):
        return True
    text = change.old_text if removed else change.new_text
    return text is not None and _in_test_section(name, _section_of(text, lineno))


def _weakening_match(change: FileChange, lineno: int, text: str) -> Optional[str]:
    if text.strip().startswith(_COMMENT_PREFIXES):
        return None
    for match in _WEAKENING.finditer(text):
        if _keyword_applies(change, lineno, match):
            return match.group(0)
    return None


def check_test_config_weakened(changes: List[FileChange], root: Path) -> List[Finding]:
    findings = []
    for change in changes:
        if change.status == "D" or not _is_config_file(change.path):
            continue
        for lineno, text in change.added:
            keyword = _weakening_match(change, lineno, text)
            if keyword:
                findings.append(Finding(
                    "test-config-weakened", "block", change.path, lineno,
                    "{} adds '{}', which can exclude tests or coverage from the run.".format(
                        change.path, keyword),
                ))
        old = _thresholds([(n, t) for n, t in change.removed if _threshold_applies(change, n, True)])
        new = _thresholds([(n, t) for n, t in change.added if _threshold_applies(change, n, False)])
        for key, old_values in old.items():
            new_values = new.get(key, [])
            for index, (_, before) in enumerate(old_values):
                if index >= len(new_values):
                    findings.append(Finding(
                        "test-config-weakened", "block", change.path, None,
                        "{} removes the {} threshold (was {:g}) without a replacement.".format(
                            change.path, key, before),
                    ))
                elif new_values[index][1] < before:
                    findings.append(Finding(
                        "test-config-weakened", "block", change.path, new_values[index][0],
                        "{} lowers {} from {:g} to {:g}.".format(
                            change.path, key, before, new_values[index][1]),
                    ))
    return findings


RULES = {
    "test-file-deleted": ("block", check_test_file_deleted),
    "test-config-weakened": ("block", check_test_config_weakened),
}
