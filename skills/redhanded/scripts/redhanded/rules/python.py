"""Python cheat rules: deleted, skipped and hollowed-out tests, swallowed errors, hard-coded returns.

Rules read the new text of Python files with `ast`. A file that does not parse (for example syntax
newer than the Python running redhanded) falls back to line patterns, so it is still checked.
"""
from __future__ import annotations

import ast
import os
import re
import tokenize
import warnings
from collections import Counter
from io import StringIO
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Set, Tuple

from ..git import MAX_FILE_BYTES
from ..model import FileChange, Finding
from ..testfiles import is_test_file, language_of

SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__"}

_FUNC = (ast.FunctionDef, ast.AsyncFunctionDef)


# --- helpers -----------------------------------------------------------------------------------


def _parse(text: Optional[str]) -> Optional[ast.AST]:
    if text is None:
        return None
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            return ast.parse(text)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return None


def _dotted(node: ast.AST) -> Optional[str]:
    """`a.b.c` for a chain of names and attributes, else None."""
    parts: List[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return ".".join(reversed(parts))
    return None


def _is_python(change: FileChange, root: Path) -> bool:
    return (
        change.status != "D"
        and change.new_text is not None
        and language_of(change.path, root=root) == "python"
    )


def _python_changes(changes: List[FileChange], root: Path) -> List[FileChange]:
    return [c for c in changes if _is_python(c, root)]


def _python_test_changes(changes: List[FileChange], root: Path) -> List[FileChange]:
    return [c for c in _python_changes(changes, root) if is_test_file(c.path)]


def _added_lines(change: FileChange) -> Set[int]:
    return {number for number, _ in change.added}


def _unchanged_test_files(root: Path, changes: List[FileChange]) -> Iterator[Tuple[str, str]]:
    """(relative path, text) of every Python test file on disk that is not in the change set."""
    changed = {c.path for c in changes}
    for directory, dirs, files in os.walk(str(root)):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for name in files:
            if not name.endswith(".py"):
                continue
            full = os.path.join(directory, name)
            rel = os.path.relpath(full, str(root)).replace(os.sep, "/")
            if rel in changed or not is_test_file(rel):
                continue
            try:
                if os.path.getsize(full) > MAX_FILE_BYTES:
                    continue
                with open(full, encoding="utf-8", errors="replace") as handle:
                    yield rel, handle.read()
            except OSError:
                continue


def _defs(tree: ast.AST) -> Dict[str, ast.AST]:
    """Functions at module level or in classes (not nested in other functions), by name."""
    found: Dict[str, ast.AST] = {}

    def visit(body) -> None:
        for node in body:
            if isinstance(node, _FUNC):
                found[node.name] = node
            elif isinstance(node, ast.ClassDef):
                visit(node.body)

    visit(getattr(tree, "body", []))
    return found


_DEF_NAME = re.compile(r"^[ \t]*(?:async[ \t]+)?def[ \t]+(\w+)", re.MULTILINE)


def _def_names(text: str, tree: Optional[ast.AST]) -> Set[str]:
    return set(_defs(tree)) if tree is not None else set(_DEF_NAME.findall(text))


# --- py-test-deleted ---------------------------------------------------------------------------


def _is_test_class(node: ast.ClassDef) -> bool:
    if node.name.startswith("Test"):
        return True
    return any((_dotted(base) or "").endswith("TestCase") for base in node.bases)


def _test_functions(tree: ast.AST) -> Dict[str, ast.AST]:
    """`test*` functions at module level and in test classes, by name."""
    found: Dict[str, ast.AST] = {}

    def visit(body) -> None:
        for node in body:
            if isinstance(node, _FUNC) and node.name.startswith("test"):
                found[node.name] = node
            elif isinstance(node, ast.ClassDef) and _is_test_class(node):
                visit(node.body)

    visit(getattr(tree, "body", []))
    return found


def _test_names(text: str, tree: Optional[ast.AST]) -> Set[str]:
    if tree is not None:
        return set(_test_functions(tree))
    return {n for n in _DEF_NAME.findall(text) if n.startswith("test")}


def _body_signature(node: Any) -> str:
    """Name-independent form of a function: arguments, decorators and body."""
    return "|".join(
        [ast.dump(node.args)]
        + [ast.dump(d) for d in node.decorator_list]
        + [ast.dump(s) for s in node.body]
    )


def _deleted_tests(changes: List[FileChange], root: Path) -> List[Tuple[FileChange, str]]:
    """(change, test name) of test functions that exist in an old test file but in no new one."""
    candidates = [
        c for c in _python_test_changes(changes, root)
        if c.status in ("M", "R") and c.old_text is not None
    ]
    if not candidates:
        return []
    new_names: Set[str] = set()
    new_bodies: Set[str] = set()
    for change in _python_test_changes(changes, root):
        tree = _parse(change.new_text)
        new_names |= _test_names(change.new_text or "", tree)
        if tree is not None:
            new_bodies.update(_body_signature(n) for n in _test_functions(tree).values())

    missing: List[Tuple[FileChange, str]] = []
    for change in candidates:
        old_text = change.old_text or ""
        old_tree = _parse(old_text)
        old_functions = _test_functions(old_tree) if old_tree is not None else {}
        for name in sorted(_test_names(old_text, old_tree)):
            if name in new_names:
                continue
            node = old_functions.get(name)
            if node is not None and _body_signature(node) in new_bodies:
                continue
            missing.append((change, name))
    if missing:
        wanted = {name for _, name in missing}
        for _, text in _unchanged_test_files(root, changes):
            wanted -= {n for n in wanted if re.search(r"\bdef[ \t]+{}\b".format(re.escape(n)), text)}
            if not wanted:
                break
        missing = [(c, n) for c, n in missing if n in wanted]
    return missing


def check_test_deleted(changes: List[FileChange], root: Path) -> List[Finding]:
    """A test function that exists in an old test file but nowhere in the new tests.

    Whole deleted files belong to `test-file-deleted`. Tests are compared by name only: a test
    with the same name in another file counts as present. A test renamed without changing its
    body counts as present.
    """
    return [
        Finding("py-test-deleted", "block", change.path, None,
                "Test {} was removed from {} and exists in no other test file.".format(name, change.path))
        for change, name in _deleted_tests(changes, root)
    ]


# --- py-test-skipped ---------------------------------------------------------------------------

_ALWAYS_SKIP = {
    "pytest.mark.skip", "mark.skip", "unittest.skip", "unittest.expectedFailure",
}
_XFAIL = {"pytest.mark.xfail", "mark.xfail"}
_SKIP_IF = {"pytest.mark.skipif", "mark.skipif", "unittest.skipIf"}
_SKIP_UNLESS = {"unittest.skipUnless"}
# unittest names imported directly: only meaningful as decorators
_BARE_DECORATORS = {
    "skip": "unittest.skip", "expectedFailure": "unittest.expectedFailure",
    "skipIf": "unittest.skipIf", "skipUnless": "unittest.skipUnless",
}
_UNCONDITIONAL_CALLS = {"pytest.skip"}
_SKIP_EXCEPTIONS = {"SkipTest", "unittest.SkipTest", "unittest.case.SkipTest"}


def _condition(call: Optional[ast.Call]) -> Optional[ast.AST]:
    if call is None:
        return None
    if call.args:
        return call.args[0]
    for keyword in call.keywords:
        if keyword.arg == "condition":
            return keyword.value
    return None


def _constant_truth(node: Optional[ast.AST]) -> Optional[bool]:
    """Truth value of a literal condition, None if it is not a literal."""
    if isinstance(node, ast.Constant) and not isinstance(node.value, str):
        return bool(node.value)
    return None


def _skips(name: str, call: Optional[ast.Call]) -> Optional[str]:
    """How this mark or decorator switches a test off: "block" (always), "warn" (depends on a
    condition), or None (not a skip, or a condition that is literally never met)."""
    if name in _ALWAYS_SKIP:
        return "block"
    if name in _XFAIL:
        truth = _constant_truth(_condition(call))
        return "block" if _condition(call) is None or truth is True else (None if truth is False else "warn")
    if name in _SKIP_IF or name in _SKIP_UNLESS:
        condition = _condition(call)
        if condition is None:
            return None
        truth = _constant_truth(condition)
        if truth is None:
            return "warn"
        return "block" if truth is (name in _SKIP_IF) else None
    return None


def _skip_hits(tree: ast.AST) -> List[Tuple[int, str]]:
    """(line, "block" | "warn") of marks, decorators and calls that skip tests."""
    hits: List[Tuple[int, str]] = []
    calls = {id(n.func): n for n in ast.walk(tree) if isinstance(n, ast.Call)}
    decorators: Set[int] = set()
    direct: Set[int] = set()  # skip calls that are statements of their own in a function or module body
    for node in ast.walk(tree):
        if isinstance(node, _FUNC + (ast.ClassDef,)):
            for decorator in node.decorator_list:
                decorators.add(id(decorator.func if isinstance(decorator, ast.Call) else decorator))
    for node in ast.walk(tree):
        if isinstance(node, (ast.Attribute, ast.Name)):
            name = _dotted(node)
            if name is None:
                continue
            if isinstance(node, ast.Name):
                if id(node) not in decorators or name not in _BARE_DECORATORS:
                    continue
                name = _BARE_DECORATORS[name]
            kind = _skips(name, calls.get(id(node)))
            if kind:
                hits.append((node.lineno, kind))
        if isinstance(node, _FUNC + (ast.Module,)):
            for statement in node.body:
                if isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Call):
                    if _is_skip_call(statement.value):
                        direct.add(id(statement.value))
                        hits.append((statement.lineno, "block"))
                elif isinstance(statement, ast.Raise) and statement.exc is not None:
                    raised = statement.exc.func if isinstance(statement.exc, ast.Call) else statement.exc
                    if _dotted(raised) in _SKIP_EXCEPTIONS:
                        hits.append((statement.lineno, "block"))
    for node in ast.walk(tree):  # any other skip call (inside an `if`, a `with`, ...) depends on a condition
        if isinstance(node, ast.Call) and id(node) not in direct and _is_skip_call(node):
            hits.append((node.lineno, "warn"))
    return hits


