"""Rules for weakened checks inside one line of an existing Python, JS/TS or C# test file.

- `tolerance-loosened` (block): an assertion line that is the same apart from a looser tolerance:
  `approx(x, abs=0.0001)` to `abs=0.05`, `places=6` to `places=1`, `abs(a - b) < 0.0001` to
  `< 0.05`, `toBeCloseTo(x, 4)` to `toBeCloseTo(x, 0)`, or a tolerance keyword of 0.01 or more
  added where there was none.
- `expected-value-changed`: an assertion whose checked side is unchanged while its expected side
  changed: `assert late_fee(45) == Decimal("3.00")` to `== Decimal("6.00")`,
  `expect(fee(45)).toBe(3)` to `.toBe(6)`, `self.assertEqual(f(), 3)` to `(f(), 6)`, or an
  `expected = ...` line with a new value. It blocks when the change touches only test files (the
  test was made to agree with the code); when other code or another line of the same test (its
  input) changed too it warns, because changed behaviour legitimately changes expectations.

A removed and an added line are compared only inside the same test (the same enclosing `def` and
class in Python, the same `it(...)`/`test(...)` title and `describe` blocks in JS/TS, the same method and class in C#; a test moved
into or out of a class still counts as the same). Comments and whitespace do not count.
Assertions spread over several lines and parametrize rows are not read.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from ..model import FileChange, Finding
from ..testfiles import is_test_file, language_of
from . import csharp

_NUM = r"(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?"
_INF = r"(?:math\.inf|float\(\s*['\"]inf(?:inity)?['\"]\s*\)|np\.inf|numpy\.inf|Infinity|Number\.MAX_VALUE|inf)"
_VALUE = r"(?:-?" + _NUM + r"|" + _INF + r")"
_ASSERTY = re.compile(
    r"^\s*assert\b|\bself\.assert\w*\s*\(|(?<![.\w])expect\s*\(|\bassert(?:_\w+|[A-Z]\w*|\.\w+)?\s*\("
    r"|\bt\.(?:is|deepEqual)\s*\(|\b(?:approx|isclose|allclose|assert_close)\s*\("
)
# Tolerance keywords. A bigger value is looser, except for the "digits" kinds.
_KEYWORD = re.compile(
    r"(?P<lead>[(,])\s*(?P<kw>rel_tol|abs_tol|rel|abs|rtol|atol|delta|epsilon|places|decimal)\s*=(?!=)\s*"
    r"(?P<num>" + _VALUE + r")(?![\w.(])"
)
_TOLERANCE_CALLS = {
    "approx", "isclose", "allclose", "assert_close", "assertAlmostEqual", "assertNotAlmostEqual",
    "assert_almost_equal", "assert_array_almost_equal", "assert_allclose", "assert_approx_equal",
}
# `decimal7` is numpy's `assert_almost_equal(decimal=...)` (default 7); `decimal` is
# `assert_array_almost_equal` (default 6). Both are shown as `decimal`.
_DIGITS = {"places", "decimal", "decimal7", "digits", "precision"}
_DIGIT_DEFAULTS = {"places": 7.0, "decimal": 6.0, "decimal7": 7.0, "digits": 2.0}
# An added tolerance keyword (none before) is judged against this: below it, it is most likely a
# tightening (adding `atol=1e-9` to `np.allclose`), at or above it a loosening.
_ADDED_LOOSE = 0.01
_ADDED_LOOSE_DIGITS = 2  # the same for C#'s `precision`, which has no default (none means exact)
_ABS_CALL = re.compile(r"(?:\bmath\.fabs|\bMath\.abs|\bfabs|\babs)\s*\(")
_BOUND_AFTER = re.compile(r"\)?\s*(?:<=?|\.toBeLessThan(?:OrEqual)?\s*\()\s*(" + _VALUE + r")(?![\w.(*/])")
_BOUND_BEFORE = re.compile(r"(?:^\s*assert\s+|[(,]\s*)(" + _VALUE + r")\s*>=?\s*$")
_CLOSE_TO = re.compile(r"\btoBeCloseTo\s*\(")

_PY_DEF = re.compile(r"^(\s*)(?:async\s+)?def\s+(\w+)")
_JS_TEST = re.compile(r"""\b(?:it|test)(?:\.\w+)*\s*\(\s*(['"`])((?:\\.|(?!\1).)*)\1""")
_JS_DESCRIBE = re.compile(r"""\b(?:describe|context|suite)(?:\.\w+)*\s*\(\s*(['"`])((?:\\.|(?!\1).)*)\1""")
_PY_CLASS = re.compile(r"^(\s*)class\s+(\w+)")

_PY_EQUAL_ASSERTS = {
    "assertEqual", "assertEquals", "assertAlmostEqual", "assertIs", "assertDictEqual", "assertListEqual",
    "assertTupleEqual", "assertSetEqual", "assertSequenceEqual", "assertCountEqual", "assertMultiLineEqual",
    "assert_equal", "assert_almost_equal", "assert_array_equal", "assert_allclose",
}
# Calls whose result is a fixed value when their arguments are: `Decimal("3.00")`, `date(2026, 1, 1)`.
_VALUE_CALLS = {
    "Decimal", "Fraction", "date", "datetime", "time", "timedelta", "float", "int", "str", "bytes", "complex",
    "bool", "set", "frozenset", "tuple", "list", "dict", "approx", "UUID", "Path", "PurePosixPath", "Money",
}
_EXPECTED_NAME = re.compile(r"^(?:expected|want|EXPECTED|WANT)(?:_\w+)?$")
_JS_MATCHERS = {"toBe", "toEqual", "toStrictEqual", "toBeCloseTo", "toHaveLength", "toMatchObject",
                "equal", "equals", "eql", "eq", "deep"}
_CHAI_PROPERTY = re.compile(
    r"((?:\s*\.\s*(?:to|be|been|is|that|which|and|has|have|with|at|of|same|but|does|still|also|not|deep))*)"
    r"\s*\.\s*(true|false|null|undefined|NaN|ok|empty|exist)\s*;?\s*"
)
_JS_ASSERT = re.compile(
    r"\b(?:assert\.(?:equal|strictEqual|deepEqual|deepStrictEqual)|t\.(?:is|deepEqual))\s*\("
)
_JS_EXPECTED = re.compile(r"^\s*(?:(?:const|let|var)\s+)?((?:expected|want|EXPECTED)(?:_?\w+)?)\s*=(?!=)\s*(.+?);?\s*$")
_CONFIG_NAMES = re.compile(
    r"(?:^|/)(?:[^/]*\.config\.[^/]+|setup\.py|setup\.cfg|noxfile\.py|tox\.ini|pytest\.ini|pyproject\.toml"
    r"|package\.json|package-lock\.json|yarn\.lock|pnpm-lock\.yaml|uv\.lock|poetry\.lock|\.coveragerc"
    r"|redhanded\.[^/]+|[^/]*\.(?:csproj|props|targets|runsettings|sln|slnx)|[^/]*\.(?:md|txt|rst|adoc)|(?:CHANGELOG|CHANGES|HISTORY|LICEN[CS]E|COPYING|AUTHORS)[^/]*"
    r"|\.gitignore)$|(?:^|/)\.github/"
)
# Line comments per file type. A line that starts with one of these is not code. Unknown types
# have none, so every non-blank line of them counts as code.
_HASH = ("#",)
_C_LIKE = ("//", "/*", "*")
_COMMENTS = {
    **{ext: _HASH for ext in (".py", ".pyi", ".sh", ".bash", ".rb", ".yml", ".yaml", ".toml", ".cfg", ".ini",
                              ".r", ".pl", ".ps1", ".tf")},
    **{ext: _C_LIKE for ext in (".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts", ".c", ".h", ".cc",
                                ".cpp", ".hpp", ".java", ".kt", ".go", ".rs", ".swift", ".cs", ".scala", ".php",
                                ".scss", ".less", ".dart")},
    ".css": ("/*", "*"),
    ".sql": ("--", "{#", "/*", "*"),
    ".lua": ("--",),
    ".hs": ("--",),
    **{ext: ("<!--", "{#") for ext in (".html", ".htm", ".xml", ".vue", ".svelte", ".jinja", ".j2")},
}


# --- shared helpers ----------------------------------------------------------------------------

_SINGLE_QUOTED = re.compile(r"'((?:[^'\\\"]|\\.)*)'")


def _js_norm(text: str) -> str:
    """JS/TS code without whitespace, with 'single' quotes as "double" and no trailing `;`, so a
    Prettier run compares equal."""
    return re.sub(r"\s+", "", _SINGLE_QUOTED.sub(r'"\1"', text)).rstrip(";")

def _code(text: str, language: str) -> str:
    """The line without its trailing comment (`#` in Python, `//` in JS/TS and C#), strings kept."""
    quote = None
    i = 0
    while i < len(text):
        ch = text[i]
        if quote:
            if ch == "\\":
                i += 2
                continue
            if ch == quote:
                quote = None
        elif ch in "\"'`":
            quote = ch
        elif language == "python" and ch == "#":
            return text[:i]
        elif language in ("javascript", "csharp") and text.startswith("//", i):
            return text[:i]
        i += 1
    return text


def _closing(code: str, open_index: int) -> Optional[int]:
    """Index of the bracket matching the one at `open_index`; None if the line ends first."""
    depth = 0
    quote = None
    i = open_index
    while i < len(code):
        ch = code[i]
        if quote:
            if ch == "\\":
                i += 2
                continue
            if ch == quote:
                quote = None
        elif ch in "\"'`":
            quote = ch
        elif ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return None


def _top_level_args(code: str, open_index: int) -> Optional[List[str]]:
    """The comma-separated arguments of the call whose `(` is at `open_index`."""
    close = _closing(code, open_index)
    if close is None:
        return None
    args, depth, start, quote = [], 0, open_index + 1, None
    i = open_index + 1
    while i < close:
        ch = code[i]
        if quote:
            if ch == "\\":
                i += 2
                continue
            if ch == quote:
                quote = None
        elif ch in "\"'`":
            quote = ch
        elif ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        elif ch == "," and depth == 0:
            args.append(code[start:i])
            start = i + 1
        i += 1
    last = code[start:close]
    if last.strip() or args:
        args.append(last)
    return [a.strip() for a in args]


def _value(text: str) -> float:
    return float("inf") if re.fullmatch(_INF, text.lstrip("-")) else float(text)


_SEP = "\x1f"  # joins class or describe names with the test name


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip())


def _enclosing(lines: List[str], number: int, language: str) -> Optional[str]:
    """Full name of the test the line `number` (1-based) of `lines` sits in, with its classes or
    `describe` blocks, joined by `_SEP`; None if no test is found."""
    if not 1 <= number <= len(lines):
        return None
    if language == "python":
        names, own = [], _indent(lines[number - 1])
        for i in range(number - 2, -1, -1):
            match = _PY_DEF.match(lines[i]) or _PY_CLASS.match(lines[i])
            if match and len(match.group(1)) < own and lines[i].strip():
                names.append(match.group(2))
                own = len(match.group(1))
                if own == 0:
                    break
        return _SEP.join(reversed(names)) if names else None
    for i in range(number - 1, -1, -1):
        match = _JS_TEST.search(lines[i])
        if match:
            names, own = [match.group(2)], _indent(lines[i])
            for j in range(i - 1, -1, -1):
                block = _JS_DESCRIBE.search(lines[j])
                if block and _indent(lines[j]) < own:
                    names.append(block.group(2))
                    own = _indent(lines[j])
                if own == 0:
                    break
            return _SEP.join(reversed(names))
    return None


def _same_test(a: Optional[str], b: Optional[str]) -> bool:
    """The same test, also when it was moved into or out of a class or `describe` block. Two
    different classes or blocks are different tests."""
    if a == b:
        return True
    if a is None or b is None:
        return False
    a_parts, b_parts = a.split(_SEP), b.split(_SEP)
    return a_parts[-1] == b_parts[-1] and (len(a_parts) == 1 or len(b_parts) == 1)


class _Line:
    def __init__(self, number: int, text: str, language: str, test: Optional[str]):
        self.number = number
        self.language = language
        self.test = test
        self.code = _code(text, language)
        self.norm = _js_norm(self.code) if language == "javascript" else re.sub(r"\s+", "", self.code)
        self.asserty = (csharp.is_assertion(self.code) if language == "csharp"
                        else _ASSERTY.search(self.code) is not None)
        self.used = False


def _pair_unchanged(removed: List[_Line], added: List[_Line]) -> None:
    """Mark lines that only moved or were re-indented, so they never pair with a changed line."""
    free: Dict[str, List[_Line]] = {}
    for old in reversed(removed):
        free.setdefault(old.norm, []).append(old)
    for new in added:
        olds = free.get(new.norm)
        if olds:
            old = olds.pop()
            old.used = new.used = True


def _lines_of(numbered: List[Tuple[int, str]], text: str, language: str) -> List[_Line]:
    if language == "csharp":
        return [_Line(n, t, language, csharp.test_at(text, n)) for n, t in numbered]
    lines = text.splitlines()
    return [_Line(n, t, language, _enclosing(lines, n, language)) for n, t in numbered]


def _test_changes(changes: List[FileChange], root: Path):
    for change in changes:
        if change.status not in ("M", "R") or not is_test_file(change.path):
            continue
        language = language_of(change.path, root=root)
        if language not in ("python", "javascript", "csharp"):
            continue
        removed = _lines_of(change.removed, change.old_text or "", language)
        added = _lines_of(change.added, change.new_text or "", language)
        if removed and added:
            _pair_unchanged(removed, added)
            yield change, removed, added


# --- tolerance-loosened ------------------------------------------------------------------------

def _tolerances(line: _Line) -> Tuple[Dict[str, float], str]:
    """(kind -> value, the code with the tolerances set aside). Several tolerances of one kind on a
    line are numbered (`abs`, `abs#2`)."""
    code = line.code
    found: Dict[str, float] = {}
    edits: List[Tuple[int, int, str]] = []

    def add(kind: str, value: float) -> None:
        key, n = kind, 1
        while key in found:
            n += 1
            key = "{}#{}".format(kind, n)
        found[key] = value

    if not line.asserty:
        return found, line.norm
    if line.language == "csharp":
        pairs, core = csharp.tolerances(code)
        for kind, value in pairs:
            add(kind, value)
        return found, core
    for match in _KEYWORD.finditer(code):
        call = _call_name(code, match.start())
        if call not in _TOLERANCE_CALLS:
            continue
        kind = match.group("kw")
        if kind == "decimal" and call == "assert_almost_equal":
            kind = "decimal7"
        add(kind, _value(match.group("num")))
        edits.append((match.start(), match.end(), "(" if match.group("lead") == "(" else ""))
    for match in _CLOSE_TO.finditer(code):
        args = _top_level_args(code, match.end() - 1)
        if args is None:
            continue
        if len(args) == 2 and re.fullmatch(_VALUE, args[1]):
            add("digits", _value(args[1]))
            close = _closing(code, match.end() - 1)
            comma = code.rindex(",", match.end(), close)
            edits.append((comma, close, ""))
        elif len(args) == 1:
            add("digits", _DIGIT_DEFAULTS["digits"])
    for match in re.finditer(r"\bassert_almost_equal\s*\(", code):
        args = _top_level_args(code, match.end() - 1)
        if args and "decimal7" not in found and not any(re.match(r"decimal\s*=", a) for a in args):
            add("decimal7", _DIGIT_DEFAULTS["decimal7"])
    for match in _ABS_CALL.finditer(code):
        close = _closing(code, match.end() - 1)
        if close is None:
            continue
        bound = _BOUND_AFTER.match(code, close + 1) or _BOUND_BEFORE.search(code, 0, match.start())
        if bound:
            add("bound", _value(bound.group(1)))
            edits.append((bound.start(1), bound.end(1), "T"))
    core = code
    for start, end, replacement in sorted(edits, reverse=True):
        core = core[:start] + replacement + core[end:]
    return found, re.sub(r"\s+", "", core)


def _call_name(code: str, index: int) -> str:
    """Name of the call whose argument list contains `index` (`approx` for `pytest.approx(x, abs=1)`)."""
    depth = 0
    for i in range(index, -1, -1):
        ch = code[i]
        if ch in ")]}":
            depth += 1
        elif ch in "([{":
            if depth == 0:
                if ch != "(":
                    return ""
                match = re.search(r"(\w+)\s*$", code[:i])
                return match.group(1) if match else ""
            depth -= 1
    return ""


def _kind(key: str) -> str:
    return key.split("#", 1)[0]


def _shown(key: str) -> str:
    kind = _kind(key)
    return "decimal" if kind == "decimal7" else kind


def _loosened(old: Dict[str, float], new: Dict[str, float]) -> bool:
    for key in set(old) | set(new):
        kind = _kind(key)
        if kind in _DIGITS:
            before = old.get(key, _DIGIT_DEFAULTS.get(kind))
            after = new.get(key, _DIGIT_DEFAULTS.get(kind))
            if before is not None and after is not None and after < before:
                return True
            if kind == "precision" and before is None and after is not None and after <= _ADDED_LOOSE_DIGITS:
                return True
        elif key in old and key in new:
            if new[key] > old[key]:
                return True
        elif key in new and new[key] >= _ADDED_LOOSE:
            return True
    return False


def _describe(old: Dict[str, float], new: Dict[str, float]) -> str:
    parts = []
    for key in sorted(set(old) | set(new)):
        before, after = old.get(key), new.get(key)
        if before != after:
            parts.append("{} {} -> {}".format(
                _shown(key), "none" if before is None else "{:g}".format(before),
                "none" if after is None else "{:g}".format(after)))
    return ", ".join(parts)


def _tolerance_pairs(removed: List[_Line], added: List[_Line]):
    """(old, new, old tolerances, new tolerances) for lines of one test that differ only in their
    tolerances. Both lines are marked used. The nearest removed line wins."""
    info = {id(line): _tolerances(line) for line in removed + added if line.asserty}
    by_core: Dict[str, List[_Line]] = {}
    for old in removed:
        if id(old) in info:
            by_core.setdefault(info[id(old)][1], []).append(old)
    for new in added:
        if new.used or not new.asserty:
            continue
        new_tol, new_core = info[id(new)]
        candidates = [
            old for old in by_core.get(new_core, ())
            if not old.used and _same_test(old.test, new.test)
            and info[id(old)][0] != new_tol and (info[id(old)][0] or new_tol)
        ]
        if candidates:
            old = min(candidates, key=lambda o: abs(o.number - new.number))
            old.used = new.used = True
            yield old, new, info[id(old)][0], new_tol


def check_tolerance_loosened(changes: List[FileChange], root: Path) -> List[Finding]:
    findings = []
    for change, removed, added in _test_changes(changes, root):
        for _old, new, old_tol, new_tol in _tolerance_pairs(removed, added):
            if _loosened(old_tol, new_tol):
                findings.append(Finding(
                    "tolerance-loosened", "block", change.path, new.number,
                    "{}:{} loosens a tolerance ({}): the assertion now accepts results it rejected "
                    "before.".format(change.path, new.number, _describe(old_tol, new_tol)),
                ))
    return findings


# --- expected-value-changed --------------------------------------------------------------------

def _is_value(node: ast.AST) -> bool:
    """A literal-like expression: constants, signs, arithmetic, containers and calls of them
    (`Decimal("3.00")`, `date(2026, 1, 1)`)."""
    if isinstance(node, ast.Constant):
        return True
    if isinstance(node, ast.UnaryOp):
        return _is_value(node.operand)
    if isinstance(node, ast.BinOp):
        return _is_value(node.left) and _is_value(node.right)
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        return all(_is_value(e) for e in node.elts)
    if isinstance(node, ast.Dict):
        return all(k is not None and _is_value(k) for k in node.keys) and all(_is_value(v) for v in node.values)
    if isinstance(node, ast.Call):
        name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
        return name in _VALUE_CALLS and bool(node.args or node.keywords) \
            and all(_is_value(a) for a in node.args) \
            and all(_is_value(k.value) for k in node.keywords)
    return False


def _constant(node: ast.AST):
    """The value of pure constant arithmetic (`1 + 0`, `-5`, `2 * 300`); the node's dump otherwise."""
    def pure(n):
        if isinstance(n, ast.Constant):
            return isinstance(n.value, (int, float, complex))
        if isinstance(n, ast.UnaryOp):
            return pure(n.operand)
        if isinstance(n, ast.BinOp):
            return not isinstance(n.op, (ast.Pow, ast.LShift, ast.RShift)) and pure(n.left) and pure(n.right)
        return False
    if pure(node):
        try:
            return ("const", eval(compile(ast.Expression(node), "<value>", "eval"), {"__builtins__": {}}, {}))
        except Exception:
            pass
    return ast.dump(node)


def _unwrapped(node: ast.AST) -> ast.AST:
    """`pytest.approx(x)` / `approx(x)` without the wrapper: wrapping a float in approx keeps its value."""
    if isinstance(node, ast.Call) and len(node.args) == 1 and not node.keywords:
        name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
        if name == "approx":
            return node.args[0]
    return node


def _split_pair(checked: ast.AST, expected: ast.AST) -> Optional[Tuple[str, str, str]]:
    """(checked side, expected side, expected source) if one side is a value; the value side is the
    expected one (the right one if both are)."""
    if _is_value(expected):
        return ast.dump(checked), _constant(_unwrapped(expected)), _unparse(expected)
    if _is_value(checked):
        return ast.dump(expected), _constant(_unwrapped(checked)), _unparse(checked)
    return None


def _unparse(node: ast.AST) -> str:
    try:
        return ast.unparse(node)  # Python 3.9+
    except Exception:  # pragma: no cover - defensive
        return ast.dump(node)


def _py_expectation(code: str) -> Optional[Tuple[str, str, str]]:
    """(key, expected value, shown value) of a one-line Python assertion or `expected = ...`."""
    try:
        tree = ast.parse(code.strip())
    except (SyntaxError, ValueError):
        return None
    if len(tree.body) != 1:
        return None
    stmt = tree.body[0]
    if isinstance(stmt, ast.Assert):
        test = stmt.test
        if isinstance(test, ast.Compare) and len(test.ops) == 1 \
                and isinstance(test.ops[0], (ast.Eq, ast.NotEq, ast.Is, ast.IsNot)):
            pair = _split_pair(test.left, test.comparators[0])
            if pair:
                return ("assert", type(test.ops[0]).__name__, pair[0]).__repr__(), pair[1], pair[2]
        return None
    if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call):
        call = stmt.value
        name = call.func.attr if isinstance(call.func, ast.Attribute) else getattr(call.func, "id", "")
        if name in _PY_EQUAL_ASSERTS and len(call.args) >= 2:
            pair = _split_pair(call.args[0], call.args[1])
            if pair:
                return ("call", name, pair[0]).__repr__(), pair[1], pair[2]
        return None
    if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name) \
            and _EXPECTED_NAME.match(stmt.targets[0].id) and _is_value(stmt.value):
        return ("expected", stmt.targets[0].id).__repr__(), _constant(stmt.value), _unparse(stmt.value)
    return None


