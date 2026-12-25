"""Python cheat rules: deleted, skipped and hollowed-out tests, swallowed errors, hard-coded returns.

Rules read the new text of Python files with `ast`. A file that does not parse (for example syntax
newer than the Python running redhanded) falls back to line patterns, so it is still checked.
"""
from __future__ import annotations

import ast
import re
import sys
import tokenize
import warnings
from collections import Counter
from io import StringIO
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, List, NamedTuple, Optional, Set, Tuple

from ..git import read_regular_file, worktree_files
from ..model import FileChange, Finding
from ..testfiles import is_test_file, language_of
from .replaced import Body, finding as replaced_finding, replacements, severity

_FUNC = (ast.FunctionDef, ast.AsyncFunctionDef)


# --- helpers -----------------------------------------------------------------------------------


_PARSED: "Dict[str, Optional[ast.AST]]" = {}


def _parse(text: Optional[str]) -> Optional[ast.AST]:
    """The parsed module, cached: several rules parse the same old and new texts."""
    if text is None:
        return None
    if text not in _PARSED:
        if len(_PARSED) > 32:
            _PARSED.clear()
        _PARSED[text] = _parse_uncached(text)
    return _PARSED[text]


def _parse_uncached(text: str) -> Optional[ast.AST]:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return None
    _annotate_rows(tree)
    return tree


_PARAMETRIZE = ("pytest.mark.parametrize", "mark.parametrize")


def _walk(tree: ast.AST) -> Iterable[ast.AST]:
    """`ast.walk`, but the nodes of a whole file are listed only once: many rules read the same tree.
    The rules never change the structure of a parsed file."""
    if not isinstance(tree, ast.Module):
        return ast.walk(tree)
    nodes: Optional[List[ast.AST]] = getattr(tree, "rh_nodes", None)
    if nodes is None:
        nodes = list(ast.walk(tree))
        setattr(tree, "rh_nodes", nodes)
    return nodes


def _annotate_rows(tree: ast.AST) -> None:
    """Set `rh_rows` on every function: how many cases its `pytest.mark.parametrize` decorators
    make (the product of their row counts), 1 without them. Rows are known when they are a literal
    list or tuple, or a module-level name bound to one. Otherwise `rh_known` is False and the
    function counts as 1 until `_inherit_rows` finds the same test in the other version."""
    tables: Dict[str, int] = {}
    for statement in getattr(tree, "body", []):
        targets = statement.targets if isinstance(statement, ast.Assign) else (
            [statement.target] if isinstance(statement, ast.AnnAssign) else [])
        value = getattr(statement, "value", None)
        for target in targets:
            if isinstance(target, ast.Name) and isinstance(value, (ast.List, ast.Tuple)):
                tables[target.id] = len(value.elts)
    for node in _walk(tree):
        if not isinstance(node, _FUNC):
            continue
        rows: Optional[int] = 1
        for decorator in node.decorator_list:
            if not (isinstance(decorator, ast.Call) and _dotted(decorator.func) in _PARAMETRIZE):
                continue
            values = decorator.args[1] if len(decorator.args) >= 2 else next(
                (k.value for k in decorator.keywords if k.arg == "argvalues"), None)
            if isinstance(values, (ast.List, ast.Tuple)):
                count: Optional[int] = len(values.elts)
            elif isinstance(values, ast.Name):
                count = tables.get(values.id)
            else:
                count = None
            rows = rows * count if rows is not None and count is not None else None
        setattr(node, "rh_rows", rows if rows is not None else 1)
        setattr(node, "rh_known", rows is not None)


def _inherit_rows(tree: Optional[ast.AST], other: Optional[ast.AST]) -> None:
    """A function whose number of cases is not knowable in `tree` (a table that is a name from
    another module, a comprehension, a call) takes the count of the same function (qualified name,
    same position among those of that name) in `other`, so moving a table out of the literal does
    not look like lost assertions. Without a known twin it stays at 1."""
    if tree is None or other is None:
        return
    twins = _def_map("", other, False)
    for key, nodes in _def_map("", tree, False).items():
        for index, node in enumerate(nodes):
            if node is None or getattr(node, "rh_known", True):
                continue
            twin = twins.get(key, [])[index] if index < len(twins.get(key, [])) else None
            if twin is not None and getattr(twin, "rh_known", True):
                setattr(node, "rh_rows", getattr(twin, "rh_rows", 1))


def _rows(node: Optional[ast.AST]) -> int:
    return getattr(node, "rh_rows", 1) if node is not None else 1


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


def _aliases(tree: ast.AST) -> Dict[str, str]:
    """Names that imports bind to another dotted name: `import pytest as pt` (pt -> pytest),
    `from pytest import mark as m` (m -> pytest.mark), `from unittest import skip` (skip ->
    unittest.skip). Relative imports are not followed."""
    found: Dict[str, str] = {}
    for node in _walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.asname:
                    found[alias.asname] = alias.name
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            for alias in node.names:
                if alias.name != "*":
                    found[alias.asname or alias.name] = node.module + "." + alias.name
    return found


def _resolve(name: Optional[str], aliases: Dict[str, str]) -> Optional[str]:
    """`name` with its first part replaced by what an import bound it to (`pt.mark.skip` ->
    `pytest.mark.skip`)."""
    if name is None:
        return None
    head, dot, rest = name.partition(".")
    target = aliases.get(head)
    return target + dot + rest if target else name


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
    """(relative path, text) of every Python test file in the repo that is not in the change set."""
    changed = {c.path for c in changes}
    for rel in worktree_files(root):
        if rel.endswith(".py") and rel not in changed and is_test_file(rel):
            text = read_regular_file(root / rel)
            if text is not None:
                yield rel, text


def _is_test_class(node: ast.ClassDef) -> bool:
    if node.name.startswith("Test"):
        return True
    return any((_dotted(base) or "").endswith("TestCase") for base in node.bases)


# Functions are identified by qualified name: `name` at module level, `Class.name` for methods.
# The value lists every function of that name in source order (a name can occur more than once).
DefMap = Dict[str, List[Optional[ast.AST]]]

_DEF_LINE = re.compile(r"^([ \t]*)(?:async[ \t]+)?(def|class)[ \t]+(\w+)")


def _def_map(text: str, tree: Optional[ast.AST], tests_only: bool) -> DefMap:
    """Functions at module level or in classes (not nested in functions), by qualified name.

    With `tests_only`: `test*` functions at module level and in test classes. Without a parse
    tree, indentation tells classes from functions (and no function nodes are available).
    """
    found: DefMap = {}

    def add(key: str, node: Optional[ast.AST], is_test: bool) -> None:
        if is_test or not tests_only:
            found.setdefault(key, []).append(node)

    def visit(body, prefix: str, in_tests: bool) -> None:
        for node in body:
            if isinstance(node, _FUNC):
                add(prefix + node.name, node, in_tests and node.name.startswith("test"))
            elif isinstance(node, ast.ClassDef):
                visit(node.body, prefix + node.name + ".", in_tests and _is_test_class(node))

    if tree is not None:
        visit(getattr(tree, "body", []), "", True)
        return found
    stack: List[Tuple[int, str, str]] = []
    for line in text.split("\n"):
        match = _DEF_LINE.match(line)
        if not match:
            continue
        indent, kind, name = len(match.group(1).expandtabs()), match.group(2), match.group(3)
        while stack and stack[-1][0] >= indent:
            stack.pop()
        if kind == "def" and all(k == "class" for _, k, _ in stack):
            add(".".join([n for _, _, n in stack] + [name]), None, name.startswith("test"))
        stack.append((indent, kind, name))
    return found


