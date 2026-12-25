"""Rules that apply to every language: deleted test files and weakened test config."""
from __future__ import annotations

import json
import re
import shlex
from collections import Counter
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Tuple

from ..model import FileChange, Finding
from ..testfiles import is_test_file, language_of
from . import csharp, dotnet, javascript, python

# A deleted test file counts as moved if test files in the change set add this share of its lines,
# and at least this many of them (fewer only if the file has fewer): one shared `select *` of a
# two-line file is not a move.
MOVED_LINE_SHARE = 0.5
MOVED_MIN_LINES = 3

CONFIG_NAMES = {
    "pytest.ini", "pyproject.toml", "setup.cfg", "tox.ini", ".coveragerc", "package.json",
}
CONFIG_PREFIXES = ("jest.config.", "vitest.config.", "playwright.config.", ".mocharc.", ".nycrc", ".c8rc")
# Files where only the test and coverage tables count; the other config files are test config as a whole.
SECTIONED = ("pyproject.toml", "setup.cfg", "tox.ini")

_COMMENT_PREFIXES = ("#", ";", "//", "/*", "*")
_JEST_KEYS = ("testPathIgnorePatterns", "coveragePathIgnorePatterns", "modulePathIgnorePatterns")
# Keys that drop tests from a run when an entry is added (playwright `testIgnore`, mocha `ignore`).
_LIST_KEYS = _JEST_KEYS + ("exclude", "omit", "testIgnore", "ignore")
# Keys that select which tests run: removing an entry runs fewer tests.
_SELECT_KEYS = ("testMatch", "testRegex", "roots", "include", "spec", "testDir")
# Keys whose name alone does not say they belong to the test run.
_GENERIC_KEYS = ("include", "exclude", "ignore")
# package.json keys whose nested lists belong to a test tool.
_TOOL_KEYS = ("jest", "vitest", "mocha", "nyc", "c8")

# pytest command line options that drop tests from the run.
_FLAG = re.compile(r"(?<![\w-])(?:--ignore(?:-glob)?|--deselect)(?:=|\s+)[^\s\"',]+")
_K_OPTION = re.compile(r"""(?<![\w-])-([km])(?:=|\s+)(?:\\?"([^"\\]*)\\?"|'([^']*)'|([^\s"'\\]+))""")  # -k / -m expressions
# pytest options that run no tests or drop the Python test collector.
_RUN_FLAG = re.compile(r"(?<![\w-])(?:--co|--collect-only|-p\s*no:(?:python|unittest|doctest|cov|pytest_cov|nose))(?![\w-])")
# ini keys that decide which files, classes and functions pytest collects.
_DISCOVERY_KEY = re.compile(r"^python_(?:files|classes|functions)$")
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
_JS_KEY = re.compile(r"""["']?\b({})\b["']?\s*:\s*""".format("|".join(_LIST_KEYS + _SELECT_KEYS)))
_JS_TOKENS = re.compile(
    r"""(?P<string>"(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*'|`(?:[^`\\]|\\.)*`)"""
    r"|/\*.*?\*/|(?:^|(?<=\s))//[^\n]*",
    re.DOTALL | re.MULTILINE,
)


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
    """True if a deleted file held tests: a test function or an assertion (Python, JavaScript, C#), or a
    singular test of a dbt project. An empty `__init__.py`, a helper without assertions or a fixture
    file did not."""
    language = language_of(deleted.path, root=root)
    if language == "python":
        return python.holds_tests(deleted.old_text or "")
    if language == "javascript":
        return javascript.holds_tests(deleted.old_text or "")
    if language == "csharp":
        return csharp.holds_tests(deleted.old_text or "")
    return language == "dbt"


def check_test_file_deleted(changes: List[FileChange], root: Path) -> List[Finding]:
    """A deleted test file whose tests did not move to another test file. A deleted file under a
    test folder that held no tests (see `_holds_tests`) is not reported."""
    findings = []
    for change in changes:
        if change.status == "R" and change.old_path and _renamed_out_of_discovery(change, root):
            findings.append(Finding(
                "test-file-deleted", "block", change.old_path, None,
                "Test file {} was renamed to {}, which the test runner does not collect by default.".format(
                    change.old_path, change.path),
            ))
            continue
        if change.status != "D" or not is_test_file(change.path) or not _holds_tests(change, root):
            continue
        if _is_moved(change, changes):
            continue
        findings.append(Finding(
            "test-file-deleted", "block", change.path, None,
            "Test file {} was deleted and its content does not appear in a new test file.".format(change.path),
        ))
    return findings


