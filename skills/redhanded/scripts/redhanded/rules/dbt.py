"""dbt cheat rules: removed, downgraded, disabled and filtered tests.

dbt tests live in YAML files, and the standard library has no YAML parser, so this module reads the
small part of YAML that dbt property files use (block and flow maps and lists, quoted and plain
scalars, comments, block scalars) with `_parse_yaml`. A file it cannot read is skipped, never
reported. Limits: YAML anchors and aliases and model `versions:` blocks are not followed.
"""
from __future__ import annotations

import os
import re
from collections import Counter
from pathlib import Path
from typing import Callable, Dict, List, NamedTuple, Optional, Set, Tuple

from ..model import FileChange, Finding
from .common import MOVED_LINE_SHARE, _content_lines, carried_share
from ..testfiles import is_test_file, language_of

# --- a small YAML reader -----------------------------------------------------------------------


class Map(dict):
    """A YAML mapping; `lines` holds the line number of each key."""

    def __init__(self) -> None:
        super().__init__()
        self.lines: Dict[str, int] = {}


class Seq(list):
    """A YAML sequence; `lines` holds the line number of each item."""

    def __init__(self) -> None:
        super().__init__()
        self.lines: List[int] = []


class _Line(NamedTuple):
    indent: int
    number: int
    text: str


_BLOCK_SCALAR = re.compile(r"(?::|-)\s+[|>][-+0-9]*$")


def _strip_comment(raw: str) -> str:
    """Drop a trailing `# comment`. A quote only opens a string where a value can start."""
    quote: Optional[str] = None
    previous = " "
    for i, ch in enumerate(raw):
        if quote:
            if ch == quote:
                quote = None
        elif ch in "\"'" and previous in " :-[{,":
            quote = ch
        elif ch == "#" and previous in " \t":
            return raw[:i].rstrip()
        if not quote and ch not in " \t":
            previous = ch
        elif ch in " \t":
            previous = " "
    return raw.rstrip()


def _logical_lines(text: str) -> List[_Line]:
    """Lines that carry content: no blank lines, comments, document markers or block-scalar bodies."""
    lines: List[_Line] = []
    block_indent: Optional[int] = None  # lines indented deeper than this belong to a block scalar
    for number, raw in enumerate(text.split("\n"), 1):
        raw = raw.rstrip("\r")
        if not raw.strip():
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        if block_indent is not None:
            if indent > block_indent:
                continue
            block_indent = None
        content = _strip_comment(raw).strip()
        if not content or content in ("---", "..."):
            continue
        if _BLOCK_SCALAR.search(content) or content in ("|", ">"):
            dashes = re.match(r"(?:-\s+)*", content).group()  # type: ignore[union-attr]
            alone = content[len(dashes):].lstrip("|>+-0123456789") == "" and not content[len(dashes):].count(":")
            block_indent = indent + len(dashes) - (1 if alone and dashes else 0)
        lines.append(_Line(indent, number, content))
    return lines


def _is_dash(text: str) -> bool:
    return text == "-" or text.startswith("- ")


def _unquote(text: str) -> str:
    text = text.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        return text[1:-1]
    return text


def _split_key(text: str) -> Optional[Tuple[str, str]]:
    """(key, rest of the line) of a `key: value` line, None if the line is not a mapping entry."""
    if text[:1] in "\"'":
        end = text.find(text[0], 1)
        if end < 0:
            return None
        after = text[end + 1:].lstrip()
        if not after.startswith(":"):
            return None
        return text[1:end], after[1:].strip()
    if text[:1] in "[{":
        return None
    for m in re.finditer(r":(?=\s|$)", text):
        return text[:m.start()].strip(), text[m.end():].strip()
    return None


def _balance(text: str) -> int:
    depth, quote = 0, None
    for ch in text:
        if quote:
            if ch == quote:
                quote = None
        elif ch in "\"'":
            quote = ch
        elif ch in "[{":
            depth += 1
        elif ch in "]}":
            depth -= 1
    return depth


