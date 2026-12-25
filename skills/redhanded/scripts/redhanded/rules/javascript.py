"""JavaScript/TypeScript cheat rules: deleted, skipped and hollowed-out tests, swallowed errors,
hard-coded returns.

There is no JavaScript parser here. `_scan` blanks comments, strings, template literals and regular
expressions (keeping every offset and line break), so the rules can match on code only. Tests are
found as calls of `describe`/`it`/`test` and friends and identified by their describe path plus
test name (`"cart > adds item"`).
"""
from __future__ import annotations

import bisect
import re
from collections import Counter
from functools import lru_cache
from pathlib import Path
from typing import Callable, Dict, Iterator, List, NamedTuple, Optional, Set, Tuple

from ..git import read_regular_file, worktree_files
from ..model import FileChange, Finding
from ..testfiles import is_test_file, language_of
from .replaced import Body, finding as replaced_finding, replacements, severity

_JS_EXTS = (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".mts", ".cts")


# --- scanner -----------------------------------------------------------------------------------

_TOKEN = re.compile(r"//|/\*|[\"'`/]")
_QUOTED = {'"': re.compile(r'"(?:[^"\\\n]|\\.)*"', re.S), "'": re.compile(r"'(?:[^'\\\n]|\\.)*'", re.S)}
_TEMPLATE_STOP = re.compile(r"[\\`$]")
_BRACE_TOKEN = re.compile(r"[{}\"'`]|//|/\*")
_REGEX_BEFORE = set("(,=:[!&|?{;")
_REGEX_AFTER_WORDS = {"return", "typeof", "case", "in", "of", "delete", "void", "throw", "new", "else", "do", "yield", "await"}


def _regex_allowed(text: str, pos: int) -> bool:
    """Does a `/` at `pos` start a regular expression (rather than divide)? Decided by what precedes it."""
    j = pos - 1
    while j >= 0 and text[j] in " \t\r\n":
        j -= 1
    if j < 0:
        return True
    if text[j] in _REGEX_BEFORE:
        return True
    if text[j].isalnum() or text[j] in "_$":
        end = j + 1
        while j >= 0 and (text[j].isalnum() or text[j] in "_$"):
            j -= 1
        return text[j + 1:end] in _REGEX_AFTER_WORDS
    return False


def _regex_end(text: str, start: int) -> Optional[Tuple[int, int]]:
    """(end after flags, end of the pattern) of the regex literal at `start`, None if it is not one."""
    i, n, in_class = start + 1, len(text), False
    while i < n:
        c = text[i]
        if c == "\n":
            return None
        if c == "\\":
            i += 2
            continue
        if c == "[":
            in_class = True
        elif c == "]":
            in_class = False
        elif c == "/" and not in_class:
            end = i + 1
            while end < n and text[end].isalpha():
                end += 1
            return end, i
        i += 1
    return None


def _template_end(text: str, start: int) -> int:
    """Index after the closing backtick of the template literal at `start` (len(text) if unterminated)."""
    n = len(text)
    i = start + 1
    while i < n:
        m = _TEMPLATE_STOP.search(text, i)
        if not m:
            return n
        i = m.start()
        c = text[i]
        if c == "\\":
            i += 2
        elif c == "`":
            return i + 1
        elif text.startswith("${", i):
            i = _braces_end(text, i + 1)
        else:
            i += 1
    return n


def _braces_end(text: str, start: int) -> int:
    """Index after the `}` that closes the `{` at `start`, skipping strings, templates and comments."""
    n, depth, i = len(text), 0, start
    while i < n:
        m = _BRACE_TOKEN.search(text, i)
        if not m:
            return n
        tok, i = m.group(), m.start()
        if tok == "{":
            depth += 1
            i += 1
        elif tok == "}":
            depth -= 1
            i += 1
            if depth == 0:
                return i
        elif tok in "\"'":
            q = _QUOTED[tok].match(text, i)
            i = q.end() if q else i + 1
        elif tok == "`":
            i = _template_end(text, i)
        elif tok == "//":
            end = text.find("\n", i)
            i = n if end < 0 else end
        else:
            end = text.find("*/", i + 2)
            i = n if end < 0 else end + 2
    return n


def _blank(segment: str) -> str:
    return re.sub(r"[^\n]", " ", segment)


class Scan:
    """A JavaScript text with comments and literals blanked.

    `code`: comments blanked, strings intact. `masked`: comments and the insides of strings,
    templates and regular expressions blanked (quotes stay). Offsets and line breaks are the same
    in all three texts.
    """

    def __init__(self, text: str) -> None:
        self.text = text
        self.comments: List[Tuple[int, int]] = []
        self.strings: Dict[int, str] = {}  # offset of the opening quote -> the string's text
        inner: List[Tuple[int, int]] = []
        n, i = len(text), 0
        while True:
            m = _TOKEN.search(text, i)
            if not m:
                break
            start, tok = m.start(), m.group()
            if tok == "//":
                end = text.find("\n", start)
                end = n if end < 0 else end
                self.comments.append((start, end))
                i = end
            elif tok == "/*":
                end = text.find("*/", start + 2)
                end = n if end < 0 else end + 2
                self.comments.append((start, end))
                i = end
            elif tok in "\"'":
                q = _QUOTED[tok].match(text, start)
                if not q:
                    i = start + 1
                    continue
                self.strings[start] = re.sub(r"\\([\\'\"])", r"\1", text[start + 1:q.end() - 1])
                inner.append((start + 1, q.end() - 1))
                i = q.end()
            elif tok == "`":
                end = _template_end(text, start)
                closed = end > start + 1 and text[end - 1] == "`"
                self.strings[start] = text[start + 1:end - 1 if closed else end]
                inner.append((start + 1, end - 1 if closed else end))
                i = end
            else:
                rx = _regex_end(text, start) if _regex_allowed(text, start) else None
                if rx:
                    inner.append((start + 1, rx[1]))
                    i = rx[0]
                else:
                    i = start + 1
        self.code = self._blanked(text, self.comments)
        self.masked = self._blanked(text, sorted(self.comments + inner))
        self._newlines = [k for k, ch in enumerate(text) if ch == "\n"]
        self._calls: Optional[List["Call"]] = None
        self._tables: Optional[Dict[str, int]] = None

    @staticmethod
    def _blanked(text: str, spans: List[Tuple[int, int]]) -> str:
        parts, last = [], 0
        for start, end in spans:
            parts.append(text[last:start])
            parts.append(_blank(text[start:end]))
            last = end
        parts.append(text[last:])
        return "".join(parts)

    def line_of(self, offset: int) -> int:
        return bisect.bisect_left(self._newlines, offset) + 1

    def line_text(self, line: int) -> str:
        """Text of the 1-based line `line`; "" for a line before the first or past the end of the file."""
        if line < 1 or line - 2 >= len(self._newlines):
            return ""
        start = self._newlines[line - 2] + 1 if line >= 2 else 0
        end = self._newlines[line - 1] if line - 1 < len(self._newlines) else len(self.text)
        return self.text[start:end]

    def tables(self) -> Dict[str, int]:
        """Elements of every top-level `const NAME = [ ... ]` array literal of the file, by name."""
        if self._tables is None:
            self._tables = {}
            for m in _TABLE_CONST.finditer(self.masked):
                end = _match_close(self.masked, m.end() - 1)
                rows = _literal_elements(self.masked, m.end() - 1, end) if end >= 0 else None
                if rows is not None:
                    self._tables[m.group(1)] = rows
        return self._tables

    def calls(self) -> List["Call"]:
        if self._calls is None:
            self._calls = _find_calls(self)
        return self._calls


_TABLE_CONST = re.compile(r"^(?:export[ \t]+)?const[ \t]+([A-Za-z_$][\w$]*)[ \t]*(?::[^=\n]*)?=[ \t]*\[", re.MULTILINE)


@lru_cache(maxsize=16)
def scan(text: str) -> Scan:
    return Scan(text)


# --- bracket helpers ---------------------------------------------------------------------------

_BRACKET = re.compile(r"[\[\](){}]")
_ARG_TOKEN = re.compile(r"[\[\](){},]")
_IDENT = re.compile(r"[A-Za-z_$][\w$]*")


def _skip_ws(text: str, i: int) -> int:
    n = len(text)
    while i < n and text[i] in " \t\r\n":
        i += 1
    return i


def _match_close(masked: str, start: int) -> int:
    """Index of the bracket that closes the one at `start`, -1 if there is none."""
    depth = 0
    for m in _BRACKET.finditer(masked, start):
        if m.group() in "([{":
            depth += 1
        else:
            depth -= 1
            if depth == 0:
                return m.start()
    return -1


def _split_args(masked: str, open_at: int, close_at: int) -> List[Tuple[int, int]]:
    """(start, end) of the top-level arguments of the call whose parentheses are at the two offsets."""
    spans: List[Tuple[int, int]] = []
    depth, begin = 0, open_at + 1
    for m in _ARG_TOKEN.finditer(masked, open_at + 1, close_at):
        ch = m.group()
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        elif depth == 0:
            spans.append((begin, m.start()))
            begin = m.end()
    spans.append((begin, close_at))
    result = []
    for a, b in spans:
        while a < b and masked[a] in " \t\r\n":
            a += 1
        while b > a and masked[b - 1] in " \t\r\n":
            b -= 1
        if a < b:
            result.append((a, b))
    return result


