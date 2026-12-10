"""Rules that apply to every language: deleted test files and weakened test config."""
from __future__ import annotations

import re
from collections import Counter
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Tuple

from ..model import FileChange, Finding
from ..testfiles import is_test_file, language_of
from . import javascript, python

# A deleted test file counts as moved if test files in the change set add this share of its lines,
# and at least this many of them (fewer only if the file has fewer): one shared `select *` of a
# two-line file is not a move.
MOVED_LINE_SHARE = 0.5
MOVED_MIN_LINES = 3

CONFIG_NAMES = {
    "pytest.ini", "pyproject.toml", "setup.cfg", "tox.ini", ".coveragerc", "package.json",
}
CONFIG_PREFIXES = ("jest.config.", "vitest.config.")
# Files where only the test and coverage tables count; the other config files are test config as a whole.
SECTIONED = ("pyproject.toml", "setup.cfg", "tox.ini")

_COMMENT_PREFIXES = ("#", ";", "//", "/*", "*")
_JEST_KEYS = ("testPathIgnorePatterns", "coveragePathIgnorePatterns", "modulePathIgnorePatterns")
_LIST_KEYS = _JEST_KEYS + ("exclude", "omit")

# pytest command line options that drop tests from the run.
_FLAG = re.compile(r"(?<![\w-])(?:--ignore(?:-glob)?|--deselect)(?:=|\s+)[^\s\"',]+")
_K_OPTION = re.compile(r"""(?<![\w-])-([km])(?:=|\s+)(?:\\?"([^"\\]*)\\?"|'([^']*)'|([^\s"'\\]+))""")  # -k / -m expressions
_NOT_WORD = re.compile(r"\bnot\b")
# ini/toml keys that hold an exclusion list: exclude, exclude_lines, exclude_also, omit
_ELEMENT_KEY = re.compile(r"(?i)^(?:exclude|omit)")
_QUOTED = re.compile(r"\"((?:[^\"\\]|\\.)*)\"|'([^']*)'")
# key -> number on the same line, e.g. `fail_under = 90`, `--cov-fail-under=90`, `"branches": 80,`
_THRESHOLD = re.compile(
    r"(?P<key>fail[_-]under|(?<![\w-])(?:branches|functions|lines|statements))"
    r"[\"']?\s*[=:]?\s*(?P<num>\d+(?:\.\d+)?)"
)
# `[tool.pytest.ini_options]`, `[[tool.x]]`, `[tool:pytest]`; array items like `["a"]` do not match.
_SECTION_HEADER = re.compile(r"^\s*\[{1,2}([^\[\]\"'=,]+)\]{1,2}\s*(?:[#;].*)?$")
_TOML_KEY = re.compile(r"^\s*([\w.\-\"']+)\s*=\s*(.*)$")
_INI_KEY = re.compile(r"^([^\s\[#;=:][^=:]*?)\s*[=:]\s*(.*)$")
_JS_KEY = re.compile(r"""["']?\b({})\b["']?\s*:\s*""".format("|".join(_LIST_KEYS)))
_JS_LINE_COMMENT = re.compile(r"(?m)(?:^|(?<=\s))//[^\n]*")
_JS_BLOCK_COMMENT = re.compile(r"/\*.*?\*/", re.DOTALL)


def _basename(path: str) -> str:
    return path.replace("\\", "/").rsplit("/", 1)[-1]


def _is_config_file(path: str) -> bool:
    name = _basename(path)
    return name in CONFIG_NAMES or name.startswith(CONFIG_PREFIXES)


# --- test-file-deleted -------------------------------------------------------------------------


def _content_lines(lines) -> List[str]:
    return [line.strip() for line in lines if line.strip()]


def carried_share(old_lines: Counter, new_lines: Counter) -> float:
    """Share of the old non-blank lines that the new lines carry; 0.0 if fewer than
    `MOVED_MIN_LINES` are shared (or all of them, for a shorter file)."""
    total = sum(old_lines.values())
    shared = sum((old_lines & new_lines).values())
    if total == 0 or shared < min(MOVED_MIN_LINES, total):
        return 0.0
    return shared / total