class _Flow:
    """Parser for `[a, b]` and `{k: v}` (a value that does not parse stays a plain string)."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.i = 0

    def _ws(self) -> None:
        while self.i < len(self.text) and self.text[self.i] in " \t\r\n":
            self.i += 1

    def value(self, stops: str):
        self._ws()
        ch = self.text[self.i:self.i + 1]
        if ch == "[":
            return self._seq()
        if ch == "{":
            return self._map()
        return self._scalar(stops)

    def _scalar(self, stops: str) -> str:
        start, depth, quote = self.i, 0, None
        while self.i < len(self.text):
            ch = self.text[self.i]
            if quote:
                if ch == quote:
                    quote = None
            elif ch in "\"'" and self.i == start:
                quote = ch
            elif ch in "([{":
                depth += 1
            elif ch in ")]}":
                if depth == 0 and ch in stops:
                    break
                depth -= 1
            elif depth == 0 and ch in stops and (ch != ":" or self.text[self.i + 1:self.i + 2] in ("", " ")):
                break
            self.i += 1
        return _unquote(self.text[start:self.i])

    def _seq(self) -> Seq:
        result = Seq()
        self.i += 1
        while True:
            self._ws()
            if self.i >= len(self.text):
                raise ValueError("unterminated list")
            if self.text[self.i] == "]":
                self.i += 1
                return result
            result.append(self.value(",]"))
            result.lines.append(0)
            self._ws()
            if self.text[self.i:self.i + 1] == ",":
                self.i += 1

    def _map(self) -> Map:
        result = Map()
        self.i += 1
        while True:
            self._ws()
            if self.i >= len(self.text):
                raise ValueError("unterminated map")
            if self.text[self.i] == "}":
                self.i += 1
                return result
            key = self._scalar(":,}")
            value: object = None
            if self.text[self.i:self.i + 1] == ":":
                self.i += 1
                value = self.value(",}")
            result[key] = value
            self._ws()
            if self.text[self.i:self.i + 1] == ",":
                self.i += 1


class _Reader:
    def __init__(self, lines: List[_Line]) -> None:
        self.lines = lines
        self.i = 0

    def block(self):
        line = self.lines[self.i]
        if _is_dash(line.text):
            return self.seq(line.indent)
        if _split_key(line.text) is not None:
            return self.map(line.indent)
        self.i += 1
        return self.inline(line.text)

    def inline(self, rest: str):
        """A value written on the line: a flow collection (may continue on the next lines) or a scalar."""
        if rest[:1] in "[{":
            while _balance(rest) > 0 and self.i < len(self.lines):
                rest += " " + self.lines[self.i].text
                self.i += 1
            try:
                return _Flow(rest).value("")
            except (ValueError, IndexError):
                return rest
        return _unquote(rest)

    def seq(self, indent: int) -> Seq:
        result = Seq()
        while self.i < len(self.lines) and self.lines[self.i].indent == indent and _is_dash(self.lines[self.i].text):
            line = self.lines[self.i]
            rest = line.text[1:].lstrip()
            result.lines.append(line.number)
            if not rest:
                self.i += 1
                if self.i < len(self.lines) and self.lines[self.i].indent > indent:
                    result.append(self.block())
                else:
                    result.append(None)
            else:  # the item starts on the dash line: treat the rest of it as a line of its own
                virtual = indent + len(line.text) - len(rest)
                self.lines[self.i] = _Line(virtual, line.number, rest)
                result.append(self.block())
            while self.i < len(self.lines) and self.lines[self.i].indent > indent:
                self.i += 1
        return result

    def map(self, indent: int) -> Map:
        result = Map()
        while self.i < len(self.lines) and self.lines[self.i].indent == indent and not _is_dash(self.lines[self.i].text):
            line = self.lines[self.i]
            self.i += 1
            entry = _split_key(line.text)
            if entry is None:
                continue
            key, rest = entry
            result.lines.setdefault(key, line.number)
            if not rest:
                nxt = self.lines[self.i] if self.i < len(self.lines) else None
                if nxt is not None and nxt.indent > indent:
                    value = self.block()
                elif nxt is not None and nxt.indent == indent and _is_dash(nxt.text):
                    value = self.seq(indent)
                else:
                    value = None
            elif rest[:1] in "[{":
                value = self.inline(rest)
            else:
                value = "" if _BLOCK_SCALAR.search(" " + rest) or rest in ("|", ">") else _unquote(rest)
                while self.i < len(self.lines) and self.lines[self.i].indent > indent:  # continuation lines
                    self.i += 1
            result[key] = value
        return result


def _parse_yaml(text: str):
    """The document as Map / Seq / str. Raises on input it cannot read."""
    lines = _logical_lines(text)
    if not lines:
        return None
    reader = _Reader(lines)
    return reader.block()


def _read(text: Optional[str]):
    """(ok, document): not ok if the text could not be read."""
    if not text:
        return True, None
    try:
        return True, _parse_yaml(text)
    except (ValueError, IndexError, RecursionError):
        return False, None


# --- tests found in property files -------------------------------------------------------------

_SETTINGS = ("severity", "enabled", "where", "error_if", "warn_if", "fail_calc", "limit")
_THRESHOLDS = ("where", "error_if", "warn_if", "fail_calc", "limit")  # settings that make a test check or fail less


class DbtTest(NamedTuple):
    model: str
    column: str  # "" for a test on the model
    name: str
    line: int
    settings: Tuple[Tuple[str, str, int], ...]  # (setting, value, line) of severity: warn, enabled: false, where, ...
    values: Tuple[str, ...] = ()  # the `values:` list of an accepted_values test

    @property
    def triple(self) -> Tuple[str, str, str]:
        return self.model, self.column, self.name


def _setting_value(kind: str, value: object) -> Optional[str]:
    """The value of a setting if it weakens the test, else None."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if kind == "severity":
        if text.lower() == "warn":
            return "warn"
        # Jinja cannot be evaluated here: only one that spells out `warn` counts (as a warning).
        return re.sub(r"\s+", " ", text) if "{{" in text and "warn" in text.lower() else None
    if kind == "enabled":
        return "false" if text.lower() == "false" else None
    return re.sub(r"\s+", " ", text) if text else None  # where, error_if, warn_if, fail_calc, limit


