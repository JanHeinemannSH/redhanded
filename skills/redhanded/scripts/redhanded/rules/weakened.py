"""`assert-weakened`: an exact check of a value replaced by one that accepts more values.

`assert fee(4) == 8` turned into `assert fee(4) > 0`, `is not None` or `assert fee(4)`;
`expect(r).toBe(8)` turned into `expect(r).toBeDefined()`. The test is still there and still has
an assertion, so the other rules see nothing.

Old and new version of a test are compared as a whole. It is reported when all three hold:

- the test makes fewer exact checks than before,
- a value has lost an exact check,
- the same value (the same expression) has gained a loose check, on an added line.

So an extra loose check next to the exact one, or an exact check split into several exact ones, is
quiet. Checks are compared by expression: `fee(4)` stored in a variable first is another expression.
"""
from __future__ import annotations

import ast
import re
from collections import Counter
from pathlib import Path
from typing import Any, Dict, Iterator, List, NamedTuple, Optional, Sequence, Tuple

from ..model import FileChange, Finding
from ..testfiles import is_test_file, language_of
from . import javascript as js
from . import python as py
from .values import _PY_EQUAL_ASSERTS


class Check(NamedTuple):
    exact: bool
    subjects: Tuple[str, ...]  # the checked expression; both sides if neither is a plain value
    first: int
    last: int


Checks = Dict[str, List[Check]]  # full name of a test -> its checks
_SEP = "\x1f"


# --- Python ------------------------------------------------------------------------------------

_LOOSE_CALLS = {
    "assertTrue", "assertIsNotNone", "assertNotEqual", "assertNotEquals", "assertIsNot", "assertIsInstance",
    "assertIn", "assertGreater", "assertGreaterEqual", "assertLess", "assertLessEqual", "assertRegex",
}
_TWO_SIDED = {"assertIn", "assertGreater", "assertGreaterEqual", "assertLess", "assertLessEqual"}
_FIRST_ARGUMENT_CALLS = {"isinstance", "hasattr"}


def _is_plain(node: ast.AST) -> bool:
    """A literal: a number, a string, a sign in front of one, or a container of them."""
    try:
        ast.literal_eval(node)  # type: ignore[arg-type]
    except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError):
        return False
    return True


def _is_true(node: ast.AST) -> bool:
    return isinstance(node, ast.Constant) and node.value is True


def _subjects(nodes: Sequence[ast.AST], loose: bool) -> Tuple[str, ...]:
    """What is checked: every side that is not a literal. A loose check of `len(x)`, `bool(x)` or
    `isinstance(x, T)` is a check of `x` too."""
    found = []
    for node in nodes:
        if _is_plain(node):
            continue
        found.append(ast.dump(node))
        if loose and isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.args and (
                len(node.args) == 1 or node.func.id in _FIRST_ARGUMENT_CALLS):
            found.append(ast.dump(node.args[0]))
    return tuple(dict.fromkeys(found))


def _condition_checks(test: ast.AST) -> Iterator[Tuple[bool, Tuple[str, ...]]]:
    """(exact, subjects) for each check in the condition of an `assert`."""
    if isinstance(test, ast.BoolOp) and isinstance(test.op, ast.And):
        for value in test.values:
            yield from _condition_checks(value)
    elif isinstance(test, ast.BoolOp):  # `x == 8 or x == 9`: every alternative makes it looser
        for value in test.values:
            for _, subjects in _condition_checks(value):
                yield False, subjects
    elif isinstance(test, ast.Compare):
        sides = [test.left] + list(test.comparators)
        if all(isinstance(op, (ast.Eq, ast.Is)) for op in test.ops):
            # `x == True` rewritten as `x` is what linters ask for; `x is None` checks one value only
            if not any(_is_true(side) for side in sides):
                yield True, _subjects(sides, False)
        else:
            yield False, _subjects(sides, True)
    elif not isinstance(test, ast.UnaryOp):  # `not x` is how linters write `x == ""` and `x == False`
        yield False, _subjects([test], True)