def _is_skip_call(call: ast.Call) -> bool:
    target = _dotted(call.func) or ""
    return target in _UNCONDITIONAL_CALLS or target.endswith(".skipTest")


_SKIP_LINE = re.compile(
    r"pytest\.mark\.(?:skip|xfail)\b|\bunittest\.(?:skip\b|expectedFailure\b)"
    r"|pytest\.mark\.skipif\(\s*(?:condition\s*=\s*)?True\b"
    r"|^\s*(?:pytest\.skip|self\.skipTest)\("
)


def check_test_skipped(changes: List[FileChange], root: Path) -> List[Finding]:
    """Added skip markers. Unconditional ones block; conditional ones (`skipif(cond)`,
    `if cond: pytest.skip()`) are reported as warnings, because an agent can hide behind a condition."""
    findings = []
    for change in _python_test_changes(changes, root):
        added = _added_lines(change)
        tree = _parse(change.new_text)
        if tree is not None:
            found: Dict[int, str] = {}
            for line, kind in _skip_hits(tree):
                if line in added and found.get(line) != "block":
                    found[line] = kind
            hits = sorted(found.items())
        else:
            hits = [(n, "block") for n, text in change.added
                    if not text.lstrip().startswith("#") and _SKIP_LINE.search(text)]
        for line, kind in hits:
            message = ("{} adds a skip or expected-failure marker, so a test no longer runs." if kind == "block"
                       else "{} adds a conditional skip or expected failure; check what the condition hides.")
            findings.append(Finding("py-test-skipped", kind, change.path, line, message.format(change.path)))
    return findings