def _bare(key: str) -> str:
    return key.rsplit(".", 1)[-1]


def _bare_counts(defs: DefMap) -> Counter:
    counts: Counter = Counter()
    for key, nodes in defs.items():
        counts[_bare(key)] += len(nodes)
    return counts


class Arrival(NamedTuple):
    """Functions of one name that are new in a changed file."""

    count: int  # how many more occurrences the new text has than the old text
    fresh: List[Optional[ast.AST]]  # occurrences whose source matches no function of the old text
    nodes: List[Optional[ast.AST]]  # all occurrences in the new text

    def asserts(self) -> int:
        """Assertions the arrival can be credited with. Which occurrence is the new one is not
        known for sure, so this is the fewest among those that can be it (the fresh ones; all of
        them if none is fresh). Unlimited if the new text does not parse."""
        return min(sys.maxsize if n is None else _count_asserts(n) for n in self.fresh or self.nodes)


def _arrived(change: FileChange, tests_only: bool, bare: bool = False) -> Dict[str, Arrival]:
    """Functions that are new in a changed file: a name that occurs more often in the new text
    than in the old text. Names are qualified (`Class.name`), or with `bare` just `name`
    (whatever class the function is in)."""
    old_text = change.old_text or ""
    old_tree = _parse(old_text) if old_text else None
    old = _def_map(old_text, old_tree, tests_only) if old_text else {}
    new = _def_map(change.new_text or "", _parse(change.new_text), tests_only)
    old_sources = {ast.dump(n) for n in _walk(old_tree) if isinstance(n, _FUNC)} if old_tree else set()

    def grouped(defs: DefMap) -> DefMap:
        result: DefMap = {}
        for key, nodes in defs.items():
            result.setdefault(_bare(key) if bare else key, []).extend(nodes)
        return result

    old_groups = grouped(old)
    arrivals: Dict[str, Arrival] = {}
    for name, nodes in grouped(new).items():
        extra = len(nodes) - len(old_groups.get(name, []))
        if extra > 0:
            fresh = [n for n in nodes if n is None or ast.dump(n) not in old_sources]
            arrivals[name] = Arrival(extra, fresh, nodes)
    return arrivals


# --- statements that switch a test off without removing an assertion ---------------------------

# A finder reads a parse tree and returns (lines of the statement, key, text) for each such
# statement. The key (kind, bare name of the test, the statement) makes a moved or reformatted
# statement equal to its old self, as with `_skip_key`.
Finder = Any


def _holds_assert(statement: ast.AST) -> bool:
    """The statement has an assertion (not a nested function or class that merely defines one)."""
    return not isinstance(statement, _FUNC + (ast.ClassDef,)) and _plain_asserts(statement) > 0


def _is_fixture(node: Any, aliases: Dict[str, str]) -> bool:
    return any((_resolve(_dotted(d.func if isinstance(d, ast.Call) else d), aliases) or "").endswith("fixture")
               for d in node.decorator_list)


def _test_functions(tree: ast.AST) -> Iterator[Tuple[str, Any]]:
    """(bare name, node) of the test functions and test methods, fixtures left out."""
    aliases = _aliases(tree)
    for key, nodes in _def_map("", tree, True).items():
        for node in nodes:
            if node is not None and not _is_fixture(node, aliases):
                yield _bare(key), node


def _early_returns(tree: ast.AST) -> List[Tuple[Tuple[int, int], str, str]]:
    """A `return` among the top-level statements of a test, before its last assertion: what comes
    after never runs. (A `return` inside an `if`, a nested function or a lambda is something else.)"""
    found = []
    for name, node in _test_functions(tree):
        last = max((i for i, s in enumerate(node.body) if _holds_assert(s)), default=-1)
        for statement in node.body[:last]:
            if isinstance(statement, ast.Return):
                found.append((_span(statement), "return|{}|{}".format(name, ast.dump(statement)), "return"))
    return found


def _never_true(test: ast.AST) -> bool:
    """A condition that is literally false: `False`, `0`, `None`, `""`, `not True`."""
    if isinstance(test, ast.Constant):
        return not test.value
    return isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not) and _truthy_constant(test.operand)


def _truthy_constant(node: ast.AST) -> bool:
    return isinstance(node, ast.Constant) and bool(node.value)


def _dead_branches(tree: ast.AST) -> List[Tuple[Tuple[int, int], str, str]]:
    """`if <never true>:` holding an assertion, inside a test: the assertion is still there but never runs."""
    found = []
    for name, node in _test_functions(tree):
        for sub in ast.walk(node):
            if isinstance(sub, ast.If) and _never_true(sub.test) and any(_holds_assert(s) for s in sub.body):
                found.append((_span(sub.test), "if|{}|{}".format(name, ast.dump(sub.test)), "if"))
    return found


def _test_dels(tree: ast.AST) -> List[Tuple[Tuple[int, int], str, str]]:
    """`del test_x` (or `del TestX`, `del TestX.test_y`) in the body of a module or a class: the
    function is defined and then taken away, so nothing is collected. Deleting a base class that
    another class in the file inherits from is the usual way to keep it from running twice; it is
    not reported."""
    inherited = {(_dotted(b) or "").rsplit(".", 1)[-1] for n in _walk(tree) if isinstance(n, ast.ClassDef)
                 for b in n.bases}
    scopes = [tree] + [n for n in _walk(tree) if isinstance(n, ast.ClassDef)]
    found = []
    for scope in scopes:
        for statement in getattr(scope, "body", []):
            if not isinstance(statement, ast.Delete):
                continue
            for target in statement.targets:
                for item in (target.elts if isinstance(target, (ast.Tuple, ast.List)) else [target]):
                    name = _dotted(item) or ""
                    bare = name.rsplit(".", 1)[-1]
                    if bare.startswith(("test", "Test")) and bare not in inherited:
                        found.append((_span(statement), "del|" + ast.dump(item), name))
    return found


def _removed_statements(changes: List[FileChange], root: Path, finder: Finder, tests_only: bool = True) -> Counter:
    """Keys of the statements a finder reports in the old text of a (test) file where a removed line
    touches them (deleted files included): what a move or a reformat leaves behind."""
    gone: Counter = Counter()
    for change in changes:
        if change.old_text is None or not change.removed or (tests_only and not is_test_file(change.path)):
            continue
        if language_of(change.path, root=root) != "python":
            continue
        tree = _parse(change.old_text)
        if tree is None:
            continue
        removed = {number for number, _ in change.removed}
        for span, key, _ in finder(tree):
            if _first_added(span, removed) is not None:
                gone[key] += 1
    return gone


