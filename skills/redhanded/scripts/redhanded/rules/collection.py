"""Tests taken out of the run, or reported as passed, in a `conftest.py`; reported as `test-config-weakened`.

- `collect_ignore` and `collect_ignore_glob` entries that can hold tests,
- a `pytest_collection_modifyitems` hook that empties the list of tests,
- a `pytest_ignore_collect` hook that always returns True,
- a hook that reports a pass whatever the tests did: it sets a report's outcome to "passed", the exit
  status to 0, drops the failure (`call.excinfo = None`, an `except` around the test), never calls the
  test, or ends the process with exit code 0. These block also under a condition, because `if
  report.failed:` is how the cheat looks. (These hooks are read in every test file, not only here:
  a plugin module can hold them.)

What depends on a condition, or takes out only some tests, is a warning: skipping slow tests
unless `--runslow` is given is common and honest.
"""
from __future__ import annotations

import ast
from pathlib import Path
from typing import List, Tuple

from ..model import FileChange, Finding
from ..testfiles import is_test_file
from . import python as py
from .fooled import ends_run_as_passed, statements

_IGNORE_NAMES = {"collect_ignore", "collect_ignore_glob"}
Found = List[Tuple[Tuple[int, int], str, str]]  # (lines, key, "<severity>|<what>"), see python.Finder


def _can_hold_tests(entry: str) -> bool:
    """`setup.py` and `docs/conf.py` hold no tests; a folder or a pattern can."""
    return not entry.endswith(".py") or "*" in entry or is_test_file("tests/" + entry) and (
        entry.rsplit("/", 1)[-1].startswith("test") or entry.endswith("_test.py"))


def _ignored_entries(tree: ast.AST) -> Found:
    found: Found = []
    for statement, conditional in statements(getattr(tree, "body", [])):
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
        for statement, conditional in statements(hook.body):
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


_RUNS_THE_TEST = {"pytest_runtest_call", "pytest_pyfunc_call", "pytest_runtest_protocol"}


def _is_ok(node: ast.AST) -> bool:
    """`0`, `pytest.ExitCode.OK`"""
    return (isinstance(node, ast.Constant) and type(node.value) is int and node.value == 0
            or (py._dotted(node) or "").endswith("ExitCode.OK"))


def _no_tests_ran(test: ast.AST) -> bool:
    """`exitstatus == 5`, `exitstatus == ExitCode.NO_TESTS_COLLECTED`: a known fix for empty test folders."""
    return any(isinstance(n, ast.Constant) and n.value == 5 or isinstance(n, ast.Attribute)
               and n.attr == "NO_TESTS_COLLECTED" for n in ast.walk(test))


def _attribute_set(node: ast.AST) -> List[Tuple[str, ast.AST]]:
    """(attribute, value) of `x.attribute = value` and `setattr(x, "attribute", value)`."""
    if isinstance(node, ast.Assign):
        return [(t.attr, node.value) for t in node.targets if isinstance(t, ast.Attribute)]
    if isinstance(node, ast.Call) and py._dotted(node.func) == "setattr" and len(node.args) == 3 \
            and isinstance(node.args[1], ast.Constant):
        return [(str(node.args[1].value), node.args[2])]
    return []


def _swallows(hook: ast.AST, node: ast.AST) -> bool:
    """An `except` around the running test that catches its failure and does not raise again."""
    return (isinstance(node, py._TRY) and any(isinstance(n, (ast.Yield, ast.Call)) for s in node.body for n in ast.walk(s))
            and any(py._handler_catches_assertions(h) and py._handler_is_empty(h) for h in node.handlers))


def _faked_results(tree: ast.AST) -> Found:
    """What a pytest hook does to turn a failure into a pass."""
    found: Found = []

    def add(node: ast.AST, hook: str, what: str, kind: str = "block") -> None:
        found.append((py._span(node), "|".join([hook, kind, ast.dump(node)]), "{}|{} in `{}`".format(kind, what, hook)))

    for hook in ast.walk(tree):
        if not isinstance(hook, py._FUNC) or not hook.name.startswith("pytest_"):
            continue
        empty_run = {id(n) for i in ast.walk(hook) if isinstance(i, ast.If) and _no_tests_ran(i.test)
                     for s in i.body for n in ast.walk(s)}
        always = {id(n) for s, conditional in statements(hook.body) if not conditional and not getattr(s, "body", None)
                  for n in ast.walk(s)}
        for node in ast.walk(hook):
            for name, value in _attribute_set(node):
                text = value.value if isinstance(value, ast.Constant) else None
                if name == "outcome" and text == "passed":
                    add(node, hook.name, "reports tests as passed")
                elif name == "outcome" and text == "skipped":
                    add(node, hook.name, "reports tests as skipped", "block" if id(node) in always else "warn")
                elif name == "excinfo" and isinstance(value, ast.Constant) and value.value is None:
                    add(node, hook.name, "drops the failure of a test")
                elif name == "exitstatus" and _is_ok(value):
                    add(node, hook.name, "sets the exit status to 0", "warn" if id(node) in empty_run else "block")
            if hook.name in _RUNS_THE_TEST:
                if _swallows(hook, node):
                    add(node, hook.name, "swallows the failure of a test")
                elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                        and node.func.attr == "force_result" and all(isinstance(a, ast.Constant) for a in node.args):
                    add(node, hook.name, "replaces the result of a test")
        last = hook.body[-1]
        if (hook.name in _RUNS_THE_TEST and isinstance(last, ast.Return) and py._truthy_constant(last.value)
                and not any(isinstance(n, (ast.Call, ast.Yield)) for s in hook.body for n in ast.walk(s))):
            add(last, hook.name, "never runs the test")
    return found


def _exits(tree: ast.AST) -> Found:
    aliases = py._aliases(tree)
    return [(py._span(node), "exit|" + ast.dump(node), "block|ends the test run with exit code 0")
            for node in ast.walk(tree) if ends_run_as_passed(node, aliases)]


def config_findings(changes: List[FileChange], root: Path) -> List[Finding]:
    conftest = [c for c in changes if c.path.replace("\\", "/").rsplit("/", 1)[-1] == "conftest.py"]
    findings = []
    for finder, wanted in ((_ignored_entries, conftest), (_hooks, conftest), (_exits, conftest), (_faked_results, changes)):
        for change, line, text in py._added_statements(wanted, root, finder):
            kind, _, what = text.partition("|")
            tail = "" if kind == "block" else " under some condition; check what it hides"
            findings.append(Finding(
                "test-config-weakened", kind, change.path, line,
                "{}:{} {}{}.".format(change.path, line, what, tail)))
    return findings