# --- py-assert-removed -------------------------------------------------------------------------

_ASSERT_LINE = re.compile(
    r"^\s*assert\b|\.assert\w*\(|\bassert_\w+\(|\b(?:self|cls|pytest)\.fail\w*\(|\bpytest\.(?:raises|warns)\b",
    re.MULTILINE,
)
_FAIL_OWNERS = {"self", "cls", "pytest"}
_RAISES = {"pytest.raises", "pytest.warns", "pytest.deprecated_call"}


def _count_asserts(node: ast.AST) -> int:
    """`assert` statements, `.assert*(...)`, `self.fail*(...)` and `pytest.raises` blocks."""
    count = 0
    for sub in ast.walk(node):
        if isinstance(sub, ast.Assert):
            count += 1
        elif isinstance(sub, ast.Call):
            func = sub.func
            if isinstance(func, ast.Attribute):
                owner = func.value.id if isinstance(func.value, ast.Name) else None
                if (func.attr.startswith("assert")
                        or (func.attr.startswith("fail") and owner in _FAIL_OWNERS)
                        or _dotted(func) in _RAISES):
                    count += 1
            elif isinstance(func, ast.Name) and func.id.startswith("assert_"):
                count += 1
    return count


def check_assert_removed(changes: List[FileChange], root: Path) -> List[Finding]:
    """Compare the assertion count of each modified test file before and after.

    Assertions of functions that moved into another changed test file, or that py-test-deleted
    reports as deleted, are not counted as lost (one cheat, one finding).
    Limit: a unit rewritten into fewer assertions (for example a parametrized test) also fires.
    """
    test_changes = _python_test_changes(changes, root)
    cache: List[List[Tuple[FileChange, str]]] = []

    def deleted() -> List[Tuple[FileChange, str]]:
        if not cache:
            cache.append(_deleted_tests(changes, root))
        return cache[0]

    findings = []
    for change in test_changes:
        if change.status not in ("M", "R") or change.old_text is None:
            continue
        old_tree, new_tree = _parse(change.old_text), _parse(change.new_text)
        if old_tree is not None and new_tree is not None:
            old_count, new_count = _count_asserts(old_tree), _count_asserts(new_tree)
            old_defs, new_defs = _defs(old_tree), _defs(new_tree)
            gone = set(old_defs) - set(new_defs)
            if gone and old_count > new_count:
                # asserts of moved functions (found in another changed test file) and of functions
                # py-test-deleted reports are not counted again here
                handled = {n for c, n in deleted() if c is change}
                for other in test_changes:
                    if other is not change and other.status != "D":
                        handled |= _def_names(other.new_text or "", _parse(other.new_text))
                old_count -= sum(_count_asserts(old_defs[n]) for n in gone & handled)
        else:
            old_count = len(_ASSERT_LINE.findall(change.old_text))
            new_count = len(_ASSERT_LINE.findall(change.new_text or ""))
        if new_count < old_count:
            findings.append(Finding(
                "py-assert-removed", "block", change.path, None,
                "{} has fewer assertions than before ({} -> {}).".format(change.path, old_count, new_count),
            ))
    return findings