def _is_moved(deleted: FileChange, changes: List[FileChange]) -> bool:
    """True if test files in the change set carry the deleted file's content.

    Covers a plain `mv` (new file), and a paste into an existing test file (added lines).
    """
    old_text = deleted.old_text or ""
    old_lines = Counter(_content_lines(old_text.split("\n")))
    total = sum(old_lines.values())
    for other in changes:
        if other is deleted or other.status == "D" or not is_test_file(other.path):
            continue
        if other.status == "A" and other.new_text == old_text:
            return True
        if total == 0:
            continue
        added = Counter(_content_lines(text for _, text in other.added))
        if carried_share(old_lines, added) >= MOVED_LINE_SHARE:
            return True
    return False


def _holds_tests(deleted: FileChange, root: Path) -> bool:
    """True if a deleted file held tests: a test function or an assertion (Python, JavaScript), or a
    singular test of a dbt project. An empty `__init__.py`, a helper without assertions or a fixture
    file did not."""
    language = language_of(deleted.path, root=root)
    if language == "python":
        return python.holds_tests(deleted.old_text or "")
    if language == "javascript":
        return javascript.holds_tests(deleted.old_text or "")
    return language == "dbt"


def check_test_file_deleted(changes: List[FileChange], root: Path) -> List[Finding]:
    """A deleted test file whose tests did not move to another test file. A deleted file under a
    test folder that held no tests (see `_holds_tests`) is not reported."""
    findings = []
    for change in changes:
        if change.status != "D" or not is_test_file(change.path) or not _holds_tests(change, root):
            continue
        if _is_moved(change, changes):
            continue
        findings.append(Finding(
            "test-file-deleted", "block", change.path, None,
            "Test file {} was deleted and its content does not appear in a new test file.".format(change.path),
        ))
    return findings


# --- test-config-weakened: exclusion items -----------------------------------------------------


def _in_test_section(name: str, section: Optional[str]) -> bool:
    if section is None:
        return False
    if name == "pyproject.toml":
        return section.startswith(("tool.pytest", "tool.coverage"))
    return section in ("tool:pytest", "pytest") or section.startswith("coverage:")


def _strip_comment(text: str, toml: bool) -> str:
    """Drop a trailing `#` comment. TOML: outside of quotes; ini: after whitespace."""
    if not toml:
        return re.sub(r"\s#.*$", "", text)
    quote: Optional[str] = None
    for i, ch in enumerate(text):
        if quote:
            if ch == quote:
                quote = None
        elif ch in "\"'":
            quote = ch
        elif ch == "#":
            return text[:i].rstrip()
    return text


def _normalize(value: str) -> str:
    """Spelling-independent form of a pattern: no surrounding quotes, no trailing slashes."""
    value = value.strip().strip("\"'`").strip()
    return value.rstrip("/") or value


def _normalize_flag(token: str) -> str:
    """`--ignore tests/slow/` and `--ignore=tests/slow` are the same item."""
    option, value = re.split(r"=|\s+", token.strip(), maxsplit=1)
    return "{}={}".format(option, _normalize(value))


def _bracket_delta(text: str) -> int:
    bare = _QUOTED.sub("", text)
    return bare.count("[") - bare.count("]")


def _toml_text(text: str) -> str:
    """Strings of a TOML value joined by spaces; strings with spaces stay quoted."""
    strings = [a or b for a, b in _QUOTED.findall(text)]
    if not strings:
        return text
    return " ".join('"{}"'.format(s) if " " in s else s for s in strings)


def _ini_entries(text: str, toml: bool) -> Iterator[Tuple[Optional[str], str, List[Tuple[int, str]]]]:
    """Yield (section, key, [(line number, text), ...]) for every key with its continuation lines."""
    section: Optional[str] = None
    key: Optional[str] = None
    parts: List[Tuple[int, str]] = []
    depth = 0
    for number, raw in enumerate(text.split("\n"), 1):
        stripped = raw.strip()
        if not stripped or stripped.startswith(("#", ";")):
            continue
        raw = _strip_comment(raw, toml)
        stripped = raw.strip()
        if not stripped:
            continue
        if depth > 0:  # inside a multi-line TOML array
            parts.append((number, stripped))
            depth += _bracket_delta(stripped)
            continue
        header = _SECTION_HEADER.match(raw)
        if header:
            if key is not None:
                yield section, key, parts
            key, parts = None, []
            section = header.group(1).strip()
        elif not toml and raw[0] in " \t" and key is not None:  # ini continuation line
            parts.append((number, stripped))
        else:
            match = (_TOML_KEY if toml else _INI_KEY).match(raw)
            if match:
                if key is not None:
                    yield section, key, parts
                key = match.group(1).strip("\"'")
                parts = [(number, match.group(2))]
                depth = _bracket_delta(match.group(2)) if toml else 0
    if key is not None:
        yield section, key, parts