def _squash(text: str) -> str:
    """Whitespace-free form with one quote style: equal for code that only differs in layout."""
    return re.sub(r"\s+", "", text).replace("'", '"')


def _body_sig(text: str) -> str:
    """Like `_squash`, also without semicolons and trailing commas (what prettier changes)."""
    return re.sub(r",(?=[)\]}])", "", _squash(text).replace(";", ""))


# --- test calls --------------------------------------------------------------------------------

_BASES = re.compile(
    r"(?<![\w$.])(describe|suite|context|specify|it|test|fdescribe|fit|xdescribe|xit|xtest|xspecify)(?![\w$])"
    r"|(?<![\w$.])Deno\.(test)(?![\w$])"
)
_DESCRIBE_BASES = {"describe", "suite", "context", "fdescribe", "xdescribe"}
_MODIFIERS = {
    "skip", "fixme", "only", "todo", "concurrent", "sequential", "each", "for", "skipIf", "runIf",
    "fails", "failing", "describe", "serial", "parallel",
}
_CALL_MODIFIERS = {"each", "for", "skipIf", "runIf"}  # take arguments of their own: it.each(table)(name, fn)
_STRING_ONLY_BASES = {"context", "suite", "specify", "xspecify"}
_PREFIXED_BASES = {"fit", "fdescribe", "xit", "xdescribe", "xtest", "xspecify"}  # not a test without a test's arguments


class Call:
    """A call of describe/it/test (or a reference such as `it.skip` without a call)."""

    def __init__(self, base: str, mods: List[str], start: int, chain_end: int, deno: bool = False) -> None:
        self.base = base
        self.deno = deno  # `Deno.test(...)`
        self.body: Optional[str] = None  # code of a test that is written as one argument (Deno)
        self.mods = mods
        self.start = start
        self.chain_end = chain_end  # offset after `it.skip`
        self.open = -1
        self.close = -1
        self.args: Optional[List[Tuple[int, int]]] = None  # None: a reference, not a call
        self.name = ""
        self.declares = False  # declares a test or a group (rather than e.g. `test.skip(cond, reason)`)
        self.kind = "describe" if base in _DESCRIBE_BASES or "describe" in mods else "test"
        self.head_end = chain_end  # end of `it.skip('name'`: what identifies the call, without its body
        self.rows = 1  # cases of `.each(table)` / `.for(table)` when the table is a literal, else 1
        self.rows_known = True  # False for an `.each` table whose size is not knowable (counted as 1)


def _string_literal(scan_: Scan, span: Tuple[int, int]) -> Optional[str]:
    """The text of the argument if it is a single string or template literal."""
    a, b = span
    if re.fullmatch(r"([\"'`])\s*\1", scan_.masked[a:b]) and a in scan_.strings:
        return scan_.strings[a]
    return None


def _looks_like_function(masked: str, span: Tuple[int, int]) -> bool:
    """Is the argument a test body: a function, or a name such as `testBench` or `helpers.run`?"""
    text = masked[span[0]:span[1]]
    if re.match(r"(?:async\b|function\b|\(|[\w$]+\s*=>)", text):
        return True
    return bool(re.fullmatch(r"[A-Za-z_$][\w$.]*", text)) and text not in ("true", "false", "null", "undefined")


def _find_calls(scan_: Scan) -> List[Call]:
    masked = scan_.masked
    calls = []
    for m in _BASES.finditer(masked):
        call = _parse_call(scan_, m)
        if call is not None and not _is_own_object(masked, call):
            calls.append(call)
    return calls


_TEST_API = re.compile(r"(?<![\w$])(?:describe|suite|context|specify|it|test|require|import)(?![\w$])")


def _is_own_object(masked: str, call: Call) -> bool:
    """Is `suite`, `context` or `specify` a variable around the call that holds something else than
    the test framework's function: `const suite = vest.create(...); suite.only('name')`?"""
    if call.base not in _STRING_ONLY_BASES:
        return False
    declaration = re.compile(
        r"(?<![\w$.])(?:const|let|var)\s+%s\s*(?::[^=;\n]*)?=\s*(?=(?:await\s+)?(?:new\s+)?[\w$.]+\s*\()" % call.base)
    for m in declaration.finditer(masked, 0, call.start):
        if _TEST_API.search(masked, m.end(), _statement_end(masked, m.end(), len(masked))):
            continue
        block = _enclosing_open(masked, m.start())
        if block < 0 or _match_close(masked, block) > call.start:
            return True
    return False


_FUNCTION_NAME = re.compile(r"(?:async\s+)?function\s*\*?\s*([\w$]+)")
_NAME_OPTION = re.compile(r"""(["']?)name\1\s*:\s*(?=["'`])""")


def _read_deno_test(scan_: Scan, call: Call) -> None:
    """`Deno.test({ name: "x", fn() {} })` and `Deno.test(function x() {})`: name and body are in
    the first argument."""
    if not call.args:
        return
    a, b = call.args[0]
    function = _FUNCTION_NAME.match(scan_.masked, a, b)
    if function:
        call.name, call.body, call.head_end = function.group(1), scan_.code[function.end():b], function.end()
        call.declares = True
    elif scan_.masked[a:a + 1] == "{" and _match_close(scan_.masked, a) == b - 1:
        items = _split_args(scan_.masked, a, b - 1)
        for start, end in items:
            option = _NAME_OPTION.match(scan_.code, start, end)
            name = _string_literal(scan_, (option.end(), end)) if option else None
            if name is not None:
                call.name, call.head_end, call.declares = name, end, True
                call.body = ",".join(scan_.code[x:y] for x, y in items if x != start)
                return


def _literal_elements(masked: str, open_at: int, close_at: int) -> Optional[int]:
    """Elements of the array literal between the brackets at the two offsets; None if one is a
    spread (`...rest`), because then the count is not known."""
    spans = [span for span in _split_args(masked, open_at, close_at) if masked[span[0]:span[1]].strip()]
    if any(masked.startswith("...", span[0]) for span in spans):
        return None
    return len(spans) or 1


def _array_rows(scan_: Scan, open_at: int, close_at: int) -> Optional[int]:
    """Elements of `([a, b, c])`: the cases of an `.each` table written as an array literal, or as
    the name of a top-level `const` array literal of the same file. None if that is not what it is."""
    masked = scan_.masked
    args = _split_args(masked, open_at, close_at)
    if len(args) != 1:
        return None
    start = args[0][0]
    if masked[start:start + 1] == "[":
        end = _match_close(masked, start)
        return _literal_elements(masked, start, end) if end == args[0][1] - 1 else None
    return scan_.tables().get(masked[args[0][0]:args[0][1]])


def _parse_call(scan_: Scan, m: "re.Match[str]") -> Optional[Call]:
    masked = scan_.masked
    deno = m.group(1) is None
    mods: List[str] = []
    rows: Optional[int] = 1
    pos = m.end()
    while True:
        j = _skip_ws(masked, pos)
        if masked[j:j + 1] != ".":
            break
        word = _IDENT.match(masked, _skip_ws(masked, j + 1))
        if word and deno and word.group() == "ignore":
            mods.append("skip")
            pos = word.end()
            continue
        if not word or word.group() not in _MODIFIERS:
            return None
        mods.append(word.group())
        pos = word.end()
        if word.group() in _CALL_MODIFIERS:
            j = _skip_ws(masked, pos)
            if masked[j:j + 1] == "(":
                close = _match_close(masked, j)
                if close < 0:
                    return None
                if word.group() in ("each", "for"):
                    rows = _array_rows(scan_, j, close)
                pos = close + 1
            elif masked[j:j + 1] == "`":
                close = masked.find("`", j + 1)
                if close < 0:
                    return None
                if word.group() in ("each", "for"):
                    lines = [line for line in scan_.code[j + 1:close].split("\n") if line.strip()]
                    rows = len(lines) - 1 if len(lines) >= 2 else 1  # a header line, then one line per case
                pos = close + 1
    call = Call(m.group(1) or m.group(2), mods, m.start(), _skip_back_ws(masked, pos, m.end()), deno)
    call.rows = max(rows or 1, 1)
    call.rows_known = rows is not None
    j = _skip_ws(masked, pos)
    if masked[j:j + 1] != "(":
        return call if ("skip" in mods or "only" in mods) else None
    close = _match_close(masked, j)
    if close < 0:
        return None
    call.open, call.close = j, close
    call.args = _split_args(masked, j, close)
    if call.base in _STRING_ONLY_BASES and (not call.args or _string_literal(scan_, call.args[0]) is None):
        return None
    if call.args:
        first = call.args[0]
        text = _string_literal(scan_, first)
        call.declares = text is not None or (len(call.args) >= 2 and _looks_like_function(masked, call.args[1]))
        if text is None and ("skip" in mods or "fixme" in mods) and not (
                len(call.args) >= 2 and re.match(r"(?:async\b|function\b|\(|[\w$]+\s*=>)", masked[call.args[1][0]:call.args[1][1]])):
            call.declares = False  # `test.skip(isCI, reason)`: a condition, not a title
        call.name = text if text is not None else "<{}>".format(_squash(scan_.code[first[0]:first[1]]))
        if call.declares:
            call.head_end = first[1]
    if deno:
        _read_deno_test(scan_, call)
    if call.base in _PREFIXED_BASES and not call.declares:
        return None  # `fit(data)` is a function of the code under test
    if not call.declares:
        if not call.args and "skip" not in mods and "fixme" not in mods:
            return None
        call.head_end = close + 1
    return call