def _collected_by_default(path: str) -> bool:
    """Whether the default test discovery still finds this file. Python: pytest's `test_*.py` and
    `*_test.py`, and Django's `test*.py`. JS/TS, C# and dbt: the same names `is_test_file` accepts."""
    name = _basename(path)
    if name.endswith(".py"):
        return name.startswith("test") or name.endswith("_test.py")
    return is_test_file(path)


def _renamed_out_of_discovery(change: FileChange, root: Path) -> bool:
    old_path = change.old_path or ""
    if not is_test_file(old_path) or _basename(old_path) == "conftest.py" or not _collected_by_default(old_path):
        return False
    old = FileChange(path=old_path, old_path=None, status="D", added=[], removed=[],
                     old_text=change.old_text, new_text=None, skipped_reason=None)
    if not _holds_tests(old, root):
        return False
    return _ext_family(old_path) != _ext_family(change.path) or not _collected_by_default(change.path)


def _ext_family(path: str) -> str:
    ext = _basename(path).rsplit(".", 1)[-1].lower() if "." in _basename(path) else ""
    if ext in ("js", "jsx", "ts", "tsx", "mjs", "cjs", "mts", "cts"):
        return "js"
    return ext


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
        expression = next((g for g in match.group(2, 3, 4) if g is not None), "")
        if expression.strip():  # any -k/-m expression narrows the run; an empty one selects everything
            items.setdefault("-{} {}".format(match.group(1), " ".join(expression.split())),
                             line_of(expression.split()[0]))
    for match in _RUN_FLAG.finditer(joined):
        items.setdefault(" ".join(match.group(0).split()), line_of(match.group(0).split()[0]))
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
    """Replace JS comments by spaces, keeping offsets and line breaks. `/*` and `//` inside a
    string (`"**/*.test.js"`, `"http://x"`) are not comments."""
    def blank(match) -> str:
        if match.group("string"):
            return match.group(0)
        return re.sub(r"[^\n]", " ", match.group(0))
    return _JS_TOKENS.sub(blank, text)


def _json_enclosing_keys(text: str, offset: int) -> Optional[List[Optional[str]]]:
    """Keys of the objects/arrays that enclose a text offset in JSON or a JS object literal
    (unquoted and 'single-quoted' keys too), or None if unsure."""
    stack: List[Optional[str]] = []
    last_key: Optional[str] = None
    i = 0
    while i < offset:
        ch = text[i]
        if ch in "\"'`":
            j = i + 1
            while j < len(text) and text[j] != ch:
                j += 2 if text[j] == "\\" else 1
            k = j + 1
            while k < len(text) and text[k] in " \t\r\n":
                k += 1
            if k < len(text) and text[k] == ":":
                last_key = text[i + 1:j]
            i = j
        elif (ch.isalpha() or ch in "_$") and (i == 0 or not (text[i - 1].isalnum() or text[i - 1] in "_$.")):
            j = i
            while j < len(text) and (text[j].isalnum() or text[j] in "_$"):
                j += 1
            k = j
            while k < len(text) and text[k] in " \t\r\n":
                k += 1
            if k < len(text) and text[k] == ":":
                last_key = text[i:j]
            i = j - 1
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


def _js_items(name: str, text: str, keys_wanted=_LIST_KEYS) -> Dict[str, int]:
    """Entries of the exclusion lists (or, with `_SELECT_KEYS`, the selection lists) in JS test
    configs and package.json."""
    blanked = _blank_comments(text)
    items: Dict[str, int] = {}
    for match in _JS_KEY.finditer(blanked):
        key = match.group(1)
        if key not in keys_wanted:
            continue
        if name == "package.json" and key not in _JEST_KEYS:
            keys = _json_enclosing_keys(blanked, match.start())
            if keys is None or not any(tool in keys for tool in _TOOL_KEYS):
                continue
        elif key in _GENERIC_KEYS and name.startswith(("jest.config.", "vitest.config.", "playwright.config.")):
            # `include`/`exclude` also appear in build settings (vite `optimizeDeps.include`)
            keys = _json_enclosing_keys(blanked, match.start()) or []
            if not any(k in ("test", "coverage") for k in keys):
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


def _is_js_config(name: str) -> bool:
    return name == "package.json" or name.startswith(CONFIG_PREFIXES)