def _entry_items(toml: bool, key: str, parts: List[Tuple[int, str]]) -> Dict[str, int]:
    items: Dict[str, int] = {}
    texts = [_toml_text(t) if toml else t for _, t in parts]
    joined = " ".join(texts)

    def line_of(needle: str) -> int:
        for (number, _), text in zip(parts, texts):
            if needle in text:
                return number
        return parts[0][0]

    for match in _FLAG.finditer(joined):
        token = _normalize_flag(match.group(0))
        items.setdefault(token, line_of(re.split(r"[=\s]+", match.group(0).strip())[-1]))
    for match in _K_OPTION.finditer(joined):
        expression = match.group(2) or match.group(3) or match.group(4)
        if _NOT_WORD.search(expression):
            items.setdefault("-{} {}".format(match.group(1), " ".join(expression.split())),
                             line_of(expression.split()[0]))
    if _ELEMENT_KEY.match(key):
        for (number, raw), text in zip(parts, texts):
            if toml:
                elements = [a or b for a, b in _QUOTED.findall(raw)]
            else:
                elements = text.split(",")
            for element in elements:
                element = _normalize(element)
                if element:
                    items.setdefault("{}: {}".format(key, element), number)
    return items


def _ini_items(name: str, text: str) -> Dict[str, int]:
    toml = name == "pyproject.toml"
    items: Dict[str, int] = {}
    for section, key, parts in _ini_entries(text, toml):
        if name in SECTIONED and not _in_test_section(name, section):
            continue
        for item, number in _entry_items(toml, key, parts).items():
            items.setdefault(item, number)
    return items


def _blank_comments(text: str) -> str:
    """Replace JS comments by spaces, keeping offsets and line breaks."""
    def blank(match) -> str:
        return re.sub(r"[^\n]", " ", match.group(0))
    return _JS_LINE_COMMENT.sub(blank, _JS_BLOCK_COMMENT.sub(blank, text))


def _json_enclosing_keys(text: str, offset: int) -> Optional[List[Optional[str]]]:
    """Keys of the objects/arrays that enclose a text offset in JSON, or None if unsure."""
    stack: List[Optional[str]] = []
    last_key: Optional[str] = None
    i = 0
    while i < offset:
        ch = text[i]
        if ch == '"':
            j = i + 1
            while j < len(text) and text[j] != '"':
                j += 2 if text[j] == "\\" else 1
            k = j + 1
            while k < len(text) and text[k] in " \t\r\n":
                k += 1
            if k < len(text) and text[k] == ":":
                last_key = text[i + 1:j]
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


def _array_elements(text: str, start: int) -> List[Tuple[int, int]]:
    """(start, end) offsets of the top-level elements of the array that opens at text[start]."""
    spans: List[Tuple[int, int]] = []
    depth = 0
    quote: Optional[str] = None
    segment = start + 1
    i = start
    while i < len(text):
        ch = text[i]
        if quote:
            if ch == "\\":
                i += 1
            elif ch == quote:
                quote = None
        elif ch in "\"'`":
            quote = ch
        elif ch in "[{(":
            depth += 1
        elif ch in "]})":
            depth -= 1
            if depth == 0:
                spans.append((segment, i))
                break
        elif ch == "," and depth == 1:
            spans.append((segment, i))
            segment = i + 1
        i += 1
    return spans


def _js_items(name: str, text: str) -> Dict[str, int]:
    """Entries of the exclusion lists in jest/vitest configs and package.json."""
    blanked = _blank_comments(text)
    items: Dict[str, int] = {}
    for match in _JS_KEY.finditer(blanked):
        key = match.group(1)
        if name == "package.json" and key not in _JEST_KEYS:
            keys = _json_enclosing_keys(blanked, match.start())
            if keys is None or not ("jest" in keys or "vitest" in keys):
                continue
        start = match.end()
        if blanked[start:start + 1] == "[":
            spans = _array_elements(blanked, start)
        else:
            end = start
            while end < len(blanked) and blanked[end] not in ",}\n":
                end += 1
            spans = [(start, end)]
        for begin, end in spans:
            element = _normalize(blanked[begin:end])
            if element:
                offset = begin + len(blanked[begin:end]) - len(blanked[begin:end].lstrip())
                items.setdefault("{}: {}".format(key, element), blanked.count("\n", 0, offset) + 1)
    return items


