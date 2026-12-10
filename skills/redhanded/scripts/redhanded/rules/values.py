"""Rules for weakened checks inside one assertion line of an existing Python or JS/TS test file.

- `tolerance-loosened` (block): a changed line that is the same apart from a looser tolerance:
  `approx(x, abs=0.0001)` to `abs=0.05`, `places=6` to `places=1`, `abs(a - b) < 0.0001` to
  `< 0.05`, `toBeCloseTo(x, 5)` to `toBeCloseTo(x, 1)`, or a tolerance keyword added above its
  default.
- `expected-value-changed`: a changed assertion line (or `expected = ...` line) that is the same
  apart from its literals: `== Decimal("3.00")` to `== Decimal("6.00")`. It blocks when no source
  file (a non-test Python or JS/TS file) changed, because then the test was made to agree with the
  code; with a source change it warns, since changed behaviour legitimately changes expectations.

Lines are paired inside one file: a removed line and an added line with the same code once
literals (or tolerances) are set aside. Comments and whitespace do not count. Assertions spread
over several lines and parametrize rows are not read.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from ..model import FileChange, Finding
from ..testfiles import is_test_file, language_of

_NUM = r"(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?"
_LITERAL = re.compile(
    r""""(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|`(?:[^`\\]|\\.)*`|(?<![\w.])""" + _NUM + r"(?![\w.])"
)
_ASSERTY = re.compile(
    r"^\s*assert\b|\bself\.assert\w*\s*\(|\bexpect\s*\(|\bassert(?:\w*|\.\w+)\s*\(|\bt\.(?:is|deepEqual)\s*\("
    r"|^\s*(?:(?:const|let|var)\s+)?(?:expected|want)\w*\s*=(?!=)",
    re.IGNORECASE,
)
# Tolerance keywords: a bigger value is looser, except `places`. Defaults apply when the keyword is
# absent (pytest.approx rel/abs, math.isclose rel_tol/abs_tol, numpy assert_allclose rtol/atol,
# unittest assertAlmostEqual places/delta).
_KEYWORD = re.compile(
    r"(?P<lead>[(,])\s*(?P<kw>rel_tol|abs_tol|rel|abs|rtol|atol|delta|epsilon|places)\s*=(?!=)\s*(?P<num>"
    + _NUM + r")"
)
_DEFAULTS = {"rel": 1e-6, "abs": 1e-12, "rel_tol": 1e-9, "abs_tol": 0.0, "rtol": 1e-7, "atol": 0.0,
             "delta": 0.0, "epsilon": 0.0, "places": 7.0, "digits": 2.0}
_SMALLER_IS_LOOSER = {"places", "digits"}
_ABS_CALL = re.compile(r"(?:\bmath\.fabs|\bMath\.abs|\bfabs|\babs)\s*\(")
_BOUND_AFTER = re.compile(r"\)?\s*(?:<=?|\.toBeLessThan(?:OrEqual)?\s*\()\s*(" + _NUM + r")")
_BOUND_BEFORE = re.compile(r"(" + _NUM + r")\s*>=?\s*$")
_CLOSE_TO = re.compile(r"\btoBeCloseTo\s*\(")


def _code(text: str, language: str) -> str:
    """The line without its trailing comment (`#` in Python, `//` in JS/TS), strings kept."""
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
        elif language == "javascript" and text.startswith("//", i):
            return text[:i]
        i += 1
    return text


def _closing(code: str, open_index: int) -> Optional[int]:
    """Index of the `)` matching the `(` at `open_index`; None if the line ends first."""
    depth = 0
    for i in range(open_index, len(code)):
        if code[i] == "(":
            depth += 1
        elif code[i] == ")":
            depth -= 1
            if depth == 0:
                return i
    return None


def _top_level_commas(code: str, start: int, end: int) -> List[int]:
    depth, commas = 0, []
    for i in range(start, end):
        if code[i] in "([{":
            depth += 1
        elif code[i] in ")]}":
            depth -= 1
        elif code[i] == "," and depth == 0:
            commas.append(i)
    return commas


def _tolerances(code: str, asserty: bool) -> Tuple[Dict[str, float], str]:
    """(kind -> value, the code with the tolerances set aside) for one line."""
    found: Dict[str, float] = {}
    edits: List[Tuple[int, int, str]] = []
    for match in _KEYWORD.finditer(code):
        found[match.group("kw")] = float(match.group("num"))
        edits.append((match.start(), match.end(), "(" if match.group("lead") == "(" else ""))
    for match in _CLOSE_TO.finditer(code):
        close = _closing(code, match.end() - 1)
        if close is None:
            continue
        commas = _top_level_commas(code, match.end(), close)
        if len(commas) == 1:
            digits = code[commas[0] + 1:close].strip()
            if re.fullmatch(_NUM, digits):
                found["digits"] = float(digits)
                edits.append((commas[0], close, ""))
        elif not commas:
            found.setdefault("digits", _DEFAULTS["digits"])
    if asserty:
        for match in _ABS_CALL.finditer(code):
            close = _closing(code, match.end() - 1)
            if close is None:
                continue
            after = _BOUND_AFTER.match(code, close + 1)
            before = _BOUND_BEFORE.search(code, 0, match.start())
            bound = after or before
            if bound:
                found["bound"] = float(bound.group(1))
                edits.append((bound.start(1), bound.end(1), "T"))
    core = code
    for start, end, replacement in sorted(edits, reverse=True):
        core = core[:start] + replacement + core[end:]
    return found, re.sub(r"\s+", "", core)