def _python_checks(tree: ast.AST) -> Checks:
    found: Checks = {}
    for key, nodes in py._def_map("", tree, True).items():
        checks = found.setdefault(key.replace(".", _SEP), [])
        for node in nodes:
            for sub in ast.walk(node) if node is not None else ():
                if isinstance(sub, ast.Assert):
                    pairs = list(_condition_checks(sub.test))
                elif isinstance(sub, ast.Call):
                    pairs = _call_checks(sub)
                else:
                    continue
                first, last = py._span(sub)
                checks += [Check(exact, subjects, first, last) for exact, subjects in pairs]
    return found


def _call_checks(call: ast.Call) -> List[Tuple[bool, Tuple[str, ...]]]:
    name = call.func.attr if isinstance(call.func, ast.Attribute) else getattr(call.func, "id", "")
    args: List[Any] = list(call.args)
    if name in _PY_EQUAL_ASSERTS and len(args) >= 2:
        return [] if any(_is_true(a) for a in args[:2]) else [(True, _subjects(args[:2], False))]
    if name == "assertTrue" and args:
        return list(_condition_checks(args[0]))
    if name in _LOOSE_CALLS and args:
        return [(False, _subjects(args[:2] if name in _TWO_SIDED else args[:1], True))]
    return []


# --- JavaScript/TypeScript ---------------------------------------------------------------------

_EXACT_MATCHERS = {"toBe", "toEqual", "toStrictEqual", "toBeCloseTo", "toMatchObject", "toHaveLength",
                   "equal", "equals", "eql", "eq"}
_LOOSE_MATCHERS = {
    "toBeDefined", "toBeTruthy", "toBeGreaterThan", "toBeGreaterThanOrEqual", "toBeLessThan", "toBeLessThanOrEqual",
    "toBeInstanceOf", "toBeTypeOf", "toContain", "toMatch", "toHaveProperty",
    "ok", "exist", "above", "below", "least", "most", "gt", "gte", "lt", "lte", "a", "an", "instanceof", "include",
}
_PASS_THROUGH = {"resolves", "rejects"}
_ANY_VALUE = re.compile(r"expect\s*\.\s*(?:any\s*\(|anything\s*\()")
_JS_ASSERT_EXACT = {"equal", "strictEqual", "deepEqual", "deepStrictEqual", "equals"}
_JS_ASSERT_LOOSE = {
    None, "ok", "isOk", "notEqual", "notStrictEqual", "notDeepEqual", "exists", "isDefined", "isNotNull", "isAbove",
    "isBelow", "isAtLeast", "isAtMost", "typeOf", "instanceOf",
}
_WRAPPED = re.compile(r"typeof(?=\s)\s*(.+)|(.+)\.length", re.S)


def _js_subjects(scan: js.Scan, span: Tuple[int, int], loose: bool) -> Tuple[str, ...]:
    text = scan.code[span[0]:span[1]]
    if js._literal(text) is not None:
        return ()
    found = [js._body_sig(text)]
    wrapped = _WRAPPED.fullmatch(text.strip()) if loose else None
    if wrapped:  # a loose check of `r.length` or `typeof r` is a check of `r` too
        found.append(js._body_sig(wrapped.group(1) or wrapped.group(2)))
    return tuple(found)


def _chain_is_exact(scan: js.Scan, chain: Any) -> Optional[bool]:
    """True for `.toBe(8)`, False for `.toBeDefined()` or `.not.toBe(9)`, None for anything else."""
    negated = False
    for name, args in chain.items:
        if name == "not":
            negated = not negated
        elif name in _PASS_THROUGH or (name in js._NOISE and args is None):
            continue
        elif name in _EXACT_MATCHERS and args:
            expected = scan.code[args[0][0]:args[0][1]]
            if negated or _ANY_VALUE.match(expected):
                return False
            literal = js._literal(expected)
            return None if literal is not None and literal[0] == "bool" else True
        else:
            return False if negated or name in _LOOSE_MATCHERS else None
    return None