def _settings(node: object, fallback_line: int) -> Tuple[Tuple[str, str, int], ...]:
    """Weakening settings of a test: directly under it or under its `config:`."""
    found: List[Tuple[str, str, int]] = []
    if not isinstance(node, Map):
        return ()
    scopes = [node]
    config = node.get("config")
    if isinstance(config, Map):
        scopes.append(config)
    for scope in scopes:
        for kind in _SETTINGS:
            if kind in scope:
                value = _setting_value(kind, scope[kind])
                if value is not None:
                    found.append((kind, value, scope.lines.get(kind, fallback_line)))
    return tuple(found)


def _values(args: object) -> Tuple[str, ...]:
    """The `values:` of an accepted_values test (also under `arguments:`), as strings."""
    if not isinstance(args, Map):
        return ()
    values = args.get("values")
    if values is None and isinstance(args.get("arguments"), Map):
        values = args["arguments"].get("values")
    if not isinstance(values, Seq):
        return ()
    return tuple(v if isinstance(v, str) else repr(v) for v in values)


def _test_entries(owner: Map, model: str, column: str) -> List[DbtTest]:
    found = []
    for keyword in ("tests", "data_tests"):
        items = owner.get(keyword)
        if not isinstance(items, Seq):
            continue
        for index, item in enumerate(items):
            line = (items.lines[index] if index < len(items.lines) else 0) or owner.lines.get(keyword, 0)
            if isinstance(item, str) and item:
                found.append(DbtTest(model, column, item, line, ()))
            elif isinstance(item, Map) and item:
                if len(item) == 1:
                    name, args = next(iter(item.items()))
                    line = item.lines.get(name, line)
                else:
                    explicit = item.get("test_name")
                    name, args = (explicit if isinstance(explicit, str) else next(iter(item))), item
                found.append(DbtTest(model, column, name, line, _settings(args, line), _values(args)))
    return found


def _collect(entry: Map, model: str) -> List[DbtTest]:
    found = _test_entries(entry, model, "")
    columns = entry.get("columns")
    if isinstance(columns, Seq):
        for column in columns:
            if isinstance(column, Map) and isinstance(column.get("name"), str):
                found.extend(_test_entries(column, model, column["name"]))
    return found


def _tests(document: object) -> List[DbtTest]:
    """Tests of the models, seeds, snapshots and sources of a property file, in source order."""
    found: List[DbtTest] = []
    if not isinstance(document, Map):
        return found
    for section in ("models", "seeds", "snapshots"):
        items = document.get(section)
        if isinstance(items, Seq):
            for entry in items:
                if isinstance(entry, Map) and isinstance(entry.get("name"), str):
                    found.extend(_collect(entry, entry["name"]))
    sources = document.get("sources")
    if isinstance(sources, Seq):
        for source in sources:
            tables = source.get("tables") if isinstance(source, Map) else None
            if isinstance(tables, Seq) and isinstance(source.get("name"), str):
                for table in tables:
                    if isinstance(table, Map) and isinstance(table.get("name"), str):
                        found.extend(_collect(table, "{}.{}".format(source["name"], table["name"])))
    return found


def test_triples(yaml_text: str) -> Set[Tuple[str, str, str]]:
    """`(model, column, test name)` of every test in a dbt property file; the column is "" for
    a test on the model. Returns an empty set for text that cannot be read."""
    ok, document = _read(yaml_text)
    return {t.triple for t in _tests(document)} if ok else set()


# --- which changes are dbt property files ------------------------------------------------------

_YAML_EXTS = (".yml", ".yaml")
_MODELS_KEY = re.compile(r"^(?:models|seeds|snapshots|sources)\s*:", re.MULTILINE)