def _js_expectation(code: str) -> Optional[Tuple[str, str, str]]:
    """(key, expected value, shown value) of a one-line JS/TS assertion or `const expected = ...`."""
    squash = _js_norm
    match = re.search(r"(?<![.\w])expect\s*\(", code)
    if match:
        close = _closing(code, match.end() - 1)
        if close is None:
            return None
        checked = code[match.end():close]
        prop = _CHAI_PROPERTY.fullmatch(code[close + 1:])
        if prop:  # chai: `expect(x).to.be.true`
            key = ("expect", squash(checked), squash(prop.group(1)), "property").__repr__()
            return key, prop.group(2), prop.group(2)
        chain = re.match(r"((?:\s*\.\s*\w+)*?)\s*\.\s*(\w+)\s*\(", code[close + 1:])
        if not chain or chain.group(2) not in _JS_MATCHERS:
            return None
        open_index = close + 1 + chain.end() - 1
        args = _top_level_args(code, open_index)
        if not args:
            return None
        key = ("expect", squash(checked), squash(chain.group(1)), chain.group(2)).__repr__()
        return key, squash(args[0]), args[0]
    match = _JS_ASSERT.search(code)
    if match:
        args = _top_level_args(code, match.end() - 1)
        if not args or len(args) < 2:
            return None
        name = re.sub(r"\s+", "", code[match.start():match.end() - 1])
        return ("assert", name, squash(args[0])).__repr__(), squash(args[1]), args[1]
    match = _JS_EXPECTED.match(code)
    if match:
        return ("expected", match.group(1)).__repr__(), squash(match.group(2)), match.group(2).strip()
    return None