def _selection_items(name: str, text: str) -> Dict[str, int]:
    """Entries of lists that select which tests run (jest `testMatch`, vitest `include`, pytest
    `python_files`)."""
    if _is_js_config(name):
        return _js_items(name, text, _SELECT_KEYS)
    toml = name == "pyproject.toml"
    items: Dict[str, int] = {}
    for section, key, parts in _ini_entries(text, toml):
        if not _DISCOVERY_KEY.match(key) or (name in SECTIONED and not _in_test_section(name, section)):
            continue
        for number, raw in parts:
            text_part = _toml_text(raw) if toml else raw
            elements = [a or b for a, b in _QUOTED.findall(raw)] if toml else text_part.replace(",", " ").split()
            for element in elements:
                element = _normalize(element)
                if element:
                    items.setdefault("{}: {}".format(key, element), number)
    return items


# pytest's defaults, in force while a key is not set.
_DISCOVERY_DEFAULTS = {
    "python_files": ("test_*.py", "*_test.py"),
    "python_classes": ("Test",),
    "python_functions": ("test",),
}


def _with_defaults(old_items: Dict[str, int], kept: set) -> Dict[str, int]:
    """Old selection entries, plus pytest's defaults for a discovery key that the new config sets
    for the first time (`python_files = check_*.py` replaces `test_*.py`)."""
    items = dict(old_items)
    for key, defaults in _DISCOVERY_DEFAULTS.items():
        prefix = key + ": "
        if any(k.startswith(prefix) for k in kept) and not any(k.startswith(prefix) for k in old_items):
            for value in defaults:
                items.setdefault(prefix + value, 0)
    return items


def _brace_expansions(pattern: str) -> List[str]:
    """`src/*.{test,spec}.ts` -> `src/*.test.ts`, `src/*.spec.ts` (one level)."""
    match = re.search(r"\{([^{}]*)\}", pattern)
    if not match:
        return [pattern]
    return [pattern[:match.start()] + alt + pattern[match.end():] for alt in match.group(1).split(",")]


def _still_selected(item: str, kept: set) -> bool:
    """A removed selection entry is still covered when a new entry widens it: the same pattern with
    more alternatives (`*.test.ts` -> `*.{test,spec}.ts`) or more file types (`*.js` -> `*.[jt]s?(x)`)."""
    key, _, old = item.partition(": ")
    stem = old.rsplit(".", 1)[0] if "." in old.rsplit("/", 1)[-1] else old
    for other in kept:
        other_key, _, new = other.partition(": ")
        if other_key != key:
            continue
        if old in _brace_expansions(new) or (stem and new.startswith(stem) and len(new) > len(stem)):
            return True
    return False


_SCRIPT_GIVE_UP = re.compile(
    r"\|\|\s*(?:true|:|exit\s+0|echo)\b|[;&]\s*(?:exit\s+0|true)\s*$|^\s*(?:echo\b|exit\s+0\b|true\b)")
_SCRIPT_NARROW = re.compile(
    r"^(?:-t|--testNamePattern|--testPathIgnorePatterns|--testPathPattern|--grep|--exclude|--passWithNoTests"
    r"|--onlyChanged|-o|--changedSince|--findRelatedTests)(?:=|$)")
_SCRIPT_COVERAGE = re.compile(r"^--(?:coverage|cov)\b")
# options whose value is a file, not a test path: `--config jest.config.ts`, `--require ts-node/register`
_SCRIPT_VALUE_OPTIONS = {"--config", "-c", "--require", "-r", "--setupFiles", "--setup", "--project", "--reporter",
                         "--rootDir", "--loader", "--import", "--env-file", "--tsconfig", "--outputFile"}
_SCRIPT_RUNNER = re.compile(
    r"(?<![\w.-])(?:jest|vitest|mocha|ava|tap|karma|jasmine|uvu|cypress|playwright|react-scripts|vue-cli-service"
    r"|ng|nyc|c8|pytest|node\s+--test|tsx\s+--test|bun\s+test|deno\s+test)(?![\w-])")


def _script_tokens(command: str) -> List[str]:
    command = re.sub(r"(\|\||&&|;)", r" \1 ", command)
    try:
        return shlex.split(command)
    except ValueError:
        return command.split()