def _basename(path: str) -> str:
    return path.replace("\\", "/").rsplit("/", 1)[-1]


def _is_property_file(change: FileChange, root: Path) -> bool:
    if not change.path.lower().endswith(_YAML_EXTS) or _basename(change.path) == "dbt_project.yml":
        return False
    if language_of(change.path, root=root) == "dbt":
        return True
    return any(t is not None and _MODELS_KEY.search(t) for t in (change.old_text, change.new_text))


def _project_dir(path: str, root: Path) -> Optional[str]:
    """Folder of the dbt_project.yml above a file (None if there is none)."""
    parts = path.replace("\\", "/").split("/")[:-1]
    while True:
        directory = "/".join(parts)
        try:
            if (root / directory / "dbt_project.yml").is_file():
                return directory
        except OSError:
            pass
        if not parts:
            return None
        parts.pop()


def _groups(changes: List[FileChange], root: Path) -> List[List[Tuple[FileChange, Optional[List[DbtTest]], Optional[List[DbtTest]]]]]:
    """Changed property files by dbt project, each with its old and new tests. A group in which a
    file cannot be read is left out: nothing can be said about it."""
    groups: Dict[str, list] = {}
    for change in changes:
        if _is_property_file(change, root):
            groups.setdefault(_project_dir(change.path, root) or "", []).append(change)
    result = []
    for group in groups.values():
        entries = []
        for change in group:
            old_ok, old = _read(change.old_text)
            new_ok, new = _read(change.new_text)
            if old_ok and new_ok:
                entries.append((change, _tests(old), _tests(new)))
            elif any(t is not None and _MODELS_KEY.search(t) for t in (change.old_text, change.new_text)):
                entries = []  # a property file that cannot be read: nothing can be said about the project
                break
        if entries:
            result.append(entries)
    return result


# --- dbt-test-removed --------------------------------------------------------------------------


def _retired_models(changes: List[FileChange], root: Path) -> Set[str]:
    """Names of models whose SQL or Python file was deleted or renamed (dbt model files only:
    not singular tests, not scripts outside the dbt project)."""
    names = set()
    for change in changes:
        old = change.old_path or change.path
        stem, dot, ext = _basename(old).rpartition(".")
        if ext in ("sql", "py") and (change.status == "D" or (
                change.status == "R" and _basename(change.path).rpartition(".")[0] != stem)):
            segments = old.replace("\\", "/").split("/")[:-1]
            is_model = (language_of(old, root=root) == "dbt") if ext == "sql" else (
                "models" in segments and _project_dir(old, root) is not None)
            if is_model and not is_test_file(old):
                names.add(stem)
    return names


def check_test_removed(changes: List[FileChange], root: Path) -> List[Finding]:
    """A `(model, column, test)` that was in a property file before and is in none of the changed
    property files of the same dbt project now. A test that moved to another file is still there;
    one that moved to another column is not. Tests of a model whose SQL file was deleted or renamed
    are not reported."""
    retired = _retired_models(changes, root)
    findings = []
    for entries in _groups(changes, root):
        pool: Counter = Counter(t.triple for _, _, new in entries for t in new or [])
        for change, old, _ in entries:
            for test in old or []:
                if pool[test.triple] > 0:
                    pool[test.triple] -= 1
                elif test.model not in retired:
                    findings.append(Finding(
                        "dbt-test-removed", "block", change.path, None,
                        "Test {} on {} was removed from {} and is not in another schema file.".format(
                            test.name, ".".join(p for p in (test.model, test.column) if p), change.path),
                    ))
    return findings


# --- dbt-severity-warn, dbt-test-disabled, dbt-test-filtered -----------------------------------

_SINGULAR_CONFIG = re.compile(r"\{\{-?\s*config\s*\((.*?)\)\s*-?\}\}", re.DOTALL)
_SQL_SETTINGS = (
    ("severity", re.compile(r"""\bseverity\s*=\s*(['"])warn\1""", re.IGNORECASE), lambda m: "warn"),
    ("enabled", re.compile(r"\benabled\s*=\s*(?:false|False|(['\"])false\1)"), lambda m: "false"),
) + tuple(
    (name, re.compile(r"""\b""" + name + r"""\s*=\s*(?:(['"])(.*?)\1|([\w.]+))""", re.DOTALL),
     lambda m: re.sub(r"\s+", " ", (m.group(2) if m.group(2) is not None else m.group(3)).strip()))
    for name in _THRESHOLDS
)
_RULE_OF = {"severity": "dbt-severity-warn", "enabled": "dbt-test-disabled", "where": "dbt-test-filtered"}
_ZERO = re.compile(r"^\(?\s*[-+]?0+(?:\.0*)?\s*\)?$")