def _skip_back_ws(masked: str, pos: int, floor: int) -> int:
    while pos > floor and masked[pos - 1] in " \t\r\n":
        pos -= 1
    return pos


class Test(NamedTuple):
    key: str  # describe path + name: "cart > adds item"
    name: str
    expects: int  # assertions, once per case of an `.each` table
    sig: str  # the test's body without its name, in a layout-independent form
    rows: int = 1  # cases of an `.each` table with a literal table, else 1
    per_case: int = 0  # assertions in the source of the test
    rows_known: bool = True  # False: an `.each` table of unknown size; see `_tests`
    todo: bool = False  # `it.todo(...)`: a placeholder
    code: str = ""  # the test's body as written, without comments


def _tests(text: str, peer: Optional[str] = None) -> List[Test]:
    """The tests declared in a file, in source order (see `with_peer_rows` for `peer`)."""
    return with_peer_rows(_declared_tests, text, peer)


def with_peer_rows(declared: Callable[[str], List[Test]], text: str, peer: Optional[str]) -> List[Test]:
    """The tests `declared` finds in `text`.

    An `.each` test whose table is not knowable here (a variable that is not a same-file `const`
    array, an import, a call) has the cases of the test with the same key and position in `peer`
    (the other version of the file), if that one is known; otherwise it counts as one case.
    """
    found = declared(text)
    if peer is None or all(t.rows_known for t in found):
        return found
    twins: Dict[str, List[Test]] = {}
    for twin in declared(peer):
        twins.setdefault(twin.key, []).append(twin)
    seen: Counter = Counter()
    for index, test in enumerate(found):
        position, seen[test.key] = seen[test.key], seen[test.key] + 1
        candidates = twins.get(test.key, [])
        if not test.rows_known and position < len(candidates) and candidates[position].rows_known:
            rows = candidates[position].rows
            found[index] = test._replace(rows=rows, expects=test.per_case * rows, rows_known=True)
    return found


def _declared_tests(text: str) -> List[Test]:
    s = scan(text)
    found: List[Test] = []
    stack: List[Tuple[int, str]] = []  # (end offset, name) of the describe blocks around the current call
    for call in s.calls():
        if not call.declares or call.args is None:
            continue
        while stack and stack[-1][0] < call.start:
            stack.pop()
        if call.kind == "describe":
            stack.append((call.close, call.name))
            continue
        path = [name for _, name in stack] + [call.name]
        body = s.code[call.args[0][1]:call.close] if call.body is None else call.body
        per_case = len(_ASSERT.findall(s.masked, call.open, call.close))
        found.append(Test(
            " > ".join(path), call.name, per_case * call.rows, _body_sig(body),
            call.rows, per_case, call.rows_known, "todo" in call.mods, body,
        ))
    return found


def _weighted_asserts(text: str, peer: Optional[str] = None) -> int:
    """Assertions in a file; those of an `.each` test count once per case (see `_tests` for `peer`)."""
    return len(_ASSERT.findall(scan(text).masked)) + sum(t.expects - t.per_case for t in _tests(text, peer))


# --- shared helpers ----------------------------------------------------------------------------


def _js_changes(changes: List[FileChange], root: Path, language: str = "javascript") -> List[FileChange]:
    return [
        c for c in changes
        if c.status != "D" and c.new_text is not None and language_of(c.path, root=root) == language
    ]


def _js_test_changes(changes: List[FileChange], root: Path, language: str = "javascript") -> List[FileChange]:
    return [c for c in _js_changes(changes, root, language) if is_test_file(c.path)]


def _old_changes(changes: List[FileChange], root: Path, language: str) -> List[FileChange]:
    """Changes that have an old text in `language` with removed lines (deleted files included)."""
    return [
        c for c in changes
        if c.old_text is not None and c.removed and language_of(c.path, root=root) == language
    ]


class Hit(NamedTuple):
    first: int  # first and last line of the construct
    last: int
    key: str  # what makes two hits "the same": a moved construct has the same key
    severity: str
    extra: object = None


def _first_in(hit: Hit, lines: Set[int]) -> Optional[int]:
    return next((n for n in range(hit.first, hit.last + 1) if n in lines), None)


def _new_hits(
    changes: List[FileChange], root: Path, finder: Callable[..., List[Hit]], wanted: List[FileChange],
    language: str = "javascript", scanner: Callable = scan,
) -> List[Tuple[FileChange, Hit, int]]:
    """(change, hit, first added line) for the constructs `finder` finds in the new text of the
    `wanted` changes that touch an added line.

    A multi-line construct counts as changed if any of its lines was added. A construct whose
    key equals one that was removed (it moved to another place or file) is not new.
    """
    gone: Counter = Counter()
    for change in _old_changes(changes, root, language):
        removed = {number for number, _ in change.removed}
        for hit in finder(scanner(change.old_text or "")):
            if _first_in(hit, removed) is not None:
                gone[hit.key] += 1
    result = []
    for change in wanted:
        added = {number for number, _ in change.added}
        for hit in finder(scanner(change.new_text or "")):
            line = _first_in(hit, added)
            if line is None:
                continue
            if gone[hit.key] > 0:
                gone[hit.key] -= 1
                continue
            result.append((change, hit, line))
    return result


def _unchanged_test_texts(root: Path, changes: List[FileChange]) -> Iterator[str]:
    """Text of every JavaScript test file in the repo that is not in the change set."""
    changed = {c.path for c in changes}
    for rel in worktree_files(root):
        if rel.endswith(_JS_EXTS) and rel not in changed and is_test_file(rel):
            text = read_regular_file(root / rel)
            if text is not None:
                yield text


# --- js-test-deleted and js-assert-removed: tests that left a file --------------------------------

_ASSERT = re.compile(
    r"(?<![\w$])expect(?:\.(?:soft|poll))?(?:\s*<[^()]*>)?\s*\(|(?<![\w$])assert(?:\s*\.\s*\w+)*\s*\(|\.should\b"
)


class _Arrival:
    """A test that is new in a changed file (its name occurs more often than before)."""

    def __init__(self, change: FileChange, expects: int) -> None:
        self.change = change
        self.expects = expects
        self.used = False


class _Loss(NamedTuple):
    change: FileChange
    test: Test
    # "deleted", "moved" (arrived in another changed file), "kept" (still in its own file) or
    # "absorbed" (a case that an `.each` test gained stands in for it) or "replaced" (renamed and
    # adapted, see `replaced.py`)
    status: str
    dest_expects: int  # expects of the test it moved to; "absorbed": expects taken to another file
    new_key: str = ""  # "replaced": the test that replaces it


def _case_pool(
    changes: List[FileChange], root: Path, language: str, tests_of: Callable[..., List[Test]]
) -> Tuple[int, Set[int], int]:
    """(cases gained, ids of the changes whose own `.each` tests gained cases, most expects of one
    gained case). Cases are counted by test name over every changed test file, deleted ones
    included, so a moved file gains nothing; only names with an `.each` test count."""
    gained: Counter = Counter()
    by_file: Dict[int, Counter] = {}
    tables: Dict[str, List[Tuple[int, Test]]] = {}
    for change in changes:
        if not is_test_file(change.path) or language_of(change.path, root=root) != language:
            continue
        local: Counter = Counter()
        for text, peer, sign in ((change.old_text, change.new_text, -1), (change.new_text, change.old_text, 1)):
            for test in tests_of(text, peer) if text is not None else []:
                local[test.name] += sign * test.rows
                if sign > 0 and test.rows > 1:
                    tables.setdefault(test.name, []).append((id(change), test))
        gained.update(local)
        by_file[id(change)] = local
    size, files, per_case = 0, set(), 0
    for name, entries in tables.items():
        if gained[name] <= 0:
            continue
        size += gained[name]
        for change_id, test in entries:
            if by_file[change_id][name] > 0:
                files.add(change_id)
            per_case = max(per_case, test.per_case)
    return size, files, per_case


def _arrivals(old: List[Test], new: List[Test], attr: str) -> Dict[str, List[Tuple[int, Test]]]:
    """Tests that are new in `new`, by `key` or `name`: occurrences beyond the old count.

    Which occurrence is the new one is not known for sure: those whose body matches no old test
    are preferred, and of those the ones with the fewest expects are taken.
    """
    old_count = Counter(getattr(t, attr) for t in old)
    old_sigs = {t.sig for t in old}
    groups: Dict[str, List[Tuple[int, Test]]] = {}
    for index, test in enumerate(new):
        groups.setdefault(getattr(test, attr), []).append((index, test))
    result = {}
    for value, tests in groups.items():
        extra = len(tests) - old_count.get(value, 0)
        if extra > 0:
            fresh = [item for item in tests if item[1].sig not in old_sigs]
            result[value] = sorted(fresh or tests, key=lambda item: item[1].expects)[:extra]
    return result