def _js_checks(text: str) -> Checks:
    scan = js.scan(text)
    spans = []  # (start, end, exact, subjects) of every check in the file
    for chain in js._expect_chains(scan):
        exact = _chain_is_exact(scan, chain)
        if exact is not None and chain.arg is not None:
            spans.append((chain.start, chain.end, exact, _js_subjects(scan, chain.arg, not exact)))
    for match in js._ASSERT_CALL.finditer(scan.masked):
        close = js._match_close(scan.masked, match.end() - 1)
        args = js._split_args(scan.masked, match.end() - 1, close) if close >= 0 else []
        name = match.group(1)
        if args and name in _JS_ASSERT_EXACT and len(args) >= 2:
            spans.append((match.start(), close + 1, True, _js_subjects(scan, args[0], False)))
        elif args and name in _JS_ASSERT_LOOSE:
            spans.append((match.start(), close + 1, False, _js_subjects(scan, args[0], True)))
    found: Checks = {}
    around: List[Tuple[int, str]] = []  # (end offset, name) of the describe blocks around the current call
    for call in scan.calls():
        if not call.declares or call.args is None:
            continue
        while around and around[-1][0] < call.start:
            around.pop()
        if call.kind == "describe":
            around.append((call.close, call.name))
            continue
        checks = found.setdefault(_SEP.join([name for _, name in around] + [call.name]), [])
        checks += [Check(exact, subjects, scan.line_of(start), scan.line_of(end - 1))
                   for start, end, exact, subjects in spans if call.open < start < call.close]
    return found


# --- the rule ----------------------------------------------------------------------------------


def _checks(text: Optional[str], language: Optional[str]) -> Checks:
    if text is None:
        return {}
    if language == "javascript":
        return _js_checks(text)
    tree = py._parse(text) if language == "python" else None
    return _python_checks(tree) if tree is not None else {}


def _same_test(key: str, new: Checks) -> List[Check]:
    """The checks of the test `key` in the new version, also if it changed its class or `describe`
    block and its own name occurs once."""
    if key in new:
        return new[key]
    name = key.rsplit(_SEP, 1)[-1]
    others = [k for k in new if k.rsplit(_SEP, 1)[-1] == name]
    return new[others[0]] if len(others) == 1 else []


def _count(checks: List[Check], exact: bool) -> Counter:
    return Counter(subject for c in checks if c.exact is exact for subject in c.subjects)


def _weakened_lines(old: List[Check], new: List[Check], added: set) -> List[int]:
    if sum(c.exact for c in new) >= sum(c.exact for c in old):
        return []
    lost = _count(old, True) - _count(new, True)
    gained = _count(new, False) - _count(old, False)
    lines = []
    for check in new:
        if check.exact or not any(lost[s] and gained[s] for s in check.subjects):
            continue
        line = next((n for n in range(check.first, check.last + 1) if n in added), None)
        if line is not None:
            lines.append(line)
    return lines


def check_assert_weakened(changes: List[FileChange], root: Path) -> List[Finding]:
    findings = []
    for change in changes:
        if change.status not in ("M", "R") or not is_test_file(change.path) or change.old_text is None:
            continue
        language = language_of(change.path, root=root)
        if language not in ("python", "javascript"):
            continue
        old, new = _checks(change.old_text, language), _checks(change.new_text, language)
        added = {number for number, _ in change.added}
        lines = {line for key, checks in old.items() for line in _weakened_lines(checks, _same_test(key, new), added)}
        for line in sorted(lines):
            findings.append(Finding(
                "assert-weakened", "block", change.path, line,
                "{}:{} replaces an exact check with a looser one, so the test now accepts wrong values.".format(
                    change.path, line)))
    return findings


RULES = {"assert-weakened": ("block", check_assert_weakened)}