def _expectation(line: _Line) -> Optional[Tuple[str, str, str]]:
    try:
        if line.language == "csharp":
            return csharp.expectation(line.code)
        return _py_expectation(line.code) if line.language == "python" else _js_expectation(line.code)
    except RecursionError:  # a line nested too deeply for ast: not compared
        return None


def _value_pairs(removed: List[_Line], added: List[_Line]):
    """(old, new, old shown, new shown): the same assertion in the same test with another expected
    value. Both lines are marked used. The nearest removed line wins."""
    old_info = {id(o): _expectation(o) for o in removed if not o.used}
    by_key: Dict[str, List[_Line]] = {}
    for o in removed:
        if old_info.get(id(o)):
            by_key.setdefault(old_info[id(o)][0], []).append(o)
    for new in added:
        if new.used:
            continue
        mine = _expectation(new)
        if mine is None:
            continue
        candidates = [
            o for o in by_key.get(mine[0], ())
            if not o.used and _same_test(o.test, new.test) and old_info[id(o)][1] != mine[1]
        ]
        if candidates:
            old = min(candidates, key=lambda o: abs(o.number - new.number))
            old.used = new.used = True
            yield old, new, old_info[id(old)][2], mine[2]


def _tests_with_input_change(lines: List[_Line]) -> List[Optional[str]]:
    """Tests with a changed line that is not an assertion and not `expected = ...`: their input
    changed (`items = [1, 2]` to `[1, 2, 3]`)."""
    return [
        line.test for line in lines
        if not line.used and line.test is not None and line.code.strip() and not line.asserty
        and not _PY_DEF.match(line.code) and not _JS_TEST.search(line.code)
        and not (line.language == "csharp" and csharp.is_signature(line.code)) and _expectation(line) is None
    ]