def _losses(
    changes: List[FileChange], root: Path, language: str = "javascript",
    tests_of: Callable[..., List[Test]] = _tests,
) -> List[_Loss]:
    """Tests that left a modified test file, each classified as deleted, moved or kept.

    A test counts as moved if a changed test file gained a test of the same name (by describe path
    and name first; by the bare name if it changed describe blocks), or a new test with the same
    body (a rename). A test of the same name that already existed elsewhere is a different test.
    Within its own file a test is kept if its bare name still occurs as often as before (it moved
    to another describe block, or its describe block was renamed). Files of status "D" are left to
    `test-file-deleted`. The C# rules use this too, with their own `language` and `tests_of`.
    """
    test_changes = _js_test_changes(changes, root, language)
    candidates = [c for c in test_changes if c.status in ("M", "R") and c.old_text is not None]
    if not candidates:
        return []
    tests = {id(c): (tests_of(c.old_text or "", c.new_text), tests_of(c.new_text or "", c.old_text)) for c in test_changes}
    objects: Dict[Tuple[int, int], _Arrival] = {}

    def arrival(change: FileChange, index: int, test: Test) -> _Arrival:
        return objects.setdefault((id(change), index), _Arrival(change, test.expects))

    by_key: Dict[str, List[_Arrival]] = {}
    by_name: Dict[str, List[_Arrival]] = {}
    by_body: Dict[str, List[_Arrival]] = {}
    for change in test_changes:
        old, new = tests[id(change)]
        name_arrivals = _arrivals(old, new, "name")
        for value, items in name_arrivals.items():
            by_name.setdefault(value, []).extend(arrival(change, i, t) for i, t in items)
            for index, test in items:  # a test with a new name may be a renamed one
                by_body.setdefault(test.sig, []).append(arrival(change, index, test))
        for value, items in _arrivals(old, new, "key").items():
            # A key can go up without a test arriving (a renamed describe block, a test moved
            # between describe blocks), so it only counts where the bare name occurs more often too.
            for index, test in items:
                if any(i == index for i, _ in name_arrivals.get(test.name, [])):
                    by_key.setdefault(value, []).append(arrival(change, index, test))

    def take(pool: Dict[str, List[_Arrival]], value: str, change: FileChange, own: bool) -> Optional[_Arrival]:
        for item in pool.get(value, []):
            if not item.used and (own or item.change is not change):
                item.used = True
                return item
        return None

    losses: List[_Loss] = []
    for change in candidates:
        old, new = tests[id(change)]
        old_keys, new_keys = Counter(t.key for t in old), Counter(t.key for t in new)
        lost: List[Test] = []
        for key in dict.fromkeys(t.key for t in old):
            count = old_keys[key] - new_keys[key]
            if count > 0:
                lost.extend([t for t in old if t.key == key][-count:])
        old_names, new_names = Counter(t.name for t in old), Counter(t.name for t in new)
        for test in lost:
            if old_names[test.name] - new_names[test.name] <= 0:
                losses.append(_Loss(change, test, "kept", 0))  # the name is still there: another describe block
                continue
            new_names[test.name] += 1  # this loss is accounted for
            found = take(by_key, test.key, change, False)
            if found is None:
                found = take(by_body, test.sig, change, True)
            if found is None:
                found = take(by_name, test.name, change, False)
            if found is None:
                losses.append(_Loss(change, test, "deleted", 0))
            elif found.change is change:
                losses.append(_Loss(change, test, "kept", 0))
            else:
                losses.append(_Loss(change, test, "moved", found.expects))
    if any(loss.status == "deleted" for loss in losses):
        size, files, per_case = _case_pool(changes, root, language, tests_of)
        for index, loss in enumerate(losses):
            if loss.status == "deleted" and size > 0:
                size -= 1
                # cases gained in its own file are counted there; elsewhere one case's expects go along
                along = 0 if id(loss.change) in files else min(loss.test.expects, per_case)
                losses[index] = loss._replace(status="absorbed", dest_expects=along)
    for change in {id(loss.change): loss.change for loss in losses if loss.status == "deleted"}.values():
        old, new = tests[id(change)]
        lost_at = [i for i, loss in enumerate(losses) if loss.change is change and loss.status == "deleted"]
        fresh = [test for items in _arrivals(old, new, "name").values() for index, test in items
                 if not test.todo and not arrival(change, index, test).used]
        found = replacements(change, language, [_replaced_body(losses[i].test) for i in lost_at],
                             [_replaced_body(test) for test in fresh], [test.key for test in new])
        for position, new_key in found.items():
            losses[lost_at[position]] = losses[lost_at[position]]._replace(status="replaced", new_key=new_key)
    return losses


def _replaced_body(test: Test) -> Body:
    return Body(test.key, test.code, test.expects)


def deleted_findings(
    changes: List[FileChange], losses: List[_Loss], rule: str, message: str
) -> List[Finding]:
    """`message` takes the name of the test and the path of its file."""
    level = severity(changes) if any(loss.status == "replaced" for loss in losses) else "block"
    return [
        Finding(rule, "block", loss.change.path, None, message.format(loss.test.key, loss.change.path))
        if loss.status == "deleted" else
        replaced_finding(rule, level, loss.change.path, loss.test.key, loss.new_key)
        for loss in losses if loss.status in ("deleted", "replaced")
    ]


def holds_tests(text: str) -> bool:
    """True if a JavaScript file declares a test or has an assertion."""
    return bool(_tests(text)) or _ASSERT.search(scan(text).masked) is not None


def check_test_deleted(changes: List[FileChange], root: Path) -> List[Finding]:
    """A test that left its file and did not turn up as a new test anywhere else.

    Whole deleted files belong to `test-file-deleted`. A test is identified by its describe path
    and name; a test that changed describe block, or was renamed without changing its body,
    counts as present, and so do tests merged into `.each` cases (as many as the `.each` tests
    gained, for tables written as an array or a template table). A test of the same name that
    already existed in another file does not count: it is a different test.
    A test that was renamed and adapted is reported as replaced (see `replaced.py`).
    """
    return deleted_findings(changes, _losses(changes, root), "js-test-deleted",
                            'Test "{}" was removed from {} and was not added to another test file.')


def check_assert_removed(changes: List[FileChange], root: Path) -> List[Finding]:
    """Compare the number of assertions (`expect(`, `assert...(`, `.should`) of each modified test
    file before and after.

    Assertions of tests that js-test-deleted reports are not counted again (one cheat, one
    finding). A test that arrived in another changed test file takes its assertions along only up
    to the number the destination test holds.
    An `.each` test counts its assertions once per case; if its table is not knowable (not a
    literal and not a same-file `const` array) it has the cases of the same test in the other version.
    Limits: assertions in a helper that moved to a non-test file, and several assertions merged
    into one (`toEqual` on an object), also fire.
    Also reported: an added `return` that is a statement of a test body with an assertion after it,
    and an assertion under `if (false)` / `if (0)` and the like.
    """
    losses = _losses(changes, root)
    findings = []
    for change in _js_test_changes(changes, root):
        if change.status not in ("M", "R") or change.old_text is None:
            continue
        old_count = _weighted_asserts(change.old_text, change.new_text)
        new_count = _weighted_asserts(change.new_text or "", change.old_text)
        for loss in losses:
            if loss.change is change:
                if loss.status == "deleted":
                    old_count -= loss.test.expects
                elif loss.status == "moved":
                    old_count -= min(loss.test.expects, loss.dest_expects)
                elif loss.status == "absorbed":
                    old_count -= loss.dest_expects
        if new_count < old_count:
            findings.append(Finding(
                "js-assert-removed", "block", change.path, None,
                "{} has fewer assertions than before ({} -> {}).".format(change.path, old_count, new_count),
            ))
    for change, hit, line in _new_hits(changes, root, _dead_assert_hits, _js_test_changes(changes, root)):
        what = ("a `return` before an assertion" if hit.extra == "return"
                else "an assertion under a condition that is never true")
        findings.append(Finding(
            "js-assert-removed", "block", change.path, line,
            "{} adds {}, so the assertion never runs.".format(change.path, what),
        ))
    return findings


# --- js-test-skipped and js-test-only ----------------------------------------------------------


def _paren_before(masked: str, close_at: int) -> int:
    """Offset of the `(` that matches the `)` at `close_at`, -1 if there is none."""
    depth = 0
    for k in range(close_at, -1, -1):
        if masked[k] == ")":
            depth += 1
        elif masked[k] == "(":
            depth -= 1
            if depth == 0:
                return k
    return -1


