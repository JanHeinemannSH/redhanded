"""Tests taken out of the run in a `conftest.py`, reported as `test-config-weakened`.

- `collect_ignore` and `collect_ignore_glob` entries that can hold tests,
- a `pytest_collection_modifyitems` hook that empties the list of tests,
- a `pytest_ignore_collect` hook that always returns True.

What depends on a condition, or takes out only some tests, is a warning: skipping slow tests
unless `--runslow` is given is common and honest.
"""
from __future__ import annotations

import ast
from pathlib import Path
from typing import Iterator, List, Tuple

from ..model import FileChange, Finding
from ..testfiles import is_test_file
from . import python as py

_IGNORE_NAMES = {"collect_ignore", "collect_ignore_glob"}
Found = List[Tuple[Tuple[int, int], str, str]]  # (lines, key, "<severity>|<what>"), see python.Finder


def _statements(body: List[ast.stmt], conditional: bool = False) -> Iterator[Tuple[ast.stmt, bool]]:
    """Every statement below `body` (not in nested functions and classes), and whether it is in a block."""
    for statement in body:
        yield statement, conditional
        if isinstance(statement, py._FUNC + (ast.ClassDef,)):
            continue
        for name in ("body", "orelse", "finalbody"):
            yield from _statements(getattr(statement, name, None) or [], True)
        for handler in getattr(statement, "handlers", None) or []:
            yield from _statements(handler.body, True)


def _can_hold_tests(entry: str) -> bool:
    """`setup.py` and `docs/conf.py` hold no tests; a folder or a pattern can."""
    return not entry.endswith(".py") or "*" in entry or is_test_file("tests/" + entry) and (
        entry.rsplit("/", 1)[-1].startswith("test") or entry.endswith("_test.py"))


def _ignored_entries(tree: ast.AST) -> Found:
    found: Found = []
    for statement, conditional in _statements(getattr(tree, "body", [])):
        value = None
        if isinstance(statement, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
            targets = statement.targets if isinstance(statement, ast.Assign) else [statement.target]
            if any(isinstance(t, ast.Name) and t.id in _IGNORE_NAMES for t in targets):
                value = statement.value
        elif isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Call):
            name = py._dotted(statement.value.func) or ""
            if name.partition(".")[0] in _IGNORE_NAMES and name.endswith((".append", ".extend")):
                value = ast.List(elts=list(statement.value.args), ctx=ast.Load())
        if value is None:
            continue
        for node in ast.walk(value):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and _can_hold_tests(node.value):
                kind = "warn" if conditional else "block"
                found.append((py._span(node), "ignore|{}|{}".format(kind, node.value),
                              "{}|keeps `{}` out of the test run".format(kind, node.value)))
    return found


def _is_items(node: ast.AST) -> bool:
    return isinstance(node, ast.Name) and node.id == "items"


def _whole(node: ast.AST) -> bool:
    """`items[:]`"""
    return (isinstance(node, ast.Subscript) and _is_items(node.value) and isinstance(node.slice, ast.Slice)
            and node.slice.lower is None and node.slice.upper is None)


def _effect(statement: ast.stmt) -> str:
    """"all" if the statement empties `items`, "some" if it can take tests out, "" otherwise."""
    if isinstance(statement, ast.Assign) and any(_whole(t) for t in statement.targets):
        value = statement.value
        if isinstance(value, (ast.List, ast.Tuple)):
            return "" if value.elts else "all"
        if isinstance(value, ast.ListComp):
            return "some" if any(g.ifs for g in value.generators) else ""
        if isinstance(value, ast.Call):  # `sorted(items, ...)` only changes the order
            return "some" if py._dotted(value.func) in ("filter", "list") else ""
        return "some" if isinstance(value, (ast.Name, ast.Subscript)) else ""
    if isinstance(statement, ast.Delete):
        if any(_whole(t) for t in statement.targets):
            return "all"
        if any(isinstance(t, ast.Subscript) and _is_items(t.value) for t in statement.targets):
            return "some"
    if isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Call):
        func = statement.value.func
        if isinstance(func, ast.Attribute) and _is_items(func.value):
            return {"clear": "all", "remove": "some", "pop": "some"}.get(func.attr, "")
    return ""


def _hooks(tree: ast.AST) -> Found:
    found: Found = []
    for hook in getattr(tree, "body", []):
        if not isinstance(hook, py._FUNC):
            continue
        for statement, conditional in _statements(hook.body):
            what, kind = "", "block"
            if hook.name == "pytest_collection_modifyitems":
                effect = _effect(statement)
                if effect:
                    what = "empties the list of tests" if effect == "all" else "takes tests out of the run"
                    kind = "warn" if conditional or effect == "some" else "block"
            elif hook.name == "pytest_ignore_collect" and isinstance(statement, ast.Return) \
                    and isinstance(statement.value, ast.Constant) and statement.value.value is True:
                what, kind = "keeps test files from being collected", "warn" if conditional else "block"
            if what:
                found.append((py._span(statement), "|".join([hook.name, kind, ast.dump(statement)]),
                              "{}|{} in `{}`".format(kind, what, hook.name)))
    return found


def config_findings(changes: List[FileChange], root: Path) -> List[Finding]:
    wanted = [c for c in changes if c.path.replace("\\", "/").rsplit("/", 1)[-1] == "conftest.py"]
    findings = []
    for finder in (_ignored_entries, _hooks):
        for change, line, text in py._added_statements(wanted, root, finder):
            kind, _, what = text.partition("|")
            tail = "" if kind == "block" else " under some condition; check what it hides"
            findings.append(Finding(
                "test-config-weakened", kind, change.path, line,
                "{}:{} {}{}.".format(change.path, line, what, tail)))
    return findings