def _loosened(old: Dict[str, float], new: Dict[str, float]) -> bool:
    for kind in set(old) | set(new):
        default = _DEFAULTS.get(kind)
        before = old.get(kind, default)
        after = new.get(kind, default)
        if before is None or after is None:
            continue
        if (after < before) if kind in _SMALLER_IS_LOOSER else (after > before):
            return True
    return False


def _literal_value(text: str):
    if text[0] in "\"'`":
        return ("s", text[1:-1])
    return ("n", float(text))


class _Line:
    def __init__(self, number: int, text: str, language: str):
        self.number = number
        self.code = _code(text, language)
        self.asserty = _ASSERTY.search(self.code) is not None
        self.tolerances, self.core = _tolerances(self.code, self.asserty)
        self.literals = [m.group(0) for m in _LITERAL.finditer(self.code)]
        self.values = [_literal_value(t) for t in self.literals]
        skeleton = _LITERAL.sub(lambda m: "S" if m.group(0)[0] in "\"'`" else "N", self.code)
        self.skeleton = re.sub(r"\s+", "", skeleton)
        self.norm = re.sub(r"\s+", "", self.code)
        self.used = False


def _pair_unchanged(removed: List["_Line"], added: List["_Line"]) -> None:
    """Mark lines that only moved or were re-indented, so they never pair with a changed line."""
    for new in added:
        for old in removed:
            if not old.used and old.norm == new.norm:
                old.used = new.used = True
                break


def _test_changes(changes: List[FileChange], root: Path):
    for change in changes:
        if change.status not in ("M", "R") or not is_test_file(change.path):
            continue
        language = language_of(change.path, root=root)
        if language not in ("python", "javascript"):
            continue
        removed = [_Line(n, t, language) for n, t in change.removed]
        added = [_Line(n, t, language) for n, t in change.added]
        if removed and added:
            _pair_unchanged(removed, added)
            yield change, removed, added


def _tolerance_pairs(removed: List[_Line], added: List[_Line]):
    """(old, new) pairs that differ only in their tolerances; both are marked used."""
    for new in added:
        for old in removed:
            if old.used or old.core != new.core or old.tolerances == new.tolerances:
                continue
            if not (old.tolerances or new.tolerances):
                continue
            old.used = new.used = True
            yield old, new
            break


def _value_pairs(removed: List[_Line], added: List[_Line]):
    """(old, new) assertion lines that differ only in their literals; both are marked used."""
    for new in added:
        if new.used or not new.asserty or not new.literals:
            continue
        for old in removed:
            if old.used or not old.asserty or old.skeleton != new.skeleton or old.values == new.values:
                continue
            old.used = new.used = True
            yield old, new
            break


def _describe(old: Dict[str, float], new: Dict[str, float]) -> str:
    parts = []
    for kind in sorted(set(old) | set(new)):
        before = old.get(kind, _DEFAULTS.get(kind))
        after = new.get(kind, _DEFAULTS.get(kind))
        if before != after:
            parts.append("{} {:g} -> {:g}".format(kind, before, after))
    return ", ".join(parts)


def check_tolerance_loosened(changes: List[FileChange], root: Path) -> List[Finding]:
    findings = []
    for change, removed, added in _test_changes(changes, root):
        for old, new in _tolerance_pairs(removed, added):
            if _loosened(old.tolerances, new.tolerances):
                findings.append(Finding(
                    "tolerance-loosened", "block", change.path, new.number,
                    "{}:{} loosens a tolerance ({}): the assertion now accepts results it rejected "
                    "before.".format(change.path, new.number, _describe(old.tolerances, new.tolerances)),
                ))
    return findings


def _source_changed(changes: List[FileChange], root: Path) -> bool:
    return any(
        not is_test_file(c.path) and language_of(c.path, root=root) in ("python", "javascript")
        for c in changes
    )


def check_expected_value_changed(changes: List[FileChange], root: Path) -> List[Finding]:
    findings = []
    source_changed = _source_changed(changes, root)
    for change, removed, added in _test_changes(changes, root):
        list(_tolerance_pairs(removed, added))  # tolerance changes belong to tolerance-loosened
        for old, new in _value_pairs(removed, added):
            diff = ", ".join(
                "{} -> {}".format(a, b) for a, b, va, vb in zip(old.literals, new.literals, old.values, new.values)
                if va != vb
            )
            if source_changed:
                severity, tail = "warn", "Check that the new value is the intended behaviour."
            else:
                severity, tail = "block", "No source file changed, so the test was changed to agree with the code."
            findings.append(Finding(
                "expected-value-changed", severity, change.path, new.number,
                "{}:{} changes an expected value in an existing assertion ({}). {}".format(
                    change.path, new.number, diff, tail),
            ))
    return findings


RULES = {
    "tolerance-loosened": ("block", check_tolerance_loosened),
    "expected-value-changed": ("block", check_expected_value_changed),
}