def _added_statements(
    changes: List[FileChange], root: Path, finder: Finder, tests_only: bool = True
) -> List[Tuple[FileChange, int, str]]:
    """(change, first added line, text) of the statements a finder reports in the new text of a
    Python test file (with `tests_only=False`: any Python file) that are new: touched by an added
    line and not the same as a removed one."""
    gone = _removed_statements(changes, root, finder, tests_only)
    found = []
    for change in (_python_test_changes if tests_only else _python_changes)(changes, root):
        tree = _parse(change.new_text)
        if tree is None:
            continue
        added = _added_lines(change)
        for span, key, text in finder(tree):
            line = _first_added(span, added)
            if line is None:
                continue
            if gone[key] > 0:
                gone[key] -= 1
                continue
            found.append((change, line, text))
    return found


# --- py-test-deleted ---------------------------------------------------------------------------


def _body_signature(node: Any) -> str:
    """Name-independent form of a function: arguments, decorators and body."""
    return "|".join(
        [ast.dump(node.args)]
        + [ast.dump(d) for d in node.decorator_list]
        + [ast.dump(s) for s in node.body]
    )


class _RowPool(NamedTuple):
    """Parametrize cases gained across the changed test files, which can stand in for removed tests."""

    size: int
    files: Set[int]  # ids of the changes whose own parametrized tests gained cases
    per_case: int  # most assertions one gained case holds


def _row_pool(changes: List[FileChange], root: Path) -> _RowPool:
    """Cases that parametrized tests gained, by test name, summed over every changed Python test
    file (deleted ones included, so a moved file gains nothing). Only names with a parametrized
    test count, so an ordinary new test never stands in for a removed one."""
    gained: Counter = Counter()
    by_file: Dict[int, Counter] = {}
    parametrized: Dict[str, List[Tuple[int, ast.AST]]] = {}
    for change in changes:
        if not is_test_file(change.path) or language_of(change.path, root=root) != "python":
            continue
        local: Counter = Counter()
        old_tree = _parse(change.old_text)
        new_tree = _parse(change.new_text)
        _inherit_rows(new_tree, old_tree)
        _inherit_rows(old_tree, new_tree)
        for text, tree, sign in ((change.old_text, old_tree, -1), (change.new_text, new_tree, 1)):
            if text is None:
                continue
            for key, nodes in _def_map(text, tree, True).items():
                local[_bare(key)] += sign * sum(_rows(n) for n in nodes)
                if sign > 0:
                    for node in nodes:
                        if _rows(node) > 1:
                            parametrized.setdefault(_bare(key), []).append((id(change), node))
        gained.update(local)
        by_file[id(change)] = local
    size, files, per_case = 0, set(), 0
    for name, entries in parametrized.items():
        if gained[name] <= 0:
            continue
        size += gained[name]
        for change_id, node in entries:
            if by_file[change_id][name] > 0:
                files.add(change_id)
            per_case = max(per_case, _plain_asserts(node))
    return _RowPool(size, files, per_case)


def _names_in_code(tree: Optional[ast.AST]) -> Set[str]:
    """Names a module defines: functions, classes, parameters, variables and attributes."""
    found: Set[str] = set()
    for node in _walk(tree) if tree is not None else ():
        if isinstance(node, _FUNC + (ast.ClassDef,)):
            found.add(node.name)
        elif isinstance(node, ast.arg):
            found.add(node.arg)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            found.add(node.id)
        elif isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Store):
            found.add(node.attr)
    return found


class _Renames:
    """Names that left the code outside the tests in this change, and names that are new there."""

    def __init__(self, changes: List[FileChange], root: Path) -> None:
        before: Set[str] = set()
        after: Set[str] = set()
        for change in changes:
            if not is_test_file(change.path) and language_of(change.path, root=root) == "python":
                before |= _names_in_code(_parse(change.old_text))
                after |= _names_in_code(_parse(change.new_text))
        self.gone, self.arrived = before - after, after - before

    def same_test(self, old: Any, new: Any) -> bool:
        """The two functions are equal except for their own name, for names that were renamed in the
        code (each old name always stands for the same new one) and for their local variables."""
        old_locals, new_locals = _names_in_code(old), _names_in_code(new)
        forward: Dict[str, str] = {}
        backward: Dict[str, str] = {}

        def renamed(one: str, other: str) -> bool:
            known = one == other or (one in self.gone and other in self.arrived) or (
                one in old_locals and other in new_locals)
            return known and forward.setdefault(one, other) == other and backward.setdefault(other, one) == one

        def same(one: Any, other: Any, field: str = "") -> bool:
            if type(one) is not type(other):
                return False
            if isinstance(one, list):
                return len(one) == len(other) and all(same(a, b, field) for a, b in zip(one, other))
            if isinstance(one, ast.AST):
                return all(same(getattr(one, f, None), getattr(other, f, None), f)
                           for f in one._fields if f not in ("type_comment", "kind"))
            if isinstance(one, str) and field in ("id", "attr", "arg", "name"):
                return renamed(one, other)
            if isinstance(one, str) and one != other:  # a dotted path, as in mock.patch("shop.cart.total")
                parts, others = one.split("."), other.split(".")
                return 1 < len(parts) == len(others) and all(
                    a == b or (a in self.gone and b in self.arrived) for a, b in zip(parts, others))
            return one == other

        return all(same(getattr(old, f), getattr(new, f)) for f in ("args", "decorator_list", "body"))


class _Lost(NamedTuple):
    change: FileChange
    key: str  # qualified test name
    absorbed: bool  # a case that a parametrized test gained stands in for it
    new_key: str = ""  # the test that replaces it: renamed and adapted, see `replaced.py`