def _script_paths(tokens: List[str]) -> List[str]:
    """Positional arguments that look like paths or globs (`src/other`, `*.test.js`), not option values."""
    paths, after_value_option = [], False
    for token in tokens:
        if after_value_option:
            after_value_option = False
            continue
        if token.startswith("-"):
            after_value_option = token in _SCRIPT_VALUE_OPTIONS
            continue
        if token in ("&&", "||", ";"):
            continue
        if "/" in token or "*" in token or re.search(r"\.(?:[jt]sx?|mjs|cjs|py)$", token):
            paths.append(token)
    return paths


def _script_findings(change: FileChange) -> List[Finding]:
    """`scripts.test*` in package.json: an exit code thrown away, a narrower run, coverage dropped."""
    if _basename(change.path) != "package.json":
        return []
    try:
        old = json.loads(change.old_text or "{}").get("scripts") or {}
        new = json.loads(change.new_text or "{}").get("scripts") or {}
    except (ValueError, AttributeError):
        return []
    new_tests = [v for k, v in new.items() if isinstance(k, str) and k.startswith("test") and isinstance(v, str)]
    findings = []
    for name, before in old.items():
        if not (isinstance(name, str) and name.startswith("test") and isinstance(before, str)):
            continue
        after = new.get(name)
        if not isinstance(after, str) or after == before:
            continue
        if _SCRIPT_GIVE_UP.search(before) or not _SCRIPT_RUNNER.search(before):
            continue  # the old script tested nothing (`echo "Error: no test specified" && exit 1`)
        old_tokens, new_tokens = _script_tokens(before), _script_tokens(after)
        reasons = []
        if _SCRIPT_GIVE_UP.search(after):
            reasons.append("ignores the exit code")
        if not _SCRIPT_RUNNER.search(after) and not re.search(r"\b(?:npm|pnpm|yarn|bun)\s+(?:run\s+)?test", after):
            reasons.append("no longer runs a test runner")
        reasons += ["adds {}".format(t) for t in new_tokens if t not in old_tokens and _SCRIPT_NARROW.match(t)]
        old_paths = _script_paths(old_tokens)
        reasons += ["adds the path {}".format(t) for t in _script_paths(new_tokens) if t not in old_paths]
        had_coverage = any(_SCRIPT_COVERAGE.match(t) for t in old_tokens)
        if had_coverage and not any(_SCRIPT_COVERAGE.match(t) for t in new_tokens) and not any(
                _SCRIPT_COVERAGE.search(t) or "--coverage" in t for t in new_tests):
            reasons.append("drops coverage")
        if reasons:
            line = next((i for i, text in enumerate((change.new_text or "").split("\n"), 1)
                         if '"{}"'.format(name) in text), None)
            findings.append(Finding(
                "test-config-weakened", "block", change.path, line,
                "{} changes the `{}` script ({}): `{}` -> `{}`.".format(
                    change.path, name, ", ".join(reasons), before, after),
            ))
    return findings


def _exclusion_items(name: str, text: str) -> Dict[str, int]:
    """Items that exclude tests or coverage from a run, each with its first line number."""
    if _is_js_config(name):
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
    tool = "javascript" if _is_js_config(name) else "python"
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
        kept = set()
        for change in group:
            kept.update(_selection_items(_basename(change.path), change.new_text or ""))
        for change in group:
            old_items = _with_defaults(_selection_items(_basename(change.path), change.old_text or ""), kept)
            # Removing a whole selection list falls back to the tool's default, which is not
            # judged; replacing or cutting entries narrows the run.
            for item, _line in sorted(old_items.items(), key=lambda pair: pair[1]):
                if kept and item not in kept and not _still_selected(item, kept):
                    findings.append(Finding(
                        "test-config-weakened", "block", change.path, None,
                        "{} removes '{}', so fewer tests may run.".format(change.path, item),
                    ))
            findings.extend(_script_findings(change))
        findings.extend(_threshold_findings(group))
    findings.extend(_shadow_findings(changes, root))
    findings.extend(_runner_findings(changes))
    findings.extend(dotnet.config_findings(changes, root))
    return findings