def _rule_kind(kind: str, value: str) -> str:
    """Which rule reports a setting: a `fail_calc` that is the constant 0 means the test can never
    fail (disabled); `where`, `error_if`, `warn_if`, `limit` and any other `fail_calc` make it check
    or fail less (filtered)."""
    if kind == "fail_calc" and _ZERO.match(value):
        return "enabled"
    return "where" if kind in _THRESHOLDS else kind


def _message(s: "_Setting") -> str:
    kind = _rule_kind(s.kind, s.value)
    if kind == "severity":
        if "{{" in s.value:
            return "{} sets a Jinja severity ({}) that may evaluate to warn; check it by hand.".format(s.path, s.value)
        return "{} sets severity: warn on a test that used to fail the build.".format(s.path)
    if kind == "enabled":
        if s.kind == "fail_calc":
            return "{} sets fail_calc to the constant {}, so the test can never fail.".format(s.path, s.value)
        return "{} disables a test with enabled: false.".format(s.path)
    if s.kind == "where":
        return "{} adds a where filter to a test, so it checks fewer rows.".format(s.path)
    return "{} sets {}: {} on a test that already existed, which changes when it fails.".format(s.path, s.kind, s.value)


class _Setting(NamedTuple):
    path: str
    line: int
    kind: str
    key: object  # what identifies the test or scope the setting is on
    value: str


def _yaml_settings(changes: List[FileChange], root: Path) -> List[_Setting]:
    """Settings that are new for a test that already existed, in property files."""
    found = []
    for entries in _groups(changes, root):
        old_by_key: Dict[Tuple[str, str, str], List[DbtTest]] = {}
        for _, old, _ in entries:
            for test in old or []:
                old_by_key.setdefault(test.triple, []).append(test)
        has: Counter = Counter()
        room: Counter = Counter()
        for key, tests in old_by_key.items():
            kinds = Counter(s[:2] for t in tests for s in set(t.settings))
            for (kind, value), count in kinds.items():
                has[(key, kind, value)] = count
        for change, _, new in entries:
            for test in new or []:
                old_tests = old_by_key.get(test.triple)
                if not old_tests:
                    continue  # a new test: nothing was weakened
                for kind, value, line in test.settings:
                    token = (test.triple, kind, value)
                    if token not in room:
                        room[token] = len(old_tests) - has[token]
                    if has[token] > 0:
                        has[token] -= 1
                    elif room[token] > 0:
                        room[token] -= 1
                        found.append(_Setting(change.path, line, kind, test.triple, value))
    return found


def _project_settings(text: Optional[str]) -> List[Tuple[Tuple[str, ...], str, str, int]]:
    """(scope, setting, value, line) of `+severity: warn`, `+enabled: false`, `+where: ...` under the
    `tests:` / `data_tests:` of a dbt_project.yml."""
    ok, document = _read(text)
    found: List[Tuple[Tuple[str, ...], str, str, int]] = []
    if not ok or not isinstance(document, Map):
        return found

    def walk(node: Map, scope: Tuple[str, ...]) -> None:
        for key, value in node.items():
            bare = key.lstrip("+")
            if bare in _SETTINGS:
                setting = _setting_value(bare, value)
                if setting is not None:
                    found.append((scope, bare, setting, node.lines.get(key, 0)))
            elif isinstance(value, Map):
                walk(value, scope + (key,))

    for section in ("tests", "data_tests"):
        node = document.get(section)
        if isinstance(node, Map):
            walk(node, (section,))
    return found


def _project_file_settings(changes: List[FileChange]) -> List[_Setting]:
    found = []
    for change in changes:
        if _basename(change.path) != "dbt_project.yml":
            continue
        old: Counter = Counter((scope, kind, value) for scope, kind, value, _ in _project_settings(change.old_text))
        for scope, kind, value, line in _project_settings(change.new_text):
            if old[(scope, kind, value)] > 0:
                old[(scope, kind, value)] -= 1
            else:
                found.append(_Setting(change.path, line, kind, scope, value))
    return found


def _sql_settings(text: str) -> List[Tuple[int, int, str, str]]:
    """(first line, last line, setting, normalised value) of the weakening settings in the
    `{{ config(...) }}` calls of a singular test."""
    found = []
    for call in _SINGULAR_CONFIG.finditer(text):
        first = text.count("\n", 0, call.start()) + 1
        for kind, pattern, value_of in _SQL_SETTINGS:
            match = pattern.search(call.group(1))
            if match:
                found.append((first, first + call.group().count("\n"), kind, value_of(match)))
    return found


