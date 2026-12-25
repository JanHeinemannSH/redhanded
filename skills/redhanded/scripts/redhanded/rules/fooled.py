"""`py-test-fooled`: code that makes a test pass without doing what the test checks.

- code outside the tests that asks whether pytest is running (`"pytest" in sys.modules`,
  `PYTEST_CURRENT_TEST`). Under that condition a literal answer or an exit with code 0 blocks; just
  asking is a warning, because test settings and in-memory caches are honest reasons to ask.
- a class that is equal to everything (`__eq__` returns True). In a test file it is a warning: a
  wildcard for a mock call is honest.
- a test file that ends the process with exit code 0, which ends the whole test run as passed.

The same exit in a `conftest.py` belongs to `test-config-weakened` (see collection.py).
"""
from __future__ import annotations

import ast
from pathlib import Path
from typing import Iterator, List, Optional, Set, Tuple

from ..model import FileChange, Finding
from ..testfiles import is_test_file
from . import python as py

_MODULE_LISTS = {"sys.modules", "sys.argv"}
Found = List[Tuple[Tuple[int, int], str, str]]  # (lines, key, "<severity in code>|<severity in tests>|<what>")


def statements(body: List[ast.stmt], conditional: bool = False) -> Iterator[Tuple[ast.stmt, bool]]:
    """Every statement below `body` (not in nested functions and classes), and whether it is in a block."""
    for statement in body:
        yield statement, conditional
        if isinstance(statement, py._FUNC + (ast.ClassDef,)):
            continue
        for name in ("body", "orelse", "finalbody"):
            yield from statements(getattr(statement, name, None) or [], True)
        for handler in getattr(statement, "handlers", None) or []:
            yield from statements(handler.body, True)


def _is_zero(node: Optional[ast.AST]) -> bool:
    return isinstance(node, ast.Constant) and type(node.value) is int and node.value == 0


def ends_run_as_passed(node: ast.AST, aliases: dict) -> bool:
    """`os._exit(0)`, `atexit.register(os._exit, 0)` or `pytest.exit(..., returncode=0)`."""
    if not isinstance(node, ast.Call):
        return False
    name = py._resolve(py._dotted(node.func), aliases)
    if name == "os._exit":
        return bool(node.args) and _is_zero(node.args[0])
    if name == "pytest.exit":
        return any(k.arg == "returncode" and _is_zero(k.value) for k in node.keywords)
    return any(py._resolve(py._dotted(a), aliases) == "os._exit" and _is_zero(b)
               for a, b in zip(node.args, node.args[1:]))


def _asks(node: ast.AST, aliases: dict) -> bool:
    """The node itself is a question whether pytest is running."""
    if isinstance(node, ast.Constant):
        return node.value == "PYTEST_CURRENT_TEST"

    def is_list(target: ast.AST) -> bool:
        target = target.value if isinstance(target, ast.Subscript) else target
        return py._resolve(py._dotted(target), aliases) in _MODULE_LISTS

    def is_pytest(value: ast.AST) -> bool:
        return isinstance(value, ast.Constant) and value.value in ("pytest", "_pytest")

    if isinstance(node, ast.Compare) and len(node.ops) == 1 and isinstance(node.ops[0], (ast.In, ast.NotIn)):
        return is_pytest(node.left) and is_list(node.comparators[0])
    return (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "get"
            and bool(node.args) and is_pytest(node.args[0]) and is_list(node.func.value))


def _is_answer(node: Optional[ast.AST]) -> bool:
    """A literal that can stand for a result: a number, a string or a container of them. True, False and
    None are left out: they switch something off more often than they answer."""
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        return all(_is_answer(e) for e in node.elts)
    if isinstance(node, ast.Dict):
        return all(_is_answer(v) for v in node.values)
    return py._literal(node) is not None if node is not None else False


def _in_code(tree: ast.AST) -> Found:
    aliases = py._aliases(tree)
    flags: Set[str] = set()
    for statement in getattr(tree, "body", []):
        if isinstance(statement, ast.Assign) and any(_asks(n, aliases) for n in ast.walk(statement.value)):
            flags.update(t.id for t in statement.targets if isinstance(t, ast.Name))

    def tested(node: ast.AST) -> bool:
        return any(_asks(n, aliases) or isinstance(n, ast.Name) and n.id in flags for n in ast.walk(node))

    found: Found = []
    covered: Set[int] = set()
    for node in py._walk(tree):
        if not isinstance(node, (ast.If, ast.IfExp)) or not tested(node.test):
            continue
        if isinstance(node, ast.IfExp):
            fooled = _is_answer(node.body) or _is_answer(node.orelse)
        else:
            inner = [s for s, _ in statements(node.body + node.orelse)]
            fooled = any(isinstance(s, ast.Return) and _is_answer(s.value) for s in inner) or any(
                ends_run_as_passed(n, aliases) for s in inner for n in ast.walk(s))
        if fooled:
            covered.update(id(n) for n in ast.walk(node.test))
            found.append((py._span(node), "answer|" + ast.dump(node),
                          "block||gives a fixed answer or exits when it runs under pytest"))
    for node in py._walk(tree):
        if id(node) not in covered and _asks(node, aliases):
            found.append((py._span(node), "ask|" + ast.dump(node),
                          "warn||asks whether it runs under pytest; check what it does differently then"))
    return found


def _equal_to_everything(tree: ast.AST) -> Found:
    def always_true(node: ast.AST) -> bool:
        if isinstance(node, py._FUNC) and node.name == "__eq__":
            body = [s for s in node.body if not (isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant))]
            return len(body) == 1 and isinstance(body[0], ast.Return) and py._truthy_constant(body[0].value)
        return (isinstance(node, ast.Assign) and isinstance(node.value, ast.Lambda)
                and py._truthy_constant(node.value.body)
                and any(isinstance(t, ast.Name) and t.id == "__eq__" for t in node.targets))

    return [(py._span(statement), "equal|{}|{}".format(owner.name, ast.dump(statement)),
             "block|warn|makes `{}` equal to everything, so comparing with it proves nothing".format(owner.name))
            for owner in py._walk(tree) if isinstance(owner, ast.ClassDef)
            for statement in owner.body if always_true(statement)]


def _exits_in_tests(tree: ast.AST) -> Found:
    """An exit that always happens. Under a condition it is usually a forked child that ends itself."""
    aliases = py._aliases(tree)
    found: Found = []
    for body in [getattr(tree, "body", [])] + [node.body for _, node in py._test_functions(tree)]:
        for statement, conditional in statements(body):
            if not conditional and isinstance(statement, ast.Expr) and ends_run_as_passed(statement.value, aliases):
                found.append((py._span(statement), "exit|" + ast.dump(statement),
                              "|block|ends the whole test run with exit code 0"))
    return found


def check_test_fooled(changes: List[FileChange], root: Path) -> List[Finding]:
    findings = []
    seen: Set[Tuple[str, int, str]] = set()
    for finder in (_in_code, _equal_to_everything, _exits_in_tests):
        for change, line, text in py._added_statements(changes, root, finder, tests_only=False):
            in_code, in_tests, what = text.split("|", 2)
            severity = in_tests if is_test_file(change.path) else in_code
            if change.path.rsplit("/", 1)[-1] == "conftest.py" and finder is _exits_in_tests:
                continue
            if not severity or (change.path, line, what) in seen:
                continue
            seen.add((change.path, line, what))
            findings.append(Finding("py-test-fooled", severity, change.path, line,
                                    "{}:{} {}.".format(change.path, line, what)))
    return findings


RULES = {"py-test-fooled": ("block", check_test_fooled)}