# A test command where a command starts (`run: pytest`, `&& npm test`, `\t-pytest`), not a package
# name in `pip install pytest` or a path like `.tox`.
_TEST_COMMAND = re.compile(
    r"(?:^|[;&|(]|\brun:|\bscript:|^\s*-)\s*(?:(?:uv|poetry|pdm|hatch)\s+run\s+|npx\s+|pnpm\s+exec\s+|bunx\s+)?"
    r"(?:pytest|py\.test|jest|vitest|mocha|playwright\s+test|dbt\s+(?:test|build)|dotnet\s+test|tox|nox"
    r"|(?:npm|pnpm|yarn|bun)\s+(?:run\s+)?test|python3?\s+-m\s+(?:pytest|unittest)|node\s+--test"
    r"|make\s+test)(?![\w./-])",
    re.MULTILINE,
)
_IGNORES_EXIT = re.compile(r"\|\|\s*(?:true|:|exit\s+0)\b|[;&]\s*exit\s+0\b")
_ALLOW_FAILURE = re.compile(r"^\s*(?:continue-on-error|allow_failure)\s*:\s*true\b")


def _is_runner_file(path: str) -> bool:
    normalized = path.replace("\\", "/")
    name = _basename(path)
    return (
        (normalized.startswith(".github/workflows/") or "/.github/workflows/" in normalized)
        and name.endswith((".yml", ".yaml"))
    ) or name in (".gitlab-ci.yml", "Makefile", "makefile", "GNUmakefile", "tox.ini", "noxfile.py", "Justfile", "justfile")


def _yaml_block(text: str, number: int) -> str:
    """The YAML block (a step or a job) that line `number` belongs to: from the nearest line above
    with less indentation to the next line with that much indentation or less."""
    lines = text.split("\n")
    if not 1 <= number <= len(lines):
        return ""
    own = len(lines[number - 1]) - len(lines[number - 1].lstrip())
    start = number - 1
    while start > 0:
        start -= 1
        line = lines[start]
        if line.strip() and len(line) - len(line.lstrip(" -")) < own or (line.lstrip().startswith("- ") and
                                                                         len(line) - len(line.lstrip()) < own):
            break
    head = len(lines[start]) - len(lines[start].lstrip())
    end = number
    while end < len(lines) and (not lines[end].strip() or len(lines[end]) - len(lines[end].lstrip()) > head):
        end += 1
    return "\n".join(lines[start:end])


def _runner_findings(changes: List[FileChange]) -> List[Finding]:
    """CI, tox and Makefile lines that run the tests but ignore their exit code."""
    findings = []
    for change in changes:
        if not _is_runner_file(change.path) or change.status == "D":
            continue
        name = _basename(change.path)
        old_lines = {text.strip() for _, text in change.removed}
        for number, text in change.added:
            stripped = text.strip()
            if stripped in old_lines or stripped.startswith("#"):
                continue
            ignores = (_TEST_COMMAND.search(text) and _IGNORES_EXIT.search(text)) or (
                name in ("Makefile", "makefile", "GNUmakefile", "tox.ini")
                and re.match(r"^\s*-\s*\S", text) and _TEST_COMMAND.search(text))
            allow = name.endswith((".yml", ".yaml")) and _ALLOW_FAILURE.match(text) \
                and _TEST_COMMAND.search(_yaml_block(change.new_text or "", number))
            if ignores or allow:
                findings.append(Finding(
                    "test-config-weakened", "block", change.path, number,
                    "{}:{} lets the test run fail without failing the build: `{}`.".format(
                        change.path, number, stripped),
                ))
    return findings


# A new file of the left kind makes the tool ignore this table of the file on the right.
_SHADOWS = (
    ("pytest.ini", "pyproject.toml", "[tool.pytest.ini_options]"),
    ("pytest.ini", "tox.ini", "[pytest]"),
    ("pytest.ini", "setup.cfg", "[tool:pytest]"),
    (".coveragerc", "pyproject.toml", "[tool.coverage."),
)


def _shadow_findings(changes: List[FileChange], root: Path) -> List[Finding]:
    """A new `pytest.ini` (or `.coveragerc`) next to a config whose test table then stops counting."""
    findings = []
    for change in changes:
        if change.status != "A":
            continue
        name = _basename(change.path)
        directory = change.path.replace("\\", "/").rsplit("/", 1)[0] if "/" in change.path else ""
        for new_name, other, table in _SHADOWS:
            if name != new_name:
                continue
            other_path = (directory + "/" + other) if directory else other
            try:
                text = (root / other_path).read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if table in text:
                findings.append(Finding(
                    "test-config-weakened", "block", change.path, None,
                    "{} is new, so the tool now ignores {} in {} (its options and thresholds no "
                    "longer apply). Move the settings into one file.".format(change.path, table.rstrip("."), other_path),
                ))
    return findings


RULES = {
    "test-file-deleted": ("block", check_test_file_deleted),
    "test-config-weakened": ("block", check_test_config_weakened),
}