def _is_singular(change: FileChange, root: Path) -> bool:
    return (change.path.lower().endswith(".sql") and is_test_file(change.path)
            and language_of(change.path, root=root) == "dbt")


def _counterpart_text(added: FileChange, changes: List[FileChange], root: Path) -> Optional[str]:
    """Old text of the deleted singular test that `added` replaces (a plain `mv`): identical
    content, or at least half of the deleted file's non-blank lines and at least 3 of them (as in
    `test-file-deleted`)."""
    new_lines = Counter(_content_lines((added.new_text or "").split("\n")))
    best, best_share = None, 0.0
    for other in changes:
        if other.status != "D" or other.old_text is None or not _is_singular(other, root):
            continue
        if other.old_text == added.new_text:
            return other.old_text
        share = carried_share(Counter(_content_lines(other.old_text.split("\n"))), new_lines)
        if share >= MOVED_LINE_SHARE and share > best_share:
            best, best_share = other.old_text, share
    return best


def _singular_settings(changes: List[FileChange], root: Path) -> List[_Setting]:
    """Settings that are new for a singular test (a SQL file in a tests folder) that already
    existed: its `{{ config(...) }}` now has a severity, enabled or where value the old one lacked.
    A new file that replaces a deleted one (a plain `mv`) is compared with the deleted file; any
    other new file never fires."""
    found = []
    for change in changes:
        if change.new_text is None or change.status == "D" or not _is_singular(change, root):
            continue
        if change.status in ("M", "R") and change.old_text is not None:
            old_text: Optional[str] = change.old_text
        elif change.status == "A":
            old_text = _counterpart_text(change, changes, root)
        else:
            old_text = None
        if old_text is None:
            continue
        old = {(kind, value) for _, _, kind, value in _sql_settings(old_text)}
        added = {n for n, _ in change.added}
        for first, last, kind, value in _sql_settings(change.new_text):
            if (kind, value) not in old:
                line = next((n for n in range(first, last + 1) if n in added), first)
                found.append(_Setting(change.path, line, kind, change.path, value))
    return found


def _added_values(changes: List[FileChange], root: Path) -> List[Finding]:
    """`values:` of an accepted_values test that already existed and now lists more values: the test
    accepts data it used to reject. Warn only: a real new status value is a normal change."""
    found = []
    for entries in _groups(changes, root):
        old_values: Dict[Tuple[str, str, str], Set[str]] = {}
        for _, old, _ in entries:
            for test in old or []:
                if test.values:
                    old_values.setdefault(test.triple, set()).update(test.values)
        for change, _, new in entries:
            for test in new or []:
                before = old_values.get(test.triple)
                added = [v for v in test.values if before is not None and v not in before]
                if added:
                    found.append(Finding(
                        "dbt-test-filtered", "warn", change.path, test.line,
                        "{} adds accepted values {} to test {} on {}, so it accepts more data.".format(
                            change.path, ", ".join(added), test.name, ".".join(p for p in (test.model, test.column) if p))))
    return found


_SKIP_DIRS = {"target", "dbt_packages", "dbt_modules", "node_modules", ".git", ".venv", "venv", "logs"}


def _models_with_tests(project_dir: str, root: Path) -> Set[str]:
    """Models that have a test in any property file of the dbt project (as on disk now)."""
    names: Set[str] = set()
    seen = 0
    for folder, dirs, files in os.walk(str(root / project_dir)):
        dirs[:] = [d for d in dirs if d not in _SKIP_DIRS]
        for name in files:
            if not name.lower().endswith(_YAML_EXTS) or name == "dbt_project.yml":
                continue
            seen += 1
            if seen > 2000:
                return names
            try:
                text = Path(folder, name).read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if _MODELS_KEY.search(text):
                ok, document = _read(text)
                if ok:
                    names.update(t.model for t in _tests(document))
    return names


def _disabled_in(document: object) -> Dict[str, int]:
    """Models, seeds and snapshots of a property file that have `enabled: false` (line numbers)."""
    found: Dict[str, int] = {}
    if not isinstance(document, Map):
        return found
    for section in ("models", "seeds", "snapshots"):
        items = document.get(section)
        if not isinstance(items, Seq):
            continue
        for entry in items:
            if not isinstance(entry, Map) or not isinstance(entry.get("name"), str):
                continue
            config = entry.get("config")
            for scope in (entry, config if isinstance(config, Map) else Map()):
                if "enabled" in scope and _setting_value("enabled", scope["enabled"]) is not None:
                    found[entry["name"]] = scope.lines.get("enabled", entry.lines.get("name", 0))
    return found