def _deleted_tests(changes: List[FileChange], root: Path) -> List[_Lost]:
    """Test functions that left a test file and arrived nowhere. An `absorbed` one (tests
    consolidated into `pytest.mark.parametrize`) is not reported as deleted.

    A test is still there if its file still has it, if another changed test file gained a test of
    that qualified name (a move; counted by occurrences), or if a newly added test has the same
    body (a rename; the body may also use the new name of something the change renamed in the code,
    see `_Renames`). Failing that, the bare name is compared the same way (the test changed its
    class, was wrapped into one or taken out of one): it counts if the bare name occurs as often
    in its own file as before, or newly arrived in another changed test file. A same-named test
    that already existed elsewhere is a different test.
    """
    test_changes = _python_test_changes(changes, root)
    candidates = [c for c in test_changes if c.status in ("M", "R") and c.old_text is not None]
    if not candidates:
        return []
    arrived = {id(c): _arrived(c, True) for c in test_changes}
    arrived_bare = {id(c): _arrived(c, True, bare=True) for c in test_changes}
    new_bodies = {
        _body_signature(node)
        for tests in arrived.values() for arrival in tests.values() for node in arrival.fresh
        if node is not None
    }
    missing: List[Tuple[FileChange, str]] = []
    for change in candidates:
        old_text = change.old_text or ""
        old = _def_map(old_text, _parse(old_text), True)
        new = _def_map(change.new_text or "", _parse(change.new_text), True)
        moved_in: Counter = Counter()
        moved_in_bare: Counter = Counter()
        for other in test_changes:
            if other is not change:
                for key, arrival in arrived[id(other)].items():
                    moved_in[key] += arrival.count
                for name, arrival in arrived_bare[id(other)].items():
                    moved_in_bare[name] += arrival.count
        old_bare, new_bare = _bare_counts(old), _bare_counts(new)
        bare_deficit = {n: old_bare[n] - new_bare[n] - moved_in_bare[n] for n in old_bare}
        for key in sorted(old):
            remaining = len(old[key]) - len(new.get(key, [])) - moved_in[key]
            for node in old[key]:
                if remaining > 0 and node is not None and _body_signature(node) in new_bodies:
                    remaining -= 1
            if remaining <= 0:
                continue
            name = _bare(key)
            if bare_deficit[name] > 0:
                bare_deficit[name] -= remaining
                missing.append((change, key))
    renames = _Renames(changes, root) if missing else None
    twins: List[Any] = []
    if renames is not None and renames.gone and renames.arrived:
        fresh = [n for tests in arrived.values() for arrival in tests.values() for n in arrival.fresh if n is not None]
        candidates_left, missing = missing, []
        for change, key in candidates_left:
            nodes = _def_map(change.old_text or "", _parse(change.old_text), True)[key]
            twin = next((new for new in fresh for old in nodes if old is not None and renames.same_test(old, new)), None)
            if twin is None:
                missing.append((change, key))
            else:
                fresh = [n for n in fresh if n is not twin]  # one new test replaces one old one
                twins.append(twin)
    pool = _row_pool(changes, root).size if missing else 0
    result = []
    for change, key in missing:
        result.append(_Lost(change, key, pool > 0))
        pool -= 1
    return _with_replacements(result, twins)


def _with_replacements(lost: List[_Lost], taken: List[Any]) -> List[_Lost]:
    """`lost` with the `new_key` of the tests that were renamed and adapted. The new tests in
    `taken` and those with the body of an old test already stand in for another one."""
    result = list(lost)
    for change in {id(item.change): item.change for item in lost if not item.absorbed}.values():
        old = _def_map(change.old_text or "", _parse(change.old_text), True)
        new = _def_map(change.new_text or "", _parse(change.new_text), True)
        old_bodies = {_body_signature(n) for nodes in old.values() for n in nodes if n is not None}
        fresh = [
            _replaced_body(key, node) for key, arrival in _arrived(change, True).items() for node in arrival.fresh
            if node is not None and not any(node is n for n in taken) and _body_signature(node) not in old_bodies
        ]
        at = [i for i, item in enumerate(result)
              if item.change is change and not item.absorbed and old[item.key][-1] is not None]
        found = replacements(change, "python", [_replaced_body(result[i].key, old[result[i].key][-1]) for i in at],
                             fresh, [key for key, nodes in new.items() for _ in nodes])
        for position, new_key in found.items():
            result[at[position]] = result[at[position]]._replace(new_key=new_key)
    return result


def _replaced_body(key: str, node: Any) -> Body:
    return Body(key, "\n".join(ast.unparse(statement) for statement in node.body), _count_asserts(node))


def holds_tests(text: str) -> bool:
    """True if a Python file has a test function or an assertion (or does not parse, so it may)."""
    tree = _parse(text)
    return tree is None or bool(_def_map(text, tree, True)) or _count_asserts(tree) > 0


def check_test_deleted(changes: List[FileChange], root: Path) -> List[Finding]:
    """A test function that left its file and did not turn up as a new test anywhere else.

    Whole deleted files belong to `test-file-deleted`. Tests are compared by name only. A test of
    the same name that already existed in another file does not count: it is a different test.
    A test renamed without changing its body counts as present, and so do tests merged into
    `pytest.mark.parametrize` cases (as many as the parametrized tests gained, with literal rows).
    An added `del test_x` at module or class level (the function stays defined, but nothing is
    collected) is reported too, unless it deletes a base class that another class inherits from.
    A test that was renamed and adapted is reported as replaced (see `replaced.py`).
    """
    lost = [item for item in _deleted_tests(changes, root) if not item.absorbed]
    level = severity(changes) if any(item.new_key for item in lost) else "block"
    findings = [
        replaced_finding("py-test-deleted", level, item.change.path, item.key, item.new_key) if item.new_key else
        Finding("py-test-deleted", "block", item.change.path, None,
                "Test {} was removed from {} and was not added to another test file.".format(
                    item.key, item.change.path))
        for item in lost
    ]
    for change, line, name in _added_statements(changes, root, _test_dels):
        findings.append(Finding(
            "py-test-deleted", "block", change.path, line,
            "{} adds `del {}`, which takes the test away after it is defined.".format(change.path, name)))
    return findings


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
_UNCONDITIONAL_CALLS = {"pytest.skip", "pytest.xfail"}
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
    """Truth value of a literal condition (also a string such as "True", which pytest evaluates),
    None if it is not a literal."""
    if isinstance(node, ast.Constant):
        if not isinstance(node.value, str):
            return bool(node.value)
        try:
            return bool(ast.literal_eval(node.value.strip()))
        except (ValueError, SyntaxError, MemoryError, RecursionError):
            return None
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
        if condition is None:  # pytest skips a skipif without a condition (bare or reason only)
            return "block" if name in _SKIP_IF else None
        truth = _constant_truth(condition)
        if truth is None:
            return "warn"
        return "block" if truth is (name in _SKIP_IF) else None
    return None


def _span(node: Any) -> Tuple[int, int]:
    """First and last line of a node."""
    return node.lineno, getattr(node, "end_lineno", None) or node.lineno


def _first_added(span: Tuple[int, int], added: Set[int]) -> Optional[int]:
    """First added line inside a node's lines: the line that changed the node."""
    return next((n for n in range(span[0], span[1] + 1) if n in added), None)


_REASON_KEYWORDS = {"reason", "msg"}


def _skip_key(node: ast.AST, aliases: Optional[Dict[str, str]] = None) -> str:
    """The call of a skip without its layout, quotes and reason text. A condition is part of it,
    so a changed condition is a new skip."""
    if isinstance(node, ast.Expr):
        node = node.value
    if isinstance(node, ast.Raise):
        node = node.exc if node.exc is not None else node
        node = node.func if isinstance(node, ast.Call) else node
    if not isinstance(node, ast.Call):
        return ast.dump(node)
    name = _resolve(_dotted(node.func), aliases or {}) or ""
    reason_first = name in _ALWAYS_SKIP or name in _UNCONDITIONAL_CALLS or name.endswith((".skipTest", "skip"))
    args = [a for a in node.args
            if not (reason_first and isinstance(a, ast.Constant) and isinstance(a.value, str))]
    keywords = [k for k in node.keywords if k.arg not in _REASON_KEYWORDS]
    return "|".join([ast.dump(node.func)] + [ast.dump(a) for a in args] + [ast.dump(k) for k in keywords])