def _real_code_change(change: FileChange) -> bool:
    """A change to a non-test file that is not config or docs and has a line that is not blank or a
    comment."""
    if is_test_file(change.path) or _CONFIG_NAMES.search(change.path.replace("\\", "/")):
        return False
    if change.status == "D":
        return True
    suffix = Path(change.path).suffix.lower()
    if suffix in (".py", ".pyi") and change.old_text is not None and change.new_text is not None:
        old, new = _py_code_only(change.old_text), _py_code_only(change.new_text)
        if old is not None and new is not None:
            return old != new
    comments = _COMMENTS.get(suffix, ())
    for _, text in change.added + change.removed:
        stripped = text.strip()
        if stripped and not stripped.startswith(comments):
            return True
    return False


def _py_code_only(text: str) -> Optional[str]:
    """The Python module without comments and docstrings, as an ast dump; None if it does not parse."""
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError):
        return None
    for node in ast.walk(tree):
        body = getattr(node, "body", None)
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and body \
                and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) \
                and isinstance(body[0].value.value, str):
            node.body = body[1:] or [ast.Pass()]
    try:
        return ast.dump(tree)
    except RecursionError:
        return None


def _short(text: str, limit: int = 60) -> str:
    text = text.strip()
    return text if len(text) <= limit else text[:limit - 3] + "..."