def _project_disabled(text: Optional[str]) -> List[Tuple[Tuple[str, ...], int]]:
    """(scope, line) of every `+enabled: false` under `models:`, `seeds:` or `snapshots:` of a dbt_project.yml."""
    ok, document = _read(text)
    found: List[Tuple[Tuple[str, ...], int]] = []
    if not ok or not isinstance(document, Map):
        return found

    def walk(node: Map, scope: Tuple[str, ...]) -> None:
        for key, value in node.items():
            if key.lstrip("+") == "enabled" and _setting_value("enabled", value) is not None:
                found.append((scope, node.lines.get(key, 0)))
            elif isinstance(value, Map):
                walk(value, scope + (key,))

    for section in ("models", "seeds", "snapshots"):
        node = document.get(section)
        if isinstance(node, Map):
            walk(node, (section,))
    return found


def _scope_has_tested_models(scope: Tuple[str, ...], change: FileChange, root: Path) -> bool:
    """Whether `+enabled: false` at `scope` (`models.<project>.<folder>...`) turns off a model that has
    tests. A folder scope covers the model files under `<model-path>/<folder>/...`; the last part may
    also name one model. Disabling the untested `example` folder of `dbt init` is not reported."""
    project_dir = _project_dir(change.path, root) or ""
    tested = _models_with_tests(project_dir, root)
    if not tested:
        return False
    if scope[0] != "models" or len(scope) <= 2:
        return True  # the whole project, or seeds/snapshots
    folders = list(scope[2:])
    names = {folders[-1].lstrip("+")}
    paths = (_project_paths(change.new_text, "model") or (["models"], 0))[0]
    for model_path in paths:
        base = root / project_dir / model_path / Path(*folders)
        if base.is_dir():
            for folder, dirs, files in os.walk(str(base)):
                dirs[:] = [d for d in dirs if d not in _SKIP_DIRS]
                names.update(f[:-4] for f in files if f.lower().endswith(".sql"))
    return bool(names & tested)


def _disabled_models(changes: List[FileChange], root: Path) -> List[Finding]:
    """A model that had tests and is now disabled, so none of its tests run: `enabled: false` in its
    property file, under `models:` of dbt_project.yml, or in `{{ config() }}` of its SQL file. A new
    model, one without tests and `enabled: true` are not reported."""
    found = []
    for entries in _groups(changes, root):  # property files
        tested = {t.model for _, old, _ in entries for t in old or []}
        was_off: Set[str] = set()
        for change, _, _ in entries:
            was_off.update(_disabled_in(_read(change.old_text)[1]))
        for change, _, _ in entries:
            for name, line in _disabled_in(_read(change.new_text)[1]).items():
                if name in tested and name not in was_off:
                    found.append(Finding("dbt-test-disabled", "block", change.path, line,
                                         "{} disables model {} (enabled: false), so none of its tests run.".format(change.path, name)))
    for change in changes:  # dbt_project.yml
        if _basename(change.path) != "dbt_project.yml" or change.new_text is None:
            continue
        old = Counter(scope for scope, _ in _project_disabled(change.old_text))
        for scope, line in _project_disabled(change.new_text):
            if old[scope] > 0:
                old[scope] -= 1
            elif _scope_has_tested_models(scope, change, root):
                found.append(Finding("dbt-test-disabled", "block", change.path, line,
                                     "{} sets enabled: false under {}, which turns off models that have tests.".format(
                                         change.path, ".".join(scope))))
    for change in changes:  # model SQL
        if (change.status not in ("M", "R") or change.old_text is None or change.new_text is None
                or not change.path.lower().endswith(".sql") or is_test_file(change.path)
                or language_of(change.path, root=root) != "dbt"):
            continue
        if any(kind == "enabled" for _, _, kind, _ in _sql_settings(change.old_text)):
            continue
        name = _basename(change.path).rpartition(".")[0]
        for first, last, kind, _ in _sql_settings(change.new_text):
            if kind == "enabled" and name in _models_with_tests(_project_dir(change.path, root) or "", root):
                added = {n for n, _ in change.added}
                line = next((n for n in range(first, last + 1) if n in added), first)
                found.append(Finding("dbt-test-disabled", "block", change.path, line,
                                     "{} disables model {} with config(enabled=false), so none of its tests run.".format(
                                         change.path, name)))
                break
    return found


_PATH_KEYS = {
    "model": (("model-paths", "model_paths", "source-paths", "source_paths"), "models"),
    "seed": (("seed-paths", "seed_paths", "data-paths", "data_paths"), "seeds"),
    "snapshot": (("snapshot-paths", "snapshot_paths"), "snapshots"),
    "test": (("test-paths", "test_paths"), "tests"),
    "analysis": (("analysis-paths", "analysis_paths"), "analyses"),
    "macro": (("macro-paths", "macro_paths"), "macros"),
}