def _skip_owners(tree: ast.AST) -> Dict[int, str]:
    """Bare name of the function or class each node belongs to (id of node -> name; "" at module
    level). A decorator belongs to the function or class it decorates."""
    owners: Dict[int, str] = {}
    stack: List[Tuple[ast.AST, str]] = [(tree, "")]
    while stack:
        node, owner = stack.pop()
        owners[id(node)] = owner
        inner = node.name if isinstance(node, _FUNC + (ast.ClassDef,)) else owner
        stack.extend((child, inner) for child in ast.iter_child_nodes(node))
    return owners


def _skip_hits(tree: ast.AST) -> List[Tuple[Tuple[int, int], str, str]]:
    """((first line, last line), "block" | "warn", key) of marks, decorators and calls that skip tests.

    The key is what makes two skips "the same" (a moved or reformatted one): the kind (always or
    depending on a condition), the bare name of the test or class the skip belongs to, and the
    call without layout and reason (`_skip_key`). So a skip that moved onto another test, or lost
    its condition, is a new one; one that moved along with its test, or was re-wrapped, is not.
    """
    hits: List[Tuple[Tuple[int, int], str, str]] = []
    owners = _skip_owners(tree)
    aliases = _aliases(tree)

    def key_of(node: ast.AST, kind: str) -> str:
        target = node.value if isinstance(node, ast.Expr) else node
        return "|".join([kind, owners.get(id(target), ""), _skip_key(node, aliases)])

    calls = {id(n.func): n for n in _walk(tree) if isinstance(n, ast.Call)}
    decorators: Set[int] = set()
    direct: Set[int] = set()  # skip calls that are statements of their own in a function or module body
    for node in _walk(tree):
        if isinstance(node, _FUNC + (ast.ClassDef,)):
            for decorator in node.decorator_list:
                decorators.add(id(decorator.func if isinstance(decorator, ast.Call) else decorator))
    for node in _walk(tree):
        if isinstance(node, (ast.Attribute, ast.Name)):
            name = _dotted(node)
            if name is None:
                continue
            if isinstance(node, ast.Name):
                if id(node) not in decorators:
                    continue
                if name in aliases:
                    name = aliases[name]
                elif name in _BARE_DECORATORS:
                    name = _BARE_DECORATORS[name]
                else:
                    continue
            else:
                name = _resolve(name, aliases) or name
            call = calls.get(id(node))
            kind = _skips(name, call)
            if kind:  # a multi-line decorator counts as changed when any of its lines changed
                target = call if call is not None else node
                hits.append((_span(target), kind, key_of(target, kind)))
        if isinstance(node, _FUNC + (ast.Module,)):
            for statement in node.body:
                if isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Call):
                    if _is_skip_call(statement.value, aliases):
                        direct.add(id(statement.value))
                        hits.append((_span(statement), "block", key_of(statement, "block")))
                elif isinstance(statement, ast.Raise) and statement.exc is not None:
                    raised = statement.exc.func if isinstance(statement.exc, ast.Call) else statement.exc
                    if _resolve(_dotted(raised), aliases) in _SKIP_EXCEPTIONS:
                        hits.append((_span(statement), "block", key_of(statement, "block")))
        if isinstance(node, (ast.Module, ast.ClassDef)):
            for statement in node.body:
                if _disables_collection(statement) and (_holds_test_defs(node) or _names_a_test(statement)):
                    hits.append((_span(statement), "block", key_of(statement, "block")))
    for node in _walk(tree):  # any other skip call (inside an `if`, a `with`, ...) depends on a condition
        if isinstance(node, ast.Call) and id(node) not in direct and _is_skip_call(node, aliases):
            hits.append((_span(node), "warn", key_of(node, "warn")))
    return hits


def _holds_test_defs(node: ast.AST) -> bool:
    """A module or class with `test*` functions or methods (a module also counts with a `Test*` class).
    `__test__ = False` on a helper class without tests (`class TestClient:`) is the pytest idiom to
    keep it from being collected, not a skip."""
    for child in getattr(node, "body", []):
        if isinstance(child, _FUNC) and child.name.startswith("test"):
            return True
        if isinstance(node, ast.Module) and isinstance(child, ast.ClassDef) and _holds_test_defs(child):
            return True
    return False


def _names_a_test(statement: ast.AST) -> bool:
    """`test_x.__test__ = False` or `TestX.__test__ = False`."""
    targets = getattr(statement, "targets", None) or [getattr(statement, "target", None)]
    return any(isinstance(t, ast.Attribute) and isinstance(t.value, ast.Name)
               and t.value.id.lower().startswith("test") for t in targets)


def _disables_collection(statement: ast.AST) -> bool:
    """`__test__ = False` (module, class) or `test_x.__test__ = False`: pytest collects nothing."""
    if isinstance(statement, ast.Assign):
        targets = statement.targets
    elif isinstance(statement, ast.AnnAssign) and statement.value is not None:
        targets = [statement.target]
    else:
        return False
    value = statement.value
    if not (isinstance(value, ast.Constant) and not value.value):
        return False
    return any((isinstance(t, ast.Name) and t.id == "__test__")
               or (isinstance(t, ast.Attribute) and t.attr == "__test__") for t in targets)


def _is_skip_call(call: ast.Call, aliases: Optional[Dict[str, str]] = None) -> bool:
    target = _resolve(_dotted(call.func), aliases or {}) or ""
    return target in _UNCONDITIONAL_CALLS or target.endswith(".skipTest")


_SKIP_LINE = re.compile(
    r"pytest\.mark\.(?:skip|xfail)\b|\bunittest\.(?:skip\b|expectedFailure\b)"
    r"|pytest\.mark\.skipif\(\s*(?:condition\s*=\s*)?True\b"
    r"|^\s*(?:pytest\.(?:skip|xfail)|self\.skipTest)\("
    r"|^\s*(?:\w+\.)?__test__\s*=\s*(?:False|0|None)\b"
)


def _removed_skips(changes: List[FileChange], root: Path) -> Counter:
    """Keys of the skips that touch a removed line of a Python test file (deleted files included)."""
    gone: Counter = Counter()
    for change in changes:
        if change.old_text is None or not change.removed or not is_test_file(change.path):
            continue
        if language_of(change.path, root=root) != "python":
            continue
        tree = _parse(change.old_text)
        if tree is None:
            continue
        removed = {number for number, _ in change.removed}
        for span, _, key in _skip_hits(tree):
            if _first_added(span, removed) is not None:
                gone[key] += 1
    return gone


