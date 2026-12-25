"""`assert-weakened`: an exact check of a value replaced by one that accepts more values.

`assert fee(4) == 8` turned into `assert fee(4) > 0`, `is not None` or `assert fee(4)`;
`expect(r).toBe(8)` turned into `expect(r).toBeDefined()`, `Assert.Equal(8, r)` into `Assert.NotNull(r)`. The test is still there and still has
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
from . import csharp as cs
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


# --- C# ----------------------------------------------------------------------------------------

_CS_EXACT = {"Equal", "AreEqual", "StrictEqual", "Equivalent", "AreEquivalent", "Same", "AreSame"}
_CS_LOOSE = {
    "NotNull", "IsNotNull", "NotEqual", "AreNotEqual", "NotStrictEqual", "NotSame", "AreNotSame", "NotEmpty",
    "IsNotEmpty", "IsType", "IsAssignableFrom", "IsAssignableTo", "IsInstanceOf", "IsInstanceOfType", "InRange",
    "IsInRange", "Contains", "StartsWith", "EndsWith", "Matches", "IsMatch", "Greater", "GreaterOrEqual", "Less",
    "LessOrEqual", "IsGreaterThan", "IsGreaterThanOrEqualTo", "IsLessThan", "IsLessThanOrEqualTo", "Positive",
    "IsPositive", "Negative", "IsNegative", "NotZero",
}
_CS_TRUE, _CS_FALSE = {"True", "IsTrue"}, {"False", "IsFalse"}
# After `x.Should().`, `x.Should` (Shouldly) and TUnit's `Assert.That(x).Is`.
_FLUENT_EXACT = re.compile(r"(?:Be|BeEquivalentTo|BeSameAs|BeApproximately|Equal|EqualTo|EquivalentTo|HaveCount)")
_FLUENT_LOOSE = re.compile(
    r"(?:Not\w+|(?:Be)?(?:Greater|Less)\w*|(?:Be)?(?:InRange|Between|Positive|Negative|OneOf|OfType|TypeOf)|(?:Be)?Assignable\w+"
    r"|Contains?\w*|Starts?With\w*|Ends?With\w*|Match\w*|HaveValue|HaveCount(?:Greater|Less)\w+)")
_FLUENT_START = re.compile(r"\.\s*Should(?:\s*\(\s*\)|(?=[A-Z]))")
_FLUENT_ITEM = re.compile(r"\s*\.?\s*([A-Za-z_]\w*)(?:\s*<[^();{}]*>)?\s*(\()?")
# NUnit constraints: `Assert.That(x, Is.EqualTo(8))`.
_CONSTRAINT_EXACT = re.compile(r"(?:Is\.(?:EqualTo|EquivalentTo|SameAs)|Has\.(?:Count|Length)\.EqualTo)\((.*?)\)", re.S)
_CONSTRAINT_LOOSE = re.compile(
    r"Is\.(?:Not|Greater|Less|AtLeast|AtMost|InRange|InstanceOf|TypeOf|Assignable|Positive|Negative|AnyOf)|Does\.|Has\.|Contains\.")
_CAST = re.compile(r"\([A-Za-z_][\w.<>,]*\??(?:\[\])?\)(?=[\w(@])")
_CS_PART = re.compile(  # a loose check of `r.Count` or `r.Contains(1)` is a check of `r` too
    r"(.+?)[?!]?\.(?:HasValue|Count|Length|(?:Any|Count|Contains|StartsWith|EndsWith|GetType|ToString)\(.*\))", re.S)
_CS_EMPTY = re.compile(r"!?(?:string|String)\.IsNullOr(?:Empty|WhiteSpace)\((.+)\)", re.S)
_CS_EQUALS = re.compile(r"(.+)\.(?:Equals|SequenceEqual)\((.+)\)", re.S)
_CS_OPERATOR = re.compile(r"(?<![=!<>])(==|!=|<=|>=)(?!=)|(?<![\w\s<=>])?\s(<|>)\s|\s(is)\s")


def _cs_norm(text: str) -> str:
    """The expression without layout, casts, outer parentheses, `await` and `!`."""
    text = re.sub(r"^\s*await\s+", "", text)
    text = cs._squash(text).rstrip("!")
    while True:
        cast = _CAST.match(text)
        if cast:
            text = text[cast.end():]
        elif text.startswith("(") and cs._match_close(cs.scan(text).masked, 0) == len(text) - 1:
            text = text[1:-1]
        else:
            return text


def _cs_subjects(parts: Sequence[str], loose: bool) -> Tuple[str, ...]:
    found = []
    for part in parts:
        if cs._literal(part) is not None or not part.strip():
            continue
        text = _cs_norm(part)
        found.append(text)
        inner = (_CS_EMPTY.fullmatch(text) or _CS_PART.fullmatch(text)) if loose else None
        if inner:
            found.append(_cs_norm(inner.group(1)))
    return tuple(dict.fromkeys(found))


def _is_cs_bool(text: str) -> bool:
    literal = cs._literal(text)
    return literal is not None and literal[0] == "bool"


Pairs = List[Tuple[bool, Tuple[str, ...]]]


def _exact(*sides: str) -> Pairs:
    """An equality; one with `true` or `false` is only another spelling of `Assert.True`."""
    return [] if any(_is_cs_bool(side) for side in sides) else [(True, _cs_subjects(sides, False))]


def _cs_split(text: str, operator: str) -> List[str]:
    """`text` split at a two-character operator outside of brackets and strings."""
    masked, parts, depth, begin, i = cs.scan(text).masked, [], 0, 0, 0
    while i < len(masked):
        depth += (masked[i] in "([{") - (masked[i] in ")]}")
        if depth == 0 and masked.startswith(operator, i):
            parts.append(text[begin:i])
            i += len(operator)
            begin = i
            continue
        i += 1
    return parts + [text[begin:]]


def _cs_condition(text: str, holds: bool) -> Pairs:
    """The checks in `Assert.True(text)` (`holds`) or `Assert.False(text)`."""
    if re.match(r"\s*(?:async\b|\w+\s*=>|\([^()]*\)\s*=>)", text):
        return []  # a lambda
    alternatives = _cs_split(text, "||")
    if len(alternatives) > 1:
        return [(False, subjects) for part in alternatives for _, subjects in _cs_condition(part, holds)]
    parts = _cs_split(text, "&&")
    if len(parts) > 1:
        return [pair for part in parts for pair in _cs_condition(part, holds)]
    masked = cs.scan(text).masked
    for match in _CS_OPERATOR.finditer(masked):
        before = masked[:match.start()]
        if before.count("(") != before.count(")"):
            continue
        operator = match.group(1) or match.group(2) or match.group(3)
        sides = [text[:match.start()], text[match.end():]]
        if operator == "is":
            return [(False, _cs_subjects(sides[:1], True))]
        if operator == ("==" if holds else "!="):
            return _exact(*sides)
        return [(False, _cs_subjects(sides, True))]
    equals = _CS_EQUALS.fullmatch(text.strip()) if holds else None
    if equals:
        return _exact(equals.group(1), equals.group(2))
    return [(False, _cs_subjects([text], True))]


def _cs_constraint(subject: str, constraint: str) -> Pairs:
    """NUnit: `Assert.That(subject, constraint)`."""
    squashed = cs._squash(constraint)
    exact = _CONSTRAINT_EXACT.match(squashed)
    if exact and ".Or." not in squashed:
        return [] if _is_cs_bool(exact.group(1)) else [(True, _cs_subjects([subject], False))]
    if exact or _CONSTRAINT_LOOSE.match(squashed):
        return [(False, _cs_subjects([subject], True))]
    return []


def _cs_fluent(scan: cs.Scan, pos: int, subject: str) -> Tuple[int, Pairs]:
    """(end, checks) of `.Be(8).And.BePositive()` from `pos` on, all about `subject`."""
    found: Pairs = []
    loose_only = False
    while True:
        item = _FLUENT_ITEM.match(scan.masked, pos)
        if not item:
            break
        name = item.group(1)
        if not item.group(2):
            if name not in ("And", "Or"):
                break  # `.Which`, `.Subject`: about something else
            loose_only = loose_only or name == "Or"
            pos = item.end()
            continue
        close = cs._match_close(scan.masked, item.end() - 1)
        if close < 0:
            break
        args = [cs._unnamed(scan.code[a:b]) for a, b in cs._split_args(scan.masked, item.end() - 1, close)]
        pos = close + 1
        name = re.sub(r"^Is(?=[A-Z])", "", name)
        if _FLUENT_EXACT.fullmatch(name):
            if args and not _is_cs_bool(args[0]):
                found.append((True, _cs_subjects([subject], False)))
        elif _FLUENT_LOOSE.fullmatch(name):
            found.append((False, _cs_subjects([subject], True)))
        elif name in ("BeTrue", "True", "BeFalse", "False"):
            found += _cs_condition(subject, name.endswith("True"))
        if not re.match(r"\s*\.", scan.masked[pos:pos + 200]):
            break
    if loose_only:
        found = [(False, subjects) for _, subjects in found]
    return pos, found


def _expression_start(masked: str, end: int) -> int:
    """Offset where the expression that ends at `end` starts: `cart.Items[0].Price` before `.Should()`."""
    i = end
    while i > 0:
        ch = masked[i - 1]
        if ch in ")]":
            depth, i = 1, i - 1
            while i > 0 and depth:
                i -= 1
                depth += (masked[i] in ")]}") - (masked[i] in "([{")
        elif ch.isalnum() or ch in "_.?!@\"$":
            i -= 1
            if ch == '"':  # the inside of a string is blank
                i = max(masked.rfind('"', 0, i), 0)
        elif ch.isspace() and masked[i:i + 1] in (".", "?"):  # a chain over several lines
            i -= 1
        else:
            break
    return i


def _cs_checks(text: str) -> Checks:
    scan = cs.scan(text)
    masked, code = scan.masked, scan.code
    spans: List[Tuple[int, int, bool, Tuple[str, ...]]] = []
    for match in cs._ASSERT_CALL.finditer(masked):
        close = cs._match_close(masked, match.end() - 1)
        args = [cs._unnamed(code[a:b]) for a, b in cs._split_args(masked, match.end() - 1, close)] if close >= 0 else []
        name, end = match.group(1), close + 1
        pairs: Pairs = []
        if not args:
            continue
        if name in _CS_EXACT and len(args) >= 2:
            pairs = _exact(args[0], args[1])
        elif name in _CS_LOOSE:
            pairs = [(False, _cs_subjects(args[:2], True))]
        elif name in _CS_TRUE or name in _CS_FALSE:
            pairs = _cs_condition(args[0], name in _CS_TRUE)
        elif name == "That" and re.match(r"\s*\.", masked[end:end + 200]):  # TUnit
            end, pairs = _cs_fluent(scan, end, args[0])
        elif name == "That" and (len(args) == 1 or cs._literal(args[1]) is not None or args[1].startswith("$")):
            pairs = _cs_condition(args[0], True)
        elif name == "That":
            pairs = _cs_constraint(args[0], args[1])
        spans += [(match.start(), end, exact, subjects) for exact, subjects in pairs]
    for match in _FLUENT_START.finditer(masked):
        start = _expression_start(masked, match.start())
        end, pairs = _cs_fluent(scan, match.end(), code[start:match.start()])
        spans += [(start, end, exact, subjects) for exact, subjects in pairs]
    found: Checks = {}
    for decl in scan.tests():
        checks = found.setdefault(_SEP.join(part for part in (decl.owner, decl.name) if part), [])
        checks += [Check(exact, subjects, scan.line_of(start), scan.line_of(end - 1))
                   for start, end, exact, subjects in spans if decl.body[0] <= start < decl.body[1]]
    return found


# --- the rule ----------------------------------------------------------------------------------


def _checks(text: Optional[str], language: Optional[str]) -> Checks:
    if text is None:
        return {}
    if language == "javascript":
        return _js_checks(text)
    if language == "csharp":
        return _cs_checks(text)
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
        if language not in ("python", "javascript", "csharp"):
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