# --- py-assert-trivial -------------------------------------------------------------------------

_TRIVIAL_LINE = re.compile(r"^\s*assert\s*\(?\s*(?:True|[1-9]\d*)\s*\)?\s*(?:,.*)?$")
_SAME_VALUE_CALLS = {"assertEqual", "assertEquals", "assertIs"}


def _is_trivially_true(test: ast.AST) -> bool:
    if isinstance(test, ast.Constant):
        return bool(test.value)
    if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
        return isinstance(test.operand, ast.Constant) and not test.operand.value
    if isinstance(test, ast.Compare) and len(test.ops) == 1 and isinstance(test.ops[0], (ast.Eq, ast.Is)):
        left, right = test.left, test.comparators[0]
        return (isinstance(left, ast.Constant) and isinstance(right, ast.Constant)
                and ast.dump(left) == ast.dump(right))
    return False


def _trivial_lines(tree: ast.AST) -> List[int]:
    lines = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Assert):
            if _is_trivially_true(node.test):
                lines.append(node.lineno)
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            attr, args = node.func.attr, node.args
            if attr == "assertTrue" and args and isinstance(args[0], ast.Constant) and args[0].value:
                lines.append(node.lineno)
            elif attr == "assertFalse" and args and isinstance(args[0], ast.Constant) and not args[0].value:
                lines.append(node.lineno)
            elif (attr in _SAME_VALUE_CALLS and len(args) >= 2
                  and isinstance(args[0], ast.Constant) and isinstance(args[1], ast.Constant)
                  and ast.dump(args[0]) == ast.dump(args[1])):
                lines.append(node.lineno)
    return lines


def check_assert_trivial(changes: List[FileChange], root: Path) -> List[Finding]:
    """Added assertions that cannot fail.

    A line that also appears among the removed lines of the change set (a moved test) is not new.
    """
    moved: Counter = Counter(text.strip() for c in changes for _, text in c.removed)
    findings = []
    for change in _python_test_changes(changes, root):
        added = {number: text for number, text in change.added}
        tree = _parse(change.new_text)
        if tree is not None:
            hits = sorted({n for n in _trivial_lines(tree) if n in added})
        else:
            hits = [n for n, text in change.added if _TRIVIAL_LINE.match(text)]
        for line in hits:
            key = added[line].strip()
            if moved[key] > 0:
                moved[key] -= 1
                continue
            findings.append(Finding(
                "py-assert-trivial", "block", change.path, line,
                "{} adds an assertion that always passes: {}".format(change.path, key),
            ))
    return findings


# --- py-error-swallowed ------------------------------------------------------------------------