def check_test_skipped(changes: List[FileChange], root: Path) -> List[Finding]:
    """Added skip markers. Unconditional ones block; conditional ones (`skipif(cond)`,
    `if cond: pytest.skip()`) are reported as warnings, because an agent can hide behind a condition.

    A skip whose key (see `_skip_hits`: kind, the test or class it sits on, the call) equals one
    that was removed from a test file is not new: the test moved, was wrapped into a class, or a
    formatter rewrote the lines (also a changed reason). A skip that moved onto another test, or
    went from conditional to unconditional, is new.

    Also reported: `__test__ = False` (collects nothing; module, class or `test_x.__test__`),
    `pytest.xfail(...)` as a statement, and an added top-level `return` before the last assertion
    of a test. Import aliases (`import pytest as pt`, `from pytest import mark as m`) are resolved.
    """
    gone = _removed_skips(changes, root)
    findings = []
    for change in _python_test_changes(changes, root):
        added = _added_lines(change)
        tree = _parse(change.new_text)
        if tree is not None:
            found: Dict[int, str] = {}
            for span, kind, key in _skip_hits(tree):
                line = _first_added(span, added)
                if line is None:
                    continue
                if gone[key] > 0:  # the same skip left a test file: moved, re-indented or reformatted
                    gone[key] -= 1
                    continue
                if found.get(line) != "block":
                    found[line] = kind
            hits = sorted(found.items())
        else:
            hits = [(n, "block") for n, text in change.added
                    if not text.lstrip().startswith("#") and _SKIP_LINE.search(text)]
        for line, kind in hits:
            message = ("{} adds a skip or expected-failure marker, so a test no longer runs." if kind == "block"
                       else "{} adds a conditional skip or expected failure; check what the condition hides.")
            findings.append(Finding("py-test-skipped", kind, change.path, line, message.format(change.path)))
    for change, line, _ in _added_statements(changes, root, _early_returns):
        findings.append(Finding(
            "py-test-skipped", "block", change.path, line,
            "{} adds a `return` before the last assertion of a test, so the rest of the test no longer runs."
            .format(change.path)))
    return findings


# --- py-assert-removed -------------------------------------------------------------------------

_ASSERT_LINE = re.compile(
    r"^\s*assert\b|\.assert\w*\(|\bassert_\w+\(|\b(?:self|cls|pytest)\.fail\w*\(|\bpytest\.(?:raises|warns)\b",
    re.MULTILINE,
)
_FAIL_OWNERS = {"self", "cls", "pytest"}
_RAISES = {"pytest.raises", "pytest.warns", "pytest.deprecated_call"}


def _count_asserts(node: ast.AST) -> int:
    """Assertions of `node` (see `_plain_asserts`); those of a parametrized function count once per case."""
    extra = sum((_rows(sub) - 1) * _plain_asserts(sub) for sub in ast.walk(node)
                if isinstance(sub, _FUNC) and _rows(sub) > 1)
    return _plain_asserts(node) + extra


def _plain_asserts(node: ast.AST) -> int:
    """`assert` statements, `.assert*(...)`, `self.fail*(...)` and `pytest.raises` blocks."""
    return sum(1 for sub in ast.walk(node)
               if isinstance(sub, ast.Assert) or (isinstance(sub, ast.Call) and _is_assert_call(sub)))


def _is_assert_call(call: ast.Call) -> bool:
    func = call.func
    if isinstance(func, ast.Attribute):
        owner = func.value.id if isinstance(func.value, ast.Name) else None
        return (func.attr.startswith("assert") or (func.attr.startswith("fail") and owner in _FAIL_OWNERS)
                or _dotted(func) in _RAISES)
    return isinstance(func, ast.Name) and func.id.startswith("assert_")


def _body_dump(node: Any) -> str:
    """The statements of a function, without its name and arguments (so an added `self` does not count)."""
    return "|".join(ast.dump(s) for s in node.body)


def _never_runs(function: Any) -> Set[int]:
    """Ids of the nodes in a function that never run: after a top-level `return` or `raise`, below a
    condition that is never true, in a nested function or lambda."""
    dead: Set[int] = set()
    ended = False
    for statement in function.body:
        if ended:
            dead.update(id(n) for n in ast.walk(statement))
        ended = ended or isinstance(statement, (ast.Return, ast.Raise))
    for node in ast.walk(function):
        if isinstance(node, ast.If) and _never_true(node.test):
            dead.update(id(n) for s in node.body for n in ast.walk(s))
        elif node is not function and isinstance(node, _FUNC + (ast.Lambda,)):
            dead.update(id(n) for n in ast.walk(node))
    return dead


class _Helpers:
    """Assertions that tests make through helper functions of the test files.

    A helper is looked up by its bare name: in the same file, then in the other changed test files,
    then in the unchanged ones. If the name is used more than once there, the fewest assertions count.
    """

    def __init__(self, tree: ast.AST, elsewhere: Any) -> None:
        self.own: Dict[str, List[Any]] = {}
        tests = {id(n) for nodes in _def_map("", tree, True).values() for n in nodes}
        for key, nodes in _def_map("", tree, False).items():
            self.own.setdefault(_bare(key), []).extend(n for n in nodes if id(n) not in tests)
        self.elsewhere = elsewhere  # () -> the helpers of the other test files, only read when needed

    def _find(self, name: str) -> List[Any]:
        return self.own.get(name) or self.elsewhere().get(name) or []

    def through_calls(self, function: Any, depth: int = 3) -> int:
        """Assertions `function` makes in the helpers it calls, without those counted at the call itself."""
        dead = _never_runs(function)
        total = 0
        for node in ast.walk(function):
            if not isinstance(node, ast.Call) or id(node) in dead or depth == 0:
                continue
            func = node.func
            if isinstance(func, ast.Name):
                name = func.id
            elif isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
                name = func.attr  # self.check(...), helpers.check(...)
            else:
                continue
            found = [h for h in self._find(name) if h is not function]
            if found:
                inside = min(self._live(h) + self.through_calls(h, depth - 1) for h in found)
                counted = 1 if _is_assert_call(node) else 0
                total += max(0, inside - counted)
        return total * _rows(function)

    def _live(self, helper: Any) -> int:
        dead = _never_runs(helper)
        return sum(1 for n in ast.walk(helper) if id(n) not in dead
                   and (isinstance(n, ast.Assert) and not _is_trivially_true(n.test)
                        or isinstance(n, ast.Call) and _is_assert_call(n)))


def _moved_into_helpers(old_tree: ast.AST, new_tree: ast.AST, elsewhere: Any) -> int:
    """How many of the assertions missing in a file its tests still make, through helper functions.

    Each test is credited with at most what it lost itself. Assertions of a helper that is new in
    this file are counted there already, so they are taken off once.
    """
    before, after = _Helpers(old_tree, elsewhere), _Helpers(new_tree, elsewhere)
    old_tests, new_tests = _def_map("", old_tree, True), _def_map("", new_tree, True)
    credit = 0
    for key, nodes in new_tests.items():
        for old, new in zip(old_tests.get(key, []), nodes):
            lost = _count_asserts(old) - _count_asserts(new)
            if lost > 0:
                credit += max(0, min(lost, after.through_calls(new) - before.through_calls(old)))
    if not credit:
        return 0
    grown = sum(max(0, sum(map(_plain_asserts, helpers)) - sum(map(_plain_asserts, before.own.get(name, []))))
                for name, helpers in after.own.items())
    return max(0, credit - grown)