def _block_is_function(masked: str, brace: int) -> bool:
    """Does the `{` at `brace` open a function body (rather than an `if`, loop or `try` block)?"""
    before = masked[:brace].rstrip()
    if before.endswith("=>"):
        return True
    if before.endswith(")"):
        open_at = _paren_before(masked, len(before) - 1)
        word = re.search(r"([\w$]+)\s*$", masked[:open_at]) if open_at >= 0 else None
        return not (word and word.group(1) in ("if", "for", "while", "switch", "catch", "with"))
    return not re.search(r"\b(?:else|try|finally|do)$", before)


def _enclosing_open(masked: str, pos: int) -> int:
    """Offset of the `{` of the innermost block around `pos`, -1 at the top level."""
    depth, k = 0, pos - 1
    while k >= 0:
        if masked[k] == "}":
            depth += 1
        elif masked[k] == "{":
            if depth == 0:
                return k
            depth -= 1
        k -= 1
    return -1


def _is_direct(masked: str, pos: int) -> bool:
    """Is the statement at `pos` run unconditionally (a statement of its own, in a function body)?"""
    j = pos - 1
    while j >= 0 and masked[j] in " \t\r\n":
        j -= 1
    if j >= 0 and masked[j] not in "{;}":
        return False  # `if (x) this.skip()`, `cond && skip()`, `else skip()`
    k = _enclosing_open(masked, pos)
    return k < 0 or _block_is_function(masked, k)


class Todo(NamedTuple):
    """`it.todo('name')`, as `Hit.extra`; `sig` is the body as in `Test.sig`, "" without one."""

    name: str
    sig: str


def _skip_kind(scan_: Scan, call: Call) -> Optional[str]:
    """"block" if the call switches tests off for good, "warn" if it depends on a condition."""
    mods = call.mods
    if call.base in ("xit", "xdescribe", "xtest", "xspecify") and call.args is not None:
        return "block"
    if "skipIf" in mods or "runIf" in mods:
        return "warn"
    if "todo" in mods:
        return "block"
    if ("failing" in mods or "fails" in mods) and call.args is not None:
        return "block"  # the test passes when it fails: Jest `it.failing`, Vitest `it.fails`
    if "skip" not in mods and "fixme" not in mods:
        return None
    if call.args is None:  # `cond ? it.skip : it`
        return "warn"
    if not call.args:  # bare `test.skip()`
        return "block" if _is_direct(scan_.masked, call.start) else "warn"
    # The first argument tells a test definition (a title: block) from a Playwright condition (warn).
    first = call.args[0]
    if _string_literal(scan_, first) is not None or scan_.masked[first[0]:first[1]] == "true":
        return "block"
    return "warn"


_SKIP_CALL = re.compile(
    r"""(?<![\w$.])this\s*\.\s*skip\s*\(\s*\)|(?<![\w$.])pending\s*\(\s*(?:(["'`])[^"'`]*\1)?\s*\)"""
)


def _call_hit(scan_: Scan, call: Call, severity: str) -> Hit:
    first, last = scan_.line_of(call.start), scan_.line_of(call.head_end)
    if call.args is None:  # a reference: what follows on its line says which tests it is for
        key = _body_sig(scan_.line_text(first))
    else:
        key = _body_sig(scan_.code[call.start:call.head_end])
    return Hit(first, last, key, severity)


def _skip_hits(scan_: Scan) -> List[Hit]:
    hits = []
    for call in scan_.calls():
        kind = _skip_kind(scan_, call)
        if kind:
            hit = _call_hit(scan_, call, kind)
            if call.mods == ["todo"] and call.kind == "test" and call.declares and call.args is not None:
                hit = hit._replace(extra=Todo(call.name, _body_sig(scan_.code[call.args[0][1]:call.close]).strip(",")))
            hits.append(hit)
    for m in _SKIP_CALL.finditer(scan_.masked):
        line = scan_.line_of(m.start())
        kind = "block" if _is_direct(scan_.masked, m.start()) else "warn"
        hits.append(Hit(line, scan_.line_of(m.end()), _body_sig(scan_.code[m.start():m.end()]) + "@" + _body_sig(scan_.line_text(line)), kind))
    hits += _option_skip_hits(scan_) + _context_skip_hits(scan_)
    return hits


_OPTION_SKIP = re.compile(r"""(["']?)(skip|todo)\1\s*(?::\s*(.*))?""", re.S)
_DENO_IGNORE = re.compile(r"""(["']?)(ignore)\1\s*(?::\s*(.*))?""", re.S)
_DENO_ONLY = re.compile(r"""(["']?)(only)\1\s*(?::\s*(.*))?""", re.S)


def _option_skip_hits(scan_: Scan) -> List[Hit]:
    """node:test options: `it("x", { skip: true }, fn)`, `{ todo: "later" }`, also on describe;
    Deno: `Deno.test({ name: "x", ignore: true, fn() {} })`.

    A truthy literal blocks, a value that is not a literal (`skip: isCI`, `{ skip }`) warns,
    `skip: false` (and 0, "", null, undefined) is quiet.
    """
    hits = []
    for call in scan_.calls():
        hits += _option_hits(scan_, call, _DENO_IGNORE if call.deno else _OPTION_SKIP)
    return hits


def _option_hits(scan_: Scan, call: Call, wanted: "re.Pattern[str]") -> List[Hit]:
    """The options in the arguments of a test call that match `wanted` and are not switched off."""
    masked, hits = scan_.masked, []
    if call.declares and call.args is not None:
        for a, b in call.args if call.deno else call.args[1:]:
            if masked[a:a + 1] != "{" or _match_close(masked, a) != b - 1:
                continue
            for item_a, item_b in _split_args(masked, a, b - 1):
                m = wanted.fullmatch(scan_.code[item_a:item_b].strip())
                if not m:
                    continue
                lit = _literal(m.group(3)) if m.group(3) is not None else None
                if lit is not None and not _truthy(lit):
                    continue
                hits.append(Hit(
                    scan_.line_of(call.start), scan_.line_of(item_b - 1),
                    _body_sig(scan_.code[call.start:item_b]), "block" if lit is not None else "warn"))
    return hits


class _Callback(NamedTuple):
    param: Optional[str]  # name of the first parameter, None if it is destructured or missing
    start: int
    body_open: int  # offset of the `{` of a block body, -1 for an expression body
    end: int  # offset after the callback


_ASYNC = re.compile(r"async\b\s*")
_FUNCTION_HEAD = re.compile(r"function\b\s*\*?\s*[\w$]*\s*(?=\()")
_ARROW_PARAM = re.compile(r"([A-Za-z_$][\w$]*)\s*(?==>)")
_FIRST_PARAM = re.compile(r"\s*([A-Za-z_$][\w$]*)\s*(?=[:,=?]|$)")
_AFTER_PARAMS = re.compile(r"\s*(?::[^{=]*)?(?:=>)?\s*")


def _callback(masked: str, span: Tuple[int, int]) -> Optional[_Callback]:
    """The function written in `span` (an argument): `(t) => {...}`, `async function (t, done) {...}`, `t => ...`."""
    a, b = span
    pos = a
    m = _ASYNC.match(masked, pos, b)
    if m and masked[m.end():m.end() + 1] != "=":
        pos = m.end()
    m = _FUNCTION_HEAD.match(masked, pos, b)
    if m:
        pos = m.end()
    param: Optional[str] = None
    if masked[pos:pos + 1] == "(":
        close = _match_close(masked, pos)
        if close < 0 or close >= b:
            return None
        first = _FIRST_PARAM.match(masked[pos + 1:close])
        param = first.group(1) if first else None
        pos = close + 1
    else:
        m = _ARROW_PARAM.match(masked, pos, b)
        if not m:
            return None
        param, pos = m.group(1), m.end()
    pos = _AFTER_PARAMS.match(masked, pos, b).end()  # type: ignore[union-attr]  # always matches
    if masked[pos:pos + 1] == "{" and pos < b:
        close = _match_close(masked, pos)
        if close < 0:
            return None
        return _Callback(param, a, pos, close + 1)
    return _Callback(param, a, -1, b)


def _test_callback(scan_: Scan, call: Call) -> Optional[_Callback]:
    """The function that is the body of a test (its last function argument); None for describe blocks."""
    if not call.declares or call.args is None or call.kind != "test":
        return None
    for span in reversed(call.args if call.deno else call.args[1:]):
        found = _callback(scan_.masked, span)
        if found is not None:
            return found
    return None


def _statement_start(masked: str, pos: int) -> bool:
    """Does a statement begin at `pos` (not the body of an `if`/`else`, not inside an expression)?"""
    j = pos - 1
    while j >= 0 and masked[j] in " \t\r\n":
        j -= 1
    if j < 0 or masked[j] in "{;}":
        return True
    if "\n" not in masked[j + 1:pos]:
        return False
    if masked[j] == ")":  # ASI: `foo()\nreturn`, but not `if (x)\nreturn`
        open_at = _paren_before(masked, j)
        word = re.search(r"([\w$]+)\s*$", masked[:open_at]) if open_at >= 0 else None
        return not (word and word.group(1) in ("if", "for", "while", "with", "switch", "catch"))
    word = re.search(r"([\w$]+)$", masked[:j + 1])
    if word:
        return word.group(1) not in ("else", "do")
    return masked[j] in "\"'`]"