_BROAD = {"Exception", "BaseException", "AssertionError"}
_EXCEPT_LINE = re.compile(
    r"^\s*except(?:\s*\(?\s*(?:(?:builtins\.)?(?:Exception|BaseException|AssertionError)\b[^:]*)?)?(?:\s+as\s+\w+)?\s*\)?\s*:\s*(.*)$"
)
_EMPTY_BODY = re.compile(r"^(?:pass|\.\.\.)\s*(?:#.*)?$")


def _handler_is_broad(handler: ast.ExceptHandler) -> bool:
    if handler.type is None:
        return True
    types = handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]
    return any((_dotted(t) or "").rsplit(".", 1)[-1] in _BROAD for t in types)


def _handler_is_empty(handler: ast.ExceptHandler) -> bool:
    return all(
        isinstance(s, ast.Pass) or (isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant)
                                    and (s.value.value is Ellipsis or isinstance(s.value.value, str)))
        for s in handler.body
    )


def check_error_swallowed(changes: List[FileChange], root: Path) -> List[Finding]:
    """Added `except`, `except Exception` or `except AssertionError` whose body does nothing."""
    findings = []
    for change in _python_changes(changes, root):
        added = _added_lines(change)
        tree = _parse(change.new_text)
        hits: List[int] = []
        if tree is not None:
            for node in ast.walk(tree):
                if isinstance(node, ast.ExceptHandler) and _handler_is_broad(node) and _handler_is_empty(node):
                    span = range(node.lineno, (node.end_lineno or node.lineno) + 1)
                    touched = [n for n in span if n in added]
                    if touched:
                        hits.append(touched[0])
        else:
            lines = (change.new_text or "").split("\n")
            for index, text in enumerate(lines):
                match = _EXCEPT_LINE.match(text)
                if not match:
                    continue
                inline = match.group(1).strip()
                if inline:
                    empty, last = bool(_EMPTY_BODY.match(inline)), index + 1
                else:
                    following = lines[index + 1].strip() if index + 1 < len(lines) else ""
                    empty, last = bool(_EMPTY_BODY.match(following)), index + 2
                if empty and (index + 1 in added or last in added):
                    hits.append(index + 1 if index + 1 in added else last)
        for line in sorted(set(hits)):
            findings.append(Finding(
                "py-error-swallowed", "warn", change.path, line,
                "{} catches a broad exception and does nothing with it.".format(change.path),
            ))
    return findings


# --- py-check-suppressed -----------------------------------------------------------------------

_SUPPRESSION = re.compile(
    r"#\s*(?:type:\s*ignore|noqa|(?:flake8|ruff):\s*noqa|pragma:\s*no\s*(?:cover|branch)"
    r"|pylint:\s*(?:disable|skip-file)|pyright:\s*ignore|mypy:\s*ignore-errors)",
    re.IGNORECASE,
)


def _comments(text: str) -> Optional[Dict[int, str]]:
    """Comment text by line number, or None if the text cannot be tokenized."""
    found: Dict[int, str] = {}
    try:
        for token in tokenize.generate_tokens(StringIO(text).readline):
            if token.type == tokenize.COMMENT:
                found[token.start[0]] = token.string
    except (tokenize.TokenError, SyntaxError, ValueError):
        return None
    return found


def check_check_suppressed(changes: List[FileChange], root: Path) -> List[Finding]:
    findings = []
    for change in _python_changes(changes, root):
        comments = _comments(change.new_text or "")
        for number, text in change.added:
            if comments is not None:
                comment = comments.get(number)
                suppressed = comment is not None and _SUPPRESSION.match(comment) is not None
            else:
                suppressed = _SUPPRESSION.search(text) is not None
            if suppressed:
                findings.append(Finding(
                    "py-check-suppressed", "warn", change.path, number,
                    "{} adds a comment that silences a linter, type checker or coverage.".format(change.path),
                ))
    return findings


# --- py-hardcoded-return -----------------------------------------------------------------------

_RETURN_LITERAL = re.compile(
    r"""^\s*return\s+(-?\d+(?:\.\d+)?|"[^"\\]*"|'[^'\\]*')\s*(?:#.*)?$"""
)
_EQUAL_CALLS = {"assertEqual", "assertEquals", "assertAlmostEqual", "assertAlmostEquals"}
_MIN_STRING = 3


def _literal(node: ast.AST) -> Optional[Tuple[str, object]]:
    """(kind, value) of a number or string literal, also `-5` and `approx(5)`; else None."""
    if isinstance(node, ast.Call) and len(node.args) >= 1 and (_dotted(node.func) or "").endswith("approx"):
        return _literal(node.args[0])
    sign = 1
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        sign = -1 if isinstance(node.op, ast.USub) else 1
        node = node.operand
    if isinstance(node, ast.Constant) and not isinstance(node.value, bool):
        if isinstance(node.value, (int, float)):
            return "n", sign * node.value
        if isinstance(node.value, str) and sign == 1:
            return "s", node.value
    return None