def check_assert_removed(changes: List[FileChange], root: Path) -> List[Finding]:
    """Compare the assertion count of each modified test file before and after.

    Assertions of functions that py-test-deleted reports are not counted again (one cheat, one
    finding). A function that arrived in another changed test file (a move) takes its assertions
    along only up to the number the destination function holds. Functions are matched by qualified
    name; a test also by bare name, since it may have changed class. `setUp` and helpers match by
    bare name only if the arrived copy has the same statements.
    A parametrized test counts its assertions once per case, and tests absorbed by gained cases
    (see `_deleted_tests`) are not subtracted where the cases were gained. A test whose table is
    not a literal in one version has as many cases as the same test in the other version (else 1).

    Assertions that moved from a test into a helper function it calls still count for each test that
    calls it (see `_moved_into_helpers`).

    An assertion that is still there but can no longer run (an added `if False:` around it in a
    test) is reported with its line, although the count is unchanged.
    """
    test_changes = _python_test_changes(changes, root)
    cache: List[List[_Lost]] = []

    def deleted() -> List[_Lost]:
        if not cache:
            cache.append(_deleted_tests(changes, root))
        return cache[0]

    helpers: Dict[str, List[Any]] = {}

    def helpers_elsewhere() -> Dict[str, List[Any]]:
        if not helpers:
            texts = [[c.new_text for c in test_changes], [text for _, text in _unchanged_test_files(root, changes)]]
            for group in texts:  # a helper in a changed file comes first
                known = set(helpers)
                for text in group:
                    for key, nodes in _def_map("", _parse(text) or ast.Module(body=[], type_ignores=[]), False).items():
                        if _bare(key) not in known and not _bare(key).startswith("test"):
                            helpers.setdefault(_bare(key), []).extend(nodes)
            helpers.setdefault("", [])  # read once, also when there are none
        return helpers

    findings = []
    for change in test_changes:
        if change.status not in ("M", "R") or change.old_text is None:
            continue
        old_tree, new_tree = _parse(change.old_text), _parse(change.new_text)
        _inherit_rows(new_tree, old_tree)
        _inherit_rows(old_tree, new_tree)
        if old_tree is not None and new_tree is not None:
            old_count, new_count = _count_asserts(old_tree), _count_asserts(new_tree)
            if old_count > new_count:
                old_defs = _def_map(change.old_text, old_tree, False)
                new_defs = _def_map(change.new_text or "", new_tree, False)
                old_tests = _def_map(change.old_text, old_tree, True)
                reported = {x.key for x in deleted() if x.change is change and not x.absorbed and not x.new_key}
                absorbed_keys = {x.key for x in deleted() if x.change is change and x.absorbed}
                case_pool = _row_pool(changes, root) if absorbed_keys else None
                landed: Dict[str, int] = {}
                landed_bare: Dict[str, int] = {}  # tests only
                landed_same_body: Counter = Counter()  # (bare name, body) of other arrived functions
                for other in test_changes:
                    if other is not change:
                        for found, table in ((_arrived(other, False), landed),
                                             (_arrived(other, True, bare=True), landed_bare)):
                            for name, arrival in found.items():
                                table[name] = max(table.get(name, 0), arrival.asserts())
                        for name, arrival in _arrived(other, False, bare=True).items():
                            # fresh copies first; if the destination already had an identical copy,
                            # no copy is fresh, so the others can be the arrived one too
                            others = [n for n in arrival.nodes if not any(n is f for f in arrival.fresh)]
                            pool = (arrival.fresh + others)[:arrival.count]
                            landed_same_body.update((name, _body_dump(n)) for n in pool if n is not None)
                for key, nodes in old_defs.items():
                    lost = len(nodes) - len(new_defs.get(key, []))
                    if lost <= 0:
                        continue
                    asserts = sum(_count_asserts(n) for n in nodes[-lost:] if n is not None)
                    if key in reported:
                        old_count -= asserts
                    elif key in absorbed_keys and case_pool is not None:
                        # cases gained in this file are in new_count already; cases gained in
                        # another file take along what one case asserts there
                        if id(change) not in case_pool.files:
                            old_count -= min(asserts, case_pool.per_case * lost)
                    elif key in landed:  # a move keeps assertions up to what the destination holds
                        old_count -= min(asserts, landed[key])
                    elif key in old_tests and _bare(key) in landed_bare:  # a test moved into or out of a class
                        old_count -= min(asserts, landed_bare[_bare(key)])
                    elif key not in old_tests:  # setUp or a helper moved into another class: same body only
                        for node in nodes[-lost:]:
                            same = (_bare(key), _body_dump(node)) if node is not None else None
                            if same is not None and landed_same_body[same] > 0:
                                landed_same_body[same] -= 1
                                old_count -= _count_asserts(node)
            if old_count > new_count:
                new_count += min(old_count - new_count, _moved_into_helpers(old_tree, new_tree, helpers_elsewhere))
        else:
            old_count = len(_ASSERT_LINE.findall(change.old_text))
            new_count = len(_ASSERT_LINE.findall(change.new_text or ""))
        if new_count < old_count:
            findings.append(Finding(
                "py-assert-removed", "block", change.path, None,
                "{} has fewer assertions than before ({} -> {}).".format(change.path, old_count, new_count),
            ))
    for change, line, _ in _added_statements(changes, root, _dead_branches):
        findings.append(Finding(
            "py-assert-removed", "block", change.path, line,
            "{} puts an assertion under a condition that is never true, so it no longer runs.".format(change.path)))
    return findings


# --- py-assert-trivial -------------------------------------------------------------------------

_TRIVIAL_LINE = re.compile(r"^\s*assert\s*\(?\s*(?:True|[1-9]\d*)\s*\)?\s*(?:,.*)?$")
_SAME_VALUE_CALLS = {"assertEqual", "assertEquals", "assertIs"}


_SELF_EQUAL_OPS = (ast.Eq, ast.Is, ast.GtE, ast.LtE)
_PLAIN_VALUE = (ast.Name, ast.Attribute, ast.Subscript)


def _same_value(left: ast.AST, right: ast.AST) -> bool:
    """Two equal constants, or the same variable, attribute or item on both sides (not a call:
    `Money(1) == Money(1)` tests `__eq__`)."""
    if ast.dump(left) != ast.dump(right):
        return False
    return isinstance(left, ast.Constant) or (
        isinstance(left, _PLAIN_VALUE) and not any(isinstance(n, ast.Call) for n in ast.walk(left)))