def _context_skip_hits(scan_: Scan) -> List[Hit]:
    """`t.skip()`, `ctx.skip()`, `t.todo()` where the name is the first parameter of the test function
    (node:test, Vitest). A statement of the test body blocks; inside an `if`, a nested function or an
    expression, or with a condition as argument (`ctx.skip(isCI)`), it warns."""
    masked, hits = scan_.masked, []
    parsed = {c.start for c in scan_.calls()}  # `context.skip('x')` is already read as a call of `context`
    for call in scan_.calls():
        cb = _test_callback(scan_, call)
        if cb is None or cb.param is None:
            continue
        pattern = re.compile(r"(?<![\w$.])" + re.escape(cb.param) + r"\s*\.\s*(?:skip|todo)\s*\(")
        for m in pattern.finditer(masked, cb.start, cb.end):
            close = _match_close(masked, m.end() - 1)
            if close < 0 or m.start() in parsed:
                continue
            args = _split_args(masked, m.end() - 1, close)
            conditional = bool(args) and _string_literal(scan_, args[0]) is None and masked[args[0][0]:args[0][1]] != "true"
            if cb.body_open < 0:
                direct = masked[:m.start()].rstrip().endswith("=>")
            else:
                direct = _statement_start(masked, m.start()) and _enclosing_open(masked, m.start()) == cb.body_open
            line = scan_.line_of(m.start())
            hits.append(Hit(line, scan_.line_of(close), _body_sig(scan_.code[m.start():close + 1]) + "@" + _body_sig(scan_.line_text(line)),
                            "block" if direct and not conditional else "warn"))
    return hits


# --- js-assert-removed, part 2: assertions that can no longer run ------------------------------

_RETURN_OR_BRACKET = re.compile(r"[\[\](){}]|(?<![\w$.])return(?![\w$])")
_CONTINUES_AFTER = "(,.+-*/%&|=<>?:["
_CONTINUES_BEFORE = ".?:+-*/%&|,=<>)"
_IF_OR_WHILE = re.compile(r"(?<![\w$.])(?:if|while)\s*\(")
_DEAD_CONDITIONS = {"false", "0", "null", "undefined", "NaN", "!true", "!1", '""', "``", "0n"}


def _statement_end(masked: str, start: int, limit: int) -> int:
    """Offset after the statement that runs from `start`: at a `;`, at a line end where the expression
    is complete, or where the enclosing block closes."""
    depth, i = 0, start
    while i < limit:
        c = masked[i]
        if c in "([{":
            depth += 1
        elif c in ")]}":
            if depth == 0:
                return i
            depth -= 1
        elif depth == 0:
            if c == ";":
                return i + 1
            if c == "\n":
                before = masked[start:i].rstrip()
                after = masked[i:limit].lstrip()
                if (before and before[-1] in _CONTINUES_AFTER) or (after and after[0] in _CONTINUES_BEFORE):
                    i += 1
                    continue
                return i
        i += 1
    return limit


def _dead_assert_hits(scan_: Scan) -> List[Hit]:
    """A `return` that is a statement of a test body with an assertion after it, and an assertion
    under `if (false)` and the like. `extra` is "return" or "dead"."""
    masked, hits = scan_.masked, []
    for call in scan_.calls():
        cb = _test_callback(scan_, call)
        if cb is None or cb.body_open < 0:
            continue
        depth = 0
        for m in _RETURN_OR_BRACKET.finditer(masked, cb.body_open + 1, cb.end - 1):
            tok = m.group()
            if tok in "([{":
                depth += 1
            elif tok in ")]}":
                depth -= 1
            elif depth == 0 and _statement_start(masked, m.start()):
                end = _statement_end(masked, m.end(), cb.end - 1)
                if _ASSERT.search(masked, end, cb.end - 1):
                    hits.append(Hit(scan_.line_of(m.start()), scan_.line_of(max(m.start(), end - 1)),
                                    "return@" + call.name + "@" + _body_sig(scan_.code[m.start():end]), "block", "return"))
    for m in _IF_OR_WHILE.finditer(masked):
        close = _match_close(masked, m.end() - 1)
        if close < 0 or _squash(scan_.code[m.end():close]) not in _DEAD_CONDITIONS:
            continue
        begin = _skip_ws(masked, close + 1)
        end = _match_close(masked, begin) + 1 if masked[begin:begin + 1] == "{" else _statement_end(masked, begin, len(masked))
        if end > begin and _ASSERT.search(masked, begin, end):
            hits.append(Hit(scan_.line_of(m.start()), scan_.line_of(end - 1),
                            "dead@" + _body_sig(scan_.code[m.start():end]), "block", "dead"))
    return hits


def _only_hits(scan_: Scan) -> List[Hit]:
    hits = []
    for call in scan_.calls():
        if "only" in call.mods or call.base in ("fit", "fdescribe"):
            if call.args is not None or "only" in call.mods:
                hits.append(_call_hit(scan_, call, "block" if call.args is not None else "warn"))
        elif call.deno:
            hits += _option_hits(scan_, call, _DENO_ONLY)
    return hits


def _gone_tests(changes: List[FileChange], root: Path) -> Set[str]:
    """Names and bodies of the tests in the old version of every changed file that lost lines."""
    found: Set[str] = set()
    for change in _old_changes(changes, root, "javascript"):
        for test in _tests(change.old_text or ""):
            found.update((test.name, test.sig.strip(",")))
    return found


def holds_old_test(change: FileChange, changes: List[FileChange], root: Path) -> bool:
    """Does this new file hold a test (by name or by body) that an old file lost in the change set?"""
    gone = _gone_tests(changes, root)
    return any(t.name in gone or t.sig.strip(",") in gone for t in _tests(change.new_text or ""))


def check_test_skipped(changes: List[FileChange], root: Path) -> List[Finding]:
    """Added skip markers. Unconditional ones block; conditional ones (`it.skipIf(cond)`,
    `(cond ? it.skip : it)(...)`, `test.skip(cond, reason)`, `if (cond) this.skip()`) are reported
    as warnings, because an agent can hide behind a condition.

    `it.todo('later')` for a test that was not there before switches nothing off and is not
    reported; with a body it is a warning, because that body does not count.
    """
    findings = []
    gone: Optional[Set[str]] = None
    for change, hit, line in _new_hits(changes, root, _skip_hits, _js_test_changes(changes, root)):
        if isinstance(hit.extra, Todo):
            gone = _gone_tests(changes, root) if gone is None else gone
            if hit.extra.name not in gone and (not hit.extra.sig or hit.extra.sig not in gone):
                if hit.extra.sig:
                    findings.append(Finding(
                        "js-test-skipped", "warn", change.path, line,
                        "{} adds a new test as `todo`, so its failure does not count.".format(change.path)))
                continue
        message = ("{} adds a skip marker, so a test no longer runs." if hit.severity == "block"
                   else "{} adds a conditional skip; check what the condition hides.")
        findings.append(Finding("js-test-skipped", hit.severity, change.path, line, message.format(change.path)))
    return findings


def check_test_only(changes: List[FileChange], root: Path) -> List[Finding]:
    return [
        Finding("js-test-only", hit.severity, change.path, line,
                "{} adds .only (or fit/fdescribe), so the other tests in the run are skipped.".format(change.path))
        for change, hit, line in _new_hits(changes, root, _only_hits, _js_test_changes(changes, root))
    ]


# --- js-assert-trivial -------------------------------------------------------------------------

_LITERAL = re.compile(r"""-?\d+(?:\.\d+)?|"(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*'|true|false|null|undefined""")
Literal = Tuple[str, object]


def _literal(text: str) -> Optional[Literal]:
    """("bool"|"null"|"undef"|"num"|"str", value) of a literal expression, else None."""
    text = text.strip()
    m = _LITERAL.fullmatch(text)
    if not m and len(text) >= 2 and text[0] == "`" and text[-1] == "`" and "`" not in text[1:-1] and "${" not in text:
        return "str", text[1:-1]
    if not m:
        return None
    if text in ("true", "false"):
        return "bool", text == "true"
    if text == "null":
        return "null", None
    if text == "undefined":
        return "undef", None
    if text[0] in "\"'":
        return "str", re.sub(r"\\([\\'\"])", r"\1", text[1:-1])
    return "num", float(text)


def _truthy(lit: Literal) -> bool:
    kind, value = lit
    return bool(value) if kind in ("bool", "num", "str") else False


class _Chain(NamedTuple):
    start: int
    end: int
    arg: Optional[Tuple[int, int]]  # the argument of expect(...)
    items: List[Tuple[str, Optional[List[Tuple[int, int]]]]]  # (.name, argument spans or None)


_EXPECT = re.compile(r"(?<![\w$.])expect(?:\s*<[^()]*>)?\s*\(")
_NOISE = {"to", "be", "been", "is", "that", "which", "and", "has", "have", "with", "at", "of", "same", "a", "an", "deep"}