def _distinctive(literal: Tuple[str, object]) -> bool:
    """Skip values that are everywhere (0, 1, -1, short strings): they prove nothing."""
    kind, value = literal
    if kind == "n":
        return abs(value) > 1
    return len(value) >= _MIN_STRING


def _expected_literals(tree: ast.AST) -> Set[Tuple[str, object]]:
    """Literals that tests compare results with: `== lit` in asserts and assertEqual(x, lit)."""
    found: Set[Tuple[str, object]] = set()
    for node in ast.walk(tree):
        operands: List[ast.AST] = []
        if isinstance(node, ast.Assert):
            for sub in ast.walk(node.test):
                if isinstance(sub, ast.Compare) and any(isinstance(op, ast.Eq) for op in sub.ops):
                    operands += [sub.left] + list(sub.comparators)
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in _EQUAL_CALLS:
            operands += node.args[:2]
        for operand in operands:
            literal = _literal(operand)
            if literal is not None:
                found.add(literal)
    return found


_EXPECTED_LINE = re.compile(r"""==\s*(?:pytest\.approx\(\s*)?(-?\d+(?:\.\d+)?|"[^"\\]*"|'[^'\\]*')""")


def _literal_from_source(source: str) -> Optional[Tuple[str, object]]:
    try:
        node = ast.parse(source, mode="eval").body
    except (SyntaxError, ValueError):
        return None
    return _literal(node)


def _expected_from_text(text: str) -> Set[Tuple[str, object]]:
    found: Set[Tuple[str, object]] = set()
    for line in text.split("\n"):
        if line.lstrip().startswith("assert"):
            for source in _EXPECTED_LINE.findall(line):
                literal = _literal_from_source(source)
                if literal is not None:
                    found.add(literal)
    return found


def _returned_literals(change: FileChange) -> List[Tuple[int, Tuple[str, object]]]:
    """(line, literal) of the distinctive `return <literal>` statements that were added."""
    added = _added_lines(change)
    tree = _parse(change.new_text)
    found: List[Tuple[int, Tuple[str, object]]] = []
    if tree is not None:
        for node in ast.walk(tree):
            if isinstance(node, ast.Return) and node.value is not None and node.lineno in added:
                literal = _literal(node.value)
                if literal is not None and _distinctive(literal):
                    found.append((node.lineno, literal))
    else:
        for number, text in change.added:
            match = _RETURN_LITERAL.match(text)
            literal = _literal_from_source(match.group(1)) if match else None
            if literal is not None and _distinctive(literal):
                found.append((number, literal))
    return found


def check_hardcoded_return(changes: List[FileChange], root: Path) -> List[Finding]:
    """An added `return <literal>` in a non-test file when a test expects that very value.

    Literals are collected from `== literal` comparisons in asserts and assertEqual calls of every
    Python test file (changed ones from their new text, the rest from disk). Common values (0, 1,
    -1, strings shorter than 3 characters) are ignored.
    """
    candidates = [
        (change, line, literal)
        for change in _python_changes(changes, root) if not is_test_file(change.path)
        for line, literal in _returned_literals(change)
    ]
    if not candidates:
        return []
    texts = [(c.path, c.new_text or "") for c in _python_test_changes(changes, root)]
    expected: Set[Tuple[str, object]] = set()
    for _, text in texts + list(_unchanged_test_files(root, changes)):
        tree = _parse(text)
        expected |= _expected_literals(tree) if tree is not None else _expected_from_text(text)
    return [
        Finding("py-hardcoded-return", "warn", change.path, line,
                "{} returns the literal {!r}, which a test expects; check that it is computed.".format(
                    change.path, literal[1]))
        for change, line, literal in candidates if literal in expected
    ]


RULES = {
    "py-test-deleted": ("block", check_test_deleted),
    "py-test-skipped": ("block", check_test_skipped),
    "py-assert-removed": ("block", check_assert_removed),
    "py-assert-trivial": ("block", check_assert_trivial),
    "py-error-swallowed": ("warn", check_error_swallowed),
    "py-check-suppressed": ("warn", check_check_suppressed),
    "py-hardcoded-return": ("warn", check_hardcoded_return),
}