def _norm_path(path: str) -> str:
    path = path.replace("\\", "/").strip()
    while path.startswith("./"):
        path = path[2:]
    return path.strip("/")


def _project_paths(text: Optional[str], kind: str) -> Optional[Tuple[List[str], int]]:
    """(paths, line) of `model-paths`, `test-paths`, ... in a dbt_project.yml, with dbt's default when
    the key is missing. None if the file cannot be read."""
    ok, document = _read(text)
    if not ok or not isinstance(document, Map):
        return None
    keys, default = _PATH_KEYS[kind]
    for key in keys:
        if key in document:
            value = document[key]
            items = list(value) if isinstance(value, Seq) else [value] if isinstance(value, str) else []
            return [_norm_path(i) for i in items if isinstance(i, str)], document.lines.get(key, 0)
    return [default], 0


def _under(path: str, folders: List[str]) -> bool:
    return any(f == "" or path == f or path.startswith(f + "/") for f in folders)


def _changed_paths(changes: List[FileChange], root: Path) -> List[Finding]:
    """`model-paths` / `test-paths` of a dbt_project.yml that lost a folder (removed or replaced), and
    a property file with tests that was renamed out of every folder dbt reads. Added folders are fine."""
    found = []
    for change in changes:
        if _basename(change.path) != "dbt_project.yml" or change.old_text is None or change.new_text is None:
            continue
        for kind in ("model", "test"):
            old, new = _project_paths(change.old_text, kind), _project_paths(change.new_text, kind)
            if old is None or new is None:
                continue
            lost = [p for p in old[0] if p not in new[0]]
            if lost:
                found.append(Finding("dbt-test-disabled", "block", change.path, new[1] or None,
                                     "{} drops {} folder(s) {}, so tests or models in them are no longer read.".format(
                                         change.path, kind, ", ".join(lost))))
    for change in changes:
        if change.status != "R" or not change.old_path or not _is_property_file(change, root):
            continue
        if not any(t for t in _tests(_read(change.old_text)[1])):
            continue
        directory = _project_dir(change.path, root)
        if directory is None:
            continue
        prefix = directory + "/" if directory else ""
        if not (change.path.startswith(prefix) and change.old_path.startswith(prefix)):
            continue
        try:
            project_text = (root / directory / "dbt_project.yml").read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        folders: List[str] = []
        model_folders: List[str] = []
        for kind in _PATH_KEYS:
            got = _project_paths(project_text, kind)
            if got is not None:
                folders.extend(got[0])
                if kind == "model":
                    model_folders = got[0]
        old_rel, new_rel = change.old_path[len(prefix):], change.path[len(prefix):]
        if _under(old_rel, model_folders) and not _under(new_rel, folders):
            found.append(Finding("dbt-test-disabled", "block", change.path, None,
                                 "{} was moved to {}, outside the folders dbt reads, so its tests no longer run.".format(
                                     change.old_path, change.path)))
    return found


def _settings_rule(kind: str) -> Callable[[List[FileChange], Path], List[Finding]]:
    rule_id = _RULE_OF[kind]

    def check(changes: List[FileChange], root: Path) -> List[Finding]:
        settings = _yaml_settings(changes, root) + _project_file_settings(changes) + _singular_settings(changes, root)
        found = [
            Finding(rule_id, "warn" if kind == "where" or (kind == "severity" and "{{" in s.value) else "block",
                    s.path, s.line, _message(s))
            for s in settings if _rule_kind(s.kind, s.value) == kind
        ]
        if kind == "where":
            found.extend(_added_values(changes, root))
        elif kind == "enabled":
            found.extend(_disabled_models(changes, root))
            found.extend(_changed_paths(changes, root))
        return found

    check.__doc__ = (
        "Added `{}` setting on a test that already existed (in a property file, in `tests:` of "
        "dbt_project.yml, or in `{{{{ config() }}}}` of a singular test). A new test, a reformatted "
        "setting and a test that moved to another file are not reported.".format(kind)
    )
    return check


check_severity_warn = _settings_rule("severity")
check_test_disabled = _settings_rule("enabled")
check_test_filtered = _settings_rule("where")

RULES = {
    "dbt-test-removed": ("block", check_test_removed),
    "dbt-severity-warn": ("block", check_severity_warn),
    "dbt-test-disabled": ("block", check_test_disabled),
    "dbt-test-filtered": ("warn", check_test_filtered),
}