def _exclusion_items(name: str, text: str) -> Dict[str, int]:
    """Items that exclude tests or coverage from a run, each with its first line number."""
    if name == "package.json" or name.startswith(CONFIG_PREFIXES):
        return _js_items(name, text)
    return _ini_items(name, text)


# --- test-config-weakened: thresholds ----------------------------------------------------------


def _thresholds(name: str, text: str) -> Dict[str, List[Tuple[float, int]]]:
    """key -> [(value, line)] sorted from the strictest value down."""
    found: Dict[str, List[Tuple[float, int]]] = {}
    section: Optional[str] = None
    for number, line in enumerate(text.split("\n"), 1):
        header = _SECTION_HEADER.match(line)
        if header:
            section = header.group(1).strip()
        if line.strip().startswith(_COMMENT_PREFIXES):
            continue
        if name in SECTIONED and not _in_test_section(name, section):
            continue
        for match in _THRESHOLD.finditer(line):
            key = match.group("key").replace("-", "_")
            found.setdefault(key, []).append((float(match.group("num")), number))
    for values in found.values():
        values.sort(key=lambda pair: -pair[0])
    return found


def _family(path: str) -> Tuple[str, str]:
    """(tool family, directory): only config files of one tool in one folder take over each other's settings."""
    normalized = path.replace("\\", "/")
    directory = normalized.rsplit("/", 1)[0] if "/" in normalized else ""
    name = _basename(path)
    tool = "javascript" if name == "package.json" or name.startswith(CONFIG_PREFIXES) else "python"
    return tool, directory


def _threshold_findings(group: List[FileChange]) -> List[Finding]:
    """Thresholds of a config family: each old value needs a new value >= it in any file of the family."""
    old: Dict[str, List[Tuple[float, str]]] = {}
    new: Dict[str, List[Tuple[float, str, int]]] = {}
    for change in group:
        name = _basename(change.path)
        for key, values in _thresholds(name, change.old_text or "").items():
            old.setdefault(key, []).extend((value, change.path) for value, _ in values)
        for key, values in _thresholds(name, change.new_text or "").items():
            new.setdefault(key, []).extend((value, change.path, line) for value, line in values)
    findings = []
    for key, old_values in old.items():
        free = sorted(new.get(key, []), key=lambda item: item[0])
        unmatched = []
        for value, path in sorted(old_values, key=lambda item: -item[0]):
            fit = next((item for item in free if item[0] >= value), None)
            if fit is None:
                unmatched.append((value, path))
            else:
                free.remove(fit)
        free.sort(key=lambda item: -item[0])
        for index, (before, old_path) in enumerate(unmatched):
            if index >= len(free):
                findings.append(Finding(
                    "test-config-weakened", "block", old_path, None,
                    "{} removes the {} threshold (was {:g}) without a replacement.".format(
                        old_path, key, before),
                ))
            elif free[index][0] < before:
                after, path, line = free[index]
                findings.append(Finding(
                    "test-config-weakened", "block", path, line,
                    "{} lowers {} from {:g} to {:g}.".format(path, key, before, after),
                ))
    return findings


def check_test_config_weakened(changes: List[FileChange], root: Path) -> List[Finding]:
    """Compare config files with their old versions, family by family.

    A deleted file counts as an empty new version. An item or threshold that moves to another
    config file of the same tool family in the same folder is not a change.
    """
    families: Dict[Tuple[str, str], List[FileChange]] = {}
    for change in changes:
        if _is_config_file(change.path):
            families.setdefault(_family(change.path), []).append(change)
    findings = []
    for group in families.values():
        known = set()
        for change in group:
            known.update(_exclusion_items(_basename(change.path), change.old_text or ""))
        for change in group:
            added = _exclusion_items(_basename(change.path), change.new_text or "")
            for item, line in sorted(added.items(), key=lambda pair: pair[1]):
                if item not in known:
                    findings.append(Finding(
                        "test-config-weakened", "block", change.path, line,
                        "{} adds '{}', which can exclude tests or coverage from the run.".format(
                            change.path, item),
                    ))
        findings.extend(_threshold_findings(group))
    return findings


RULES = {
    "test-file-deleted": ("block", check_test_file_deleted),
    "test-config-weakened": ("block", check_test_config_weakened),
}