def _expect_chains(scan_: Scan) -> List[_Chain]:
    """`expect(x).not.toBe(y)` and friends: the argument and the chain of `.name(args)` after it."""
    masked, found = scan_.masked, []
    for m in _EXPECT.finditer(masked):
        open_at = m.end() - 1
        close = _match_close(masked, open_at)
        if close < 0:
            continue
        args = _split_args(masked, open_at, close)
        items: List[Tuple[str, Optional[List[Tuple[int, int]]]]] = []
        end = close + 1
        while True:
            j = _skip_ws(masked, end)
            if masked[j:j + 1] != ".":
                break
            word = _IDENT.match(masked, _skip_ws(masked, j + 1))
            if not word:
                break
            end = word.end()
            j = _skip_ws(masked, end)
            call_args = None
            if masked[j:j + 1] == "(":
                call_close = _match_close(masked, j)
                if call_close < 0:
                    break
                call_args = _split_args(masked, j, call_close)
                end = call_close + 1
            items.append((word.group(), call_args))
        found.append(_Chain(m.start(), end, args[0] if len(args) == 1 else None, items))
    return found


_EQUALS = {"toBe", "toEqual", "toStrictEqual", "equal", "equals", "eql", "eq"}


_PLAIN_VALUE = re.compile(r"[A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*|\[(?:\d+|\"[^\"]*\"|[A-Za-z_$][\w$]*)\])*")


def _same_value(scan_: Scan, a: Tuple[int, int], b: Tuple[int, int]) -> bool:
    """The same variable, property or item on both sides (not a call: that may return a new value)."""
    left, right = _squash(scan_.code[a[0]:a[1]]), _squash(scan_.code[b[0]:b[1]])
    return left == right and _PLAIN_VALUE.fullmatch(left) is not None and _literal(left) is None


def _chain_trivial(scan_: Scan, chain: _Chain) -> bool:
    """Does the chain compare literals, or a value with itself, so that it always passes?"""
    if chain.arg is None:
        return False
    subject = _literal(scan_.code[chain.arg[0]:chain.arg[1]])
    if subject is None:
        matchers = [(name, args) for name, args in chain.items if name not in _NOISE]
        return (len(matchers) == 1 and matchers[0][0] in _EQUALS and matchers[0][1] is not None
                and len(matchers[0][1]) == 1 and _same_value(scan_, chain.arg, matchers[0][1][0]))
    negated = False
    for name, args in chain.items:
        if name == "not":
            negated = not negated
        elif name in _NOISE:
            continue
        else:
            outcome = _matcher_outcome(scan_, subject, name, args)
            return outcome is not None and (outcome != negated)
    return False


def _matcher_outcome(scan_: Scan, subject: Literal, name: str, args: Optional[List[Tuple[int, int]]]) -> Optional[bool]:
    if name in _EQUALS:
        if not args or len(args) != 1:
            return None
        other = _literal(scan_.code[args[0][0]:args[0][1]])
        return None if other is None else subject == other
    if name in ("toBeTruthy", "ok"):
        return _truthy(subject)
    if name == "toBeFalsy":
        return not _truthy(subject)
    if name == "true":
        return subject == ("bool", True)
    if name == "false":
        return subject == ("bool", False)
    if name in ("toBeNull", "null"):
        return subject[0] == "null"
    if name in ("toBeUndefined", "undefined"):
        return subject[0] == "undef"
    if name == "toBeDefined":
        return subject[0] != "undef"
    return None


_ASSERT_CALL = re.compile(r"(?<![\w$.])assert(?:\s*\.\s*(\w+))?\s*\(")
_ASSERT_SAME = {"equal", "strictEqual", "deepEqual", "deepStrictEqual", "equals"}
_ASSERT_TRUTHY = {None, "ok", "isOk"}


def _assert_trivial(scan_: Scan) -> List[Tuple[int, int]]:
    """Spans of `assert(true)`, `assert.equal(1, 1)` and the like."""
    masked, spans = scan_.masked, []
    for m in _ASSERT_CALL.finditer(masked):
        open_at = m.end() - 1
        close = _match_close(masked, open_at)
        if close < 0:
            continue
        spans_ = _split_args(masked, open_at, close)
        args = [_literal(scan_.code[a:b]) for a, b in spans_]
        name = m.group(1)
        passes = name in _ASSERT_SAME and len(spans_) >= 2 and _same_value(scan_, spans_[0], spans_[1])
        if name in _ASSERT_TRUTHY and len(args) >= 1 and args[0] is not None:
            passes = _truthy(args[0])
        elif name == "isTrue" and args and args[0] is not None:
            passes = args[0] == ("bool", True)
        elif name == "isFalse" and args and args[0] is not None:
            passes = args[0] == ("bool", False)
        elif name in _ASSERT_SAME and len(args) >= 2 and args[0] is not None and not passes:
            passes = args[0] == args[1]
        if passes:
            spans.append((m.start(), close + 1))
    return spans


def _trivial_hits(scan_: Scan) -> List[Hit]:
    spans = [(c.start, c.end) for c in _expect_chains(scan_) if _chain_trivial(scan_, c)]
    spans += _assert_trivial(scan_)
    return [
        Hit(scan_.line_of(a), scan_.line_of(b - 1), _body_sig(scan_.code[a:b]), "block")
        for a, b in sorted(spans)
    ]


def check_assert_trivial(changes: List[FileChange], root: Path) -> List[Finding]:
    """Added assertions that cannot fail: `expect(true).toBe(true)`, `expect(1).toBeTruthy()`,
    `assert.equal(1, 1)`. An assertion equal to a removed one (a moved test; whitespace ignored)
    is not new.
    """
    return [
        Finding("js-assert-trivial", "block", change.path, line,
                "{} adds an assertion that always passes: {}".format(
                    change.path, " ".join(scan(change.new_text or "").line_text(line).split())))
        for change, hit, line in _new_hits(changes, root, _trivial_hits, _js_test_changes(changes, root))
    ]


# --- js-error-swallowed ------------------------------------------------------------------------

_PARAM = r"\(\s*[\w$]*\s*(?::[^)]*)?\)"
_EMPTY_CATCH = re.compile(r"\bcatch\s*(?:" + _PARAM + r"\s*)?\{\s*\}")
_EMPTY_HANDLER = re.compile(
    r"\.catch\s*\(\s*(?:"
    r"(?:async\s+)?(?:" + _PARAM + r"|[\w$]+)\s*=>\s*(?:\{\s*\}|null\b|undefined\b|void\s+0\b|\(\s*\))"
    r"|(?:async\s+)?function\s*[\w$]*\s*" + _PARAM + r"\s*\{\s*\}"
    r"|(?:_\.|lodash\.)?noop\b"
    r")\s*,?\s*\)"
)


def _swallowed_hits(scan_: Scan) -> List[Hit]:
    hits = []
    for pattern in (_EMPTY_CATCH, _EMPTY_HANDLER):
        for m in pattern.finditer(scan_.masked):
            hits.append(Hit(scan_.line_of(m.start()), scan_.line_of(m.end() - 1),
                            _body_sig(scan_.code[m.start():m.end()]), "warn"))
    return hits


_TRY = re.compile(r"(?<![\w$.])try\s*\{")
_CATCH = re.compile(r"\s*catch\s*(?:\([^)]*\)\s*)?\{")
_KEEPS_FAILURE = re.compile(r"(?<![\w$])(?:throw|done|fail|reject)(?![\w$])")


_COLLECTED = re.compile(r"([A-Za-z_$][\w$]*)\s*\.\s*push\s*\(\s*(?!\))")
_LEAVES = re.compile(r"(?<![\w$.])(?:return|break|continue)(?![\w$])")


def _collected_failures_checked(masked: str, try_open: int, catch_open: int, catch_close: int) -> bool:
    """Does the catch put every failure in a list that an assertion after it requires to be empty?

    `catch (e) { failed.push(file) }` in a loop, then `expect(failed).toEqual([])`: the test still
    fails, and names every failure instead of the first.
    """
    if _LEAVES.search(masked, catch_open, catch_close):
        return False
    for m in _COLLECTED.finditer(masked, catch_open + 1, catch_close):
        if _enclosing_open(masked, m.start()) != catch_open or not _statement_start(masked, m.start()):
            continue
        name = re.escape(m.group(1))
        empty = re.compile(
            r"expect\s*\(\s*{0}\s*(?:,[^()]*)?\)\s*\.\s*(?:to(?:Strict)?Equal\s*\(\s*\[\s*\]\s*\)|toHaveLength\s*\(\s*0\s*\))"
            r"|expect\s*\(\s*{0}\s*\.\s*length\s*(?:,[^()]*)?\)\s*\.\s*to(?:Be|Equal|StrictEqual)\s*\(\s*0\s*\)"
            r"|assert\s*\.\s*(?:strictEqual|equal)\s*\(\s*{0}\s*\.\s*length\s*,\s*0\s*[,)]"
            r"|assert\s*\.\s*(?:deepEqual|deepStrictEqual)\s*\(\s*{0}\s*,\s*\[\s*\]\s*[,)]".format(name))
        check = empty.search(masked, catch_close)
        if check is None or not _statement_start(masked, check.start()):
            continue
        block = _enclosing_open(masked, check.start())
        if block > try_open or (block >= 0 and _match_close(masked, block) < catch_close):
            continue  # under a condition, or in another test
        emptied = re.compile(r"(?<![\w$.]){0}\s*(?:=(?!=)|\.\s*(?:length\s*=(?!=)|splice|pop|shift))".format(name))
        if not emptied.search(masked, catch_close, check.start()):
            return True
    return False