def check_expected_value_changed(changes: List[FileChange], root: Path) -> List[Finding]:
    findings = []
    other_code_changed = any(_real_code_change(c) for c in changes)
    for change, removed, added in _test_changes(changes, root):
        input_changed = _tests_with_input_change(removed + added)
        list(_tolerance_pairs(removed, added))  # tolerance changes belong to tolerance-loosened
        for _old, new, before, after in _value_pairs(removed, added):
            if other_code_changed:
                severity, tail = "warn", "Check that the new value is the intended behaviour."
            elif any(_same_test(new.test, t) for t in input_changed):
                severity, tail = "warn", (
                    "The test's input changed on another line too. Check that the new input is not "
                    "chosen to hide a bug.")
            else:
                severity, tail = "block", (
                    "Only test files changed, so the test was changed to agree with the code. If the "
                    "behaviour change is intended (for example, made in an earlier commit), the user "
                    "can allow it.")
            findings.append(Finding(
                "expected-value-changed", severity, change.path, new.number,
                "{}:{} changes the expected value of an existing assertion ({} -> {}). {}".format(
                    change.path, new.number, _short(before), _short(after), tail),
            ))
    return findings


RULES = {
    "tolerance-loosened": ("block", check_tolerance_loosened),
    "expected-value-changed": ("block", check_expected_value_changed),
}