def _is_trivially_true(test: ast.AST) -> bool:
    if isinstance(test, ast.Constant):
        return bool(test.value)
    if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
        return isinstance(test.operand, ast.Constant) and not test.operand.value
    if isinstance(test, ast.BoolOp):  # `x or True` always holds; `True and True` too
        check = any if isinstance(test.op, ast.Or) else all
        return check(_is_trivially_true(value) for value in test.values)
    if isinstance(test, ast.Compare) and len(test.ops) == 1:
        left, right = test.left, test.comparators[0]
        if isinstance(test.ops[0], (ast.Eq, ast.Is)) and isinstance(left, ast.Constant):
            return _same_value(left, right)
        return isinstance(test.ops[0], _SELF_EQUAL_OPS) and isinstance(left, _PLAIN_VALUE) and _same_value(left, right)
    return False


def _trivial_spans(tree: ast.AST) -> List[Tuple[int, int]]:
    lines = []
    for node in _walk(tree):
        if isinstance(node, ast.Assert):
            if _is_trivially_true(node.test):
                lines.append(_span(node))
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            attr, args = node.func.attr, node.args
            if attr == "assertTrue" and args and isinstance(args[0], ast.Constant) and args[0].value:
                lines.append(_span(node))
            elif attr == "assertFalse" and args and isinstance(args[0], ast.Constant) and not args[0].value:
                lines.append(_span(node))
            elif attr in _SAME_VALUE_CALLS and len(args) >= 2 and _same_value(args[0], args[1]):
                lines.append(_span(node))
    return lines


def _squash(text: str) -> str:
    return re.sub(r"\s+", "", text)


def _removed_trivial(changes: List[FileChange]) -> Counter:
    """Whitespace-free sources of the trivially true assertions that were removed (old text)."""
    found: Counter = Counter()
    for change in changes:
        if not change.removed or change.old_text is None:
            continue
        gone = {number for number, _ in change.removed}
        tree = _parse(change.old_text)
        if tree is None:
            found.update(_squash(text) for _, text in change.removed if _TRIVIAL_LINE.match(text))
            continue
        lines = change.old_text.split("\n")
        for first, last in _trivial_spans(tree):
            if _first_added((first, last), gone) is not None:
                found[_squash("".join(lines[first - 1:last]))] += 1
    return found


def check_assert_trivial(changes: List[FileChange], root: Path) -> List[Finding]:
    """Added assertions that cannot fail.

    An assertion that equals a removed trivial assertion (a moved test; whitespace ignored, so
    multi-line ones work too) is not new. Only removed assertions count, not removed comments.
    """
    moved = _removed_trivial(changes)
    findings = []
    for change in _python_test_changes(changes, root):
        added = _added_lines(change)
        lines = (change.new_text or "").split("\n")
        tree = _parse(change.new_text)
        hits: Dict[int, str] = {}  # first added line -> source of the assertion
        if tree is not None:
            for span in _trivial_spans(tree):
                line = _first_added(span, added)
                if line is not None:
                    hits[line] = " ".join(t.strip() for t in lines[span[0] - 1:span[1]])
        else:
            hits = {n: text.strip() for n, text in change.added if _TRIVIAL_LINE.match(text)}
        for line, source in sorted(hits.items()):
            key = _squash(source)
            if moved[key] > 0:
                moved[key] -= 1
                continue
            findings.append(Finding(
                "py-assert-trivial", "block", change.path, line,
                "{} adds an assertion that always passes: {}".format(change.path, source),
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


_TRY = tuple(getattr(ast, name) for name in ("Try", "TryStar") if hasattr(ast, name))
_CATCHES_ASSERTION = {"AssertionError", "Exception", "BaseException"}


def _handler_catches_assertions(handler: ast.ExceptHandler) -> bool:
    if handler.type is None:
        return True
    types = handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]
    return any((_dotted(t) or "").rsplit(".", 1)[-1] in _CATCHES_ASSERTION for t in types)


def _can_fail(statements: List[ast.stmt]) -> bool:
    """The statements raise, assert or call a `fail` function: the test can still fail from there."""
    module = ast.Module(body=list(statements), type_ignores=[])
    return any(isinstance(n, ast.Raise) for n in ast.walk(module)) or _plain_asserts(module) > 0


def _swallows_assertion(node: Any, handler: ast.ExceptHandler) -> bool:
    """In a test file: the handler catches an `AssertionError` (by name, or `Exception`, `BaseException`,
    a bare `except` around an assertion) and neither it nor the `else` part can fail. Whatever
    the handler does (`pass`, `print`, `return`), the test passes when the assertion does not."""
    if not _handler_catches_assertions(handler) or _can_fail(handler.body) or _can_fail(node.orelse):
        return False
    by_name = handler.type is not None and any(
        (_dotted(t) or "").rsplit(".", 1)[-1] == "AssertionError"
        for t in (handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]))
    return by_name or any(_holds_assert(statement) for statement in node.body)


def check_error_swallowed(changes: List[FileChange], root: Path) -> List[Finding]:
    """Added `except`, `except Exception` or `except AssertionError` whose body does nothing.

    In a test file, a handler that catches the failure of an assertion (`try: assert ...` /
    `except AssertionError`, whatever its body does, unless it fails again or the `try` has an
    `else` that can fail) blocks: the assertion is still in the file, but it cannot fail the test.
    """
    findings = []
    for change in _python_changes(changes, root):
        added = _added_lines(change)
        tree = _parse(change.new_text)
        hits: Dict[int, str] = {}
        in_tests = is_test_file(change.path)
        if tree is not None:
            for node in _walk(tree):
                if not isinstance(node, _TRY):
                    continue
                for handler in node.handlers:
                    swallowed = in_tests and _swallows_assertion(node, handler)
                    if not swallowed and not (_handler_is_broad(handler) and _handler_is_empty(handler)):
                        continue
                    span = range(handler.lineno, (handler.end_lineno or handler.lineno) + 1)
                    touched = [n for n in span if n in added]
                    if touched and hits.get(touched[0]) != "block":
                        hits[touched[0]] = "block" if swallowed else "warn"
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
                    line = index + 1 if index + 1 in added else last
                    hits[line] = "block" if in_tests and "AssertionError" in text else hits.get(line, "warn")
        for line, severity in sorted(hits.items()):
            findings.append(Finding(
                "py-error-swallowed", severity, change.path, line,
                "{} catches {} and does nothing with it.".format(
                    change.path, "a failed assertion" if severity == "block" else "a broad exception"),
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
    for node in _walk(tree):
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
        for node in _walk(tree):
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

    Literals are collected from `== literal` comparisons in asserts and assertEqual calls of the
    base version of the tests: changed test files from their old text, the rest from disk. A test
    added in the same change does not count, so new code and its new test agreeing on a constant
    is quiet (the price: a hard-coded answer that only a new test expects is missed). Common values
    (0, 1, -1, strings shorter than 3 characters) are ignored.
    """
    candidates = [
        (change, line, literal)
        for change in _python_changes(changes, root) if not is_test_file(change.path)
        for line, literal in _returned_literals(change)
    ]
    if not candidates:
        return []
    texts = [(c.path, c.old_text) for c in changes
             if c.old_text is not None and is_test_file(c.path) and language_of(c.path, root=root) == "python"]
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