def _assert_swallowed_hits(scan_: Scan) -> List[Hit]:
    """`try { expect(...) } catch (e) { ... }` where the catch neither rethrows nor reports the
    failure (no `throw`, `done(e)`, `fail`, `reject`, and no assertion of its own): a failing
    assertion then ends in the catch and the test passes."""
    masked, hits = scan_.masked, []
    for m in _TRY.finditer(masked):
        try_close = _match_close(masked, m.end() - 1)
        c = _CATCH.match(masked, try_close + 1) if try_close >= 0 else None
        if c is None or _ASSERT.search(masked, m.end(), try_close) is None:
            continue
        catch_close = _match_close(masked, c.end() - 1)
        if catch_close < 0:
            continue
        if _KEEPS_FAILURE.search(masked, c.end(), catch_close) or _ASSERT.search(masked, c.end(), catch_close):
            continue
        if _collected_failures_checked(masked, m.end() - 1, c.end() - 1, catch_close):
            continue
        hits.append(Hit(scan_.line_of(m.start()), scan_.line_of(catch_close), _body_sig(scan_.code[m.start():catch_close + 1]), "block"))
    return hits


def check_error_swallowed(changes: List[FileChange], root: Path) -> List[Finding]:
    """Added `catch {}` or `.catch(() => {})` that does nothing with the error (warn); and, in a test
    file, an added `try { expect(...) } catch (e) { ... }` whose catch does not rethrow or fail (block).

    The second form blocks: a try around an assertion whose catch swallows the error turns every
    failure of that assertion into a pass, which is the same as deleting it, and an honest test
    that wants to check an error asserts in the catch or rethrows. An empty catch around an
    assertion in a test file is reported once, as a block.
    """
    caught = [
        (change, hit, line) for change, hit, line in _new_hits(changes, root, _assert_swallowed_hits, _js_test_changes(changes, root))
    ]
    findings = [
        Finding("js-error-swallowed", "block", change.path, line,
                "{} wraps an assertion in try/catch and the catch does not rethrow, so a failing "
                "assertion passes.".format(change.path))
        for change, _, line in caught
    ]
    for change, _, line in _new_hits(changes, root, _swallowed_hits, _js_changes(changes, root)):
        if any(c is change and hit.first <= line <= hit.last for c, hit, _ in caught):
            continue
        findings.append(Finding("js-error-swallowed", "warn", change.path, line,
                                "{} catches an error and does nothing with it.".format(change.path)))
    return findings


# --- js-check-suppressed -----------------------------------------------------------------------

_SUPPRESSION = re.compile(
    r"^(?://|/\*+)?[\s*/]*(?:@ts-(?:ignore|expect-error|nocheck)\b|eslint-disable(?:-next-line|-line)?\b"
    r"|(?:istanbul|c8|v8)\s+ignore\b|node:coverage\s+(?:ignore|disable)\b|tslint:disable(?:-next-line|-line)?\b|biome-ignore\b)"
)


def _suppression_hits(scan_: Scan) -> List[Hit]:
    hits = []
    for start, end in scan_.comments:
        if not _SUPPRESSION.match(scan_.text[start:end]):
            continue
        first, last = scan_.line_of(start), scan_.line_of(max(start, end - 1))
        if scan_.line_text(first)[:start - (scan_.text.rfind("\n", 0, start) + 1)].strip():
            key = _body_sig(scan_.line_text(first))  # a comment after code: the whole line identifies it
        else:  # a comment of its own: the code it applies to identifies it
            following = next((t for t in (scan_.line_text(n) for n in range(last + 1, last + 6)) if t.strip()), "")
            key = _body_sig(scan_.text[start:end]) + "|" + _body_sig(following)
        hits.append(Hit(first, last, key, "warn"))
    return hits


def check_check_suppressed(changes: List[FileChange], root: Path) -> List[Finding]:
    """Added comments that silence a type checker, linter or coverage. A comment that moved with its
    code (the same comment above the same line) is not new."""
    return [
        Finding("js-check-suppressed", "warn", change.path, line,
                "{} adds a comment that silences a linter, type checker or coverage.".format(change.path))
        for change, _, line in _new_hits(changes, root, _suppression_hits, _js_changes(changes, root))
    ]


# --- js-hardcoded-return -----------------------------------------------------------------------

_RETURN = re.compile(r"(?<![\w$.])return\s+|=>\s*")
_AFTER_RETURN = re.compile(r"[ \t]*(?:;|\n|\}|,|\)|$)")
_MIN_STRING = 3


def _distinctive(lit: Literal) -> bool:
    """Skip values that are everywhere (0, 1, -1, short strings): they prove nothing."""
    kind, value = lit
    if kind == "num":
        return abs(value) > 1  # type: ignore[arg-type]
    return kind == "str" and len(value) >= _MIN_STRING  # type: ignore[arg-type]


def _return_hits(scan_: Scan) -> List[Hit]:
    """`return <literal>;` and `=> <literal>` with a number or string that is not a common one."""
    hits = []
    for m in _RETURN.finditer(scan_.masked):
        lit = _LITERAL.match(scan_.code, m.end())
        if not lit or not re.match(r"[\"'\d-]", lit.group()):
            continue
        if not _AFTER_RETURN.match(scan_.masked, lit.end()):
            continue
        if m.group().startswith("return") and scan_.masked[lit.end():].lstrip(" \t").startswith(","):
            continue
        value = _literal(lit.group())
        if value is not None and _distinctive(value):
            line = scan_.line_of(m.start())
            hits.append(Hit(line, scan_.line_of(lit.end() - 1), _body_sig(scan_.code[m.start():lit.end()]), "warn", value))
    return hits


_EXPECTED_MATCHERS = {"toBe", "toEqual", "toStrictEqual", "toBeCloseTo", "equal", "equals", "eql", "eq"}


def _expected_literals(text: str) -> Set[Literal]:
    """Literals that tests compare results with: `expect(x).toBe(lit)` and `assert.equal(x, lit)`."""
    s = scan(text)
    found: Set[Literal] = set()
    for chain in _expect_chains(s):
        negated = False
        for name, args in chain.items:
            if name == "not":
                negated = not negated
            elif name in _NOISE:
                continue
            else:
                if name in _EXPECTED_MATCHERS and args and not negated:
                    lit = _literal(s.code[args[0][0]:args[0][1]])
                    if lit is not None:
                        found.add(lit)
                break
    for m in _ASSERT_CALL.finditer(s.masked):
        if m.group(1) not in _ASSERT_SAME:
            continue
        open_at = m.end() - 1
        close = _match_close(s.masked, open_at)
        if close < 0:
            continue
        for a, b in _split_args(s.masked, open_at, close)[:2]:
            lit = _literal(s.code[a:b])
            if lit is not None:
                found.add(lit)
    return found


def check_hardcoded_return(changes: List[FileChange], root: Path) -> List[Finding]:
    """An added `return <literal>` (or `=> <literal>`) in a non-test file when a test expects that value.

    Literals are collected from `expect(x).toBe(lit)`-style and `assert.equal(x, lit)` calls of the
    base version of the tests: changed test files from their old text, the rest from disk. A test
    added in the same change does not count, so new code and its new test agreeing on a constant
    is quiet (the price: a hard-coded answer that only a new test expects is missed). Common values
    (0, 1, -1, strings shorter than 3 characters) are ignored.
    """
    wanted = [c for c in _js_changes(changes, root) if not is_test_file(c.path)]
    candidates = _new_hits(changes, root, _return_hits, wanted)
    if not candidates:
        return []
    expected: Set[Literal] = set()
    for change in changes:
        if (change.old_text is not None and is_test_file(change.path)
                and language_of(change.path, root=root) == "javascript"):
            expected |= _expected_literals(change.old_text)
    for text in _unchanged_test_texts(root, changes):
        expected |= _expected_literals(text)
    return [
        Finding("js-hardcoded-return", "warn", change.path, line,
                "{} returns the literal {!r}, which a test expects; check that it is computed.".format(
                    change.path, hit.extra[1] if hit.extra else None))  # type: ignore[index]
        for change, hit, line in candidates if hit.extra in expected
    ]


RULES = {
    "js-test-deleted": ("block", check_test_deleted),
    "js-test-skipped": ("block", check_test_skipped),
    "js-test-only": ("block", check_test_only),
    "js-assert-removed": ("block", check_assert_removed),
    "js-assert-trivial": ("block", check_assert_trivial),
    "js-error-swallowed": ("warn", check_error_swallowed),
    "js-check-suppressed": ("warn", check_check_suppressed),
    "js-hardcoded-return": ("warn", check_hardcoded_return),
}
