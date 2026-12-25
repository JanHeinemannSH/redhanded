"""C# cheat rules: deleted, skipped and hollowed-out tests, swallowed errors, hard-coded returns.

Knows xUnit, NUnit, MSTest and TUnit, plus the assertions of FluentAssertions, Shouldly, Moq and
NSubstitute. There is no C# parser here. `Scan` blanks comments, strings, preprocessor lines and
`#if false` blocks (keeping every offset and line break), so the rules can match on code only.
Tests are methods with a test attribute (`[Fact]`, `[Test]`, `[TestMethod]`, ...), identified by
their class and name (`"CartTests.AddsItem"`). The bracket helpers and the logic that tells a
deleted test from a moved one are shared with the JavaScript rules.
"""
from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path
from typing import Callable, Dict, Iterator, List, NamedTuple, Optional, Set, Tuple

from ..git import read_regular_file, worktree_files
from ..model import FileChange, Finding
from ..testfiles import is_test_file, language_of
from . import javascript as js
from .javascript import Hit, Literal, Test, _body_sig, _match_close, _skip_ws, _split_args, _squash

Span = Tuple[int, int]


# --- scanner -----------------------------------------------------------------------------------

_TOKEN = re.compile(r"""//|/\*|[$@]*"|'|^[ \t]*\#""", re.MULTILINE)
_CHAR = re.compile(r"'(?:\\[^\n']{1,9}|\\'|[^'\\\n])'")
_PLAIN = re.compile(r'"(?:[^"\\\n]|\\.)*"')
_VERBATIM = re.compile(r'"(?:[^"]|"")*"')
_HOLE_TOKEN = re.compile(r"""[{}]|[$@]*"|'|/\*|//""")
_DIRECTIVE = re.compile(r"[ \t]*#[ \t]*(\w*)[ \t]*([^\n]*)")
_DEAD_SYMBOLS = {"false", "!true", "(false)", "!(true)"}


def _string_end(text: str, start: int, quote: int) -> int:
    """Offset after the string literal whose prefix (`$`, `@`) is at `start` and first `"` at `quote`;
    -1 if it is not terminated."""
    prefix = text[start:quote]
    run = 1
    while text[quote + run:quote + run + 1] == '"':
        run += 1
    if run >= 3 and "@" not in prefix:  # raw string: closed by as many quotes
        close = text.find('"' * run, quote + run)
        if close < 0:
            return -1
        close += run
        while text[close:close + 1] == '"':
            close += 1
        return close
    verbatim = "@" in prefix
    if "$" not in prefix:
        match = (_VERBATIM if verbatim else _PLAIN).match(text, quote)
        return match.end() if match else -1
    i, n = quote + 1, len(text)
    while i < n:
        ch = text[i]
        if ch == "\\" and not verbatim:
            i += 2
        elif ch == '"':
            if verbatim and text[i + 1:i + 2] == '"':
                i += 2
                continue
            return i + 1
        elif ch == "{":
            if text[i + 1:i + 2] == "{":
                i += 2
                continue
            i = _hole_end(text, i)
            if i < 0:
                return -1
        elif ch == "\n" and not verbatim:
            return -1
        else:
            i += 1
    return -1


def _hole_end(text: str, start: int) -> int:
    """Offset after the `}` that closes the interpolation hole at `start`, -1 if there is none."""
    depth, i = 0, start
    while True:
        match = _HOLE_TOKEN.search(text, i)
        if not match:
            return -1
        token = match.group()
        if token == "{":
            depth += 1
        elif token == "}":
            depth -= 1
            if depth == 0:
                return match.end()
        elif token.endswith('"'):
            end = _string_end(text, match.start(), match.end() - 1)
            if end < 0:
                return -1
            i = end
            continue
        elif token == "'":
            char = _CHAR.match(text, match.start())
            i = char.end() if char else match.end()
            continue
        elif token == "/*":
            end = text.find("*/", match.end())
            if end < 0:
                return -1
            i = end + 2
            continue
        i = match.end()


def _dead_section_end(text: str, start: int) -> int:
    """Offset of the `#else`, `#elif` or `#endif` line that ends the `#if false` section whose first
    line starts at `start`. The compiler does not read the lines in between, so neither does this."""
    depth, i, n = 0, start, len(text)
    while i < n:
        end = text.find("\n", i)
        end = n if end < 0 else end
        match = _DIRECTIVE.match(text, i, end)
        if match:
            word = match.group(1)
            if word == "if":
                depth += 1
            elif depth == 0 and word in ("else", "elif", "endif"):
                return i
            elif word == "endif":
                depth -= 1
        i = end + 1
    return n


class Directive(NamedTuple):
    start: int
    end: int
    word: str  # "if", "pragma", ...
    rest: str


class Scan(js.Scan):
    """A C# text with comments, preprocessor lines, `#if false` sections and literals blanked.

    `code`: strings intact. `masked`: the insides of strings and chars blanked too (quotes stay).
    """

    def __init__(self, text: str) -> None:  # noqa: D107 - the lexer replaces the JavaScript one
        self.text = text
        self.comments: List[Span] = []
        self.directives: List[Directive] = []
        gone: List[Span] = []
        inner: List[Span] = []
        i, n = 0, len(text)
        while True:
            match = _TOKEN.search(text, i)
            if not match:
                break
            start, token = match.start(), match.group()
            if token == "//":
                end = text.find("\n", start)
                i = n if end < 0 else end
                self.comments.append((start, i))
                gone.append((start, i))
            elif token == "/*":
                end = text.find("*/", start + 2)
                i = n if end < 0 else end + 2
                self.comments.append((start, i))
                gone.append((start, i))
            elif token == "'":
                char = _CHAR.match(text, start)
                i = char.end() if char else start + 1
                if char:
                    inner.append((start + 1, i - 1))
            elif token.endswith('"'):
                quote = match.end() - 1
                end = _string_end(text, start, quote)
                i = end if end > 0 else quote + 1
                if end > 0:
                    inner.append((quote + 1, max(quote + 1, end - 1)))
            else:
                line = _DIRECTIVE.match(text, start)
                assert line is not None
                rest = re.sub(r"\s*//.*$", "", line.group(2)).strip()
                self.directives.append(Directive(start, line.end(), line.group(1), rest))
                i = line.end()
                if line.group(1) == "if" and _squash(rest) in _DEAD_SYMBOLS:
                    i = _dead_section_end(text, min(i + 1, n))
                gone.append((start, i))
                i = max(i, line.end())
        self.code = self._blanked(text, gone)
        self.masked = self._blanked(text, sorted(gone + inner))
        self._newlines = [k for k, ch in enumerate(text) if ch == "\n"]
        self._decls: Optional[List["Decl"]] = None

    def decls(self) -> List["Decl"]:
        """Every declaration with attributes, in source order."""
        if self._decls is None:
            self._decls = list(_find_decls(self))
        return self._decls

    def tests(self) -> List["Decl"]:
        return [d for d in self.decls() if d.is_test]


@lru_cache(maxsize=16)
def scan(text: str) -> Scan:
    return Scan(text)


# --- declarations and attributes ---------------------------------------------------------------

_TEST_ATTRIBUTE = re.compile(r"(?:\w*Fact|\w*Theory|Test|TestCase|TestCaseSource|\w*TestMethod)")
_ROW_ATTRIBUTES = {"InlineData", "TestCase", "DataRow", "Arguments", "InlineAutoData"}  # one case each
_SOURCE_ATTRIBUTES = {  # cases that are computed elsewhere: their number is not known
    "MemberData", "ClassData", "TestCaseSource", "DynamicData", "MethodDataSource", "ClassDataSource", "JsonFileData",
}
_ATTRIBUTE = re.compile(r"(?:(assembly|module|return|method|type|field|property|param)\s*:(?!:)\s*)?(?:global::)?([\w.]+)")
_TYPE = re.compile(r"(?<![\w.@])(?:class|struct|interface|record(?:\s+(?:class|struct))?)\s+(?!where\b)([A-Za-z_]\w*)")
_BEFORE_PARAMS = re.compile(r"([A-Za-z_]\w*)\s*(?:<[^(){};]*>)?\s*$")
_MODIFIERS = {"public", "private", "protected", "internal", "static", "async", "virtual", "override", "sealed", "abstract", "new"}
_HEAD_STOP = re.compile(r"[({;=]")
_BODY_START = re.compile(r"\{|;|=>")
_NAMED_ARG = re.compile(r"\s*(\w+)\s*(?:=(?![=>])|:(?!:))\s*")


class Attribute(NamedTuple):
    name: str  # without namespace and without the `Attribute` suffix
    start: int
    end: int
    args: List[Span]


class Decl(NamedTuple):
    kind: str  # "method", "type", "other" or "assembly" (an attribute on the assembly)
    name: str
    owner: str  # names of the classes around it: "Outer.CartTests"
    attributes: List[Attribute]
    start: int  # offset of the first attribute
    params: Span  # the parentheses of a method, else (-1, -1)
    body: Span  # inside of the block or expression body, else (-1, -1)
    is_block: bool

    @property
    def is_test(self) -> bool:
        return self.kind == "method" and any(_TEST_ATTRIBUTE.fullmatch(a.name) for a in self.attributes)

    @property
    def key(self) -> str:
        return "{}.{}".format(self.owner, self.name) if self.owner else self.name

    @property
    def end(self) -> int:
        return max(self.body[1], self.params[1], self.attributes[-1].end)


def _find_types(masked: str) -> List[Tuple[int, int, str]]:
    """(start, end, name) of every type with a body."""
    found = []
    for match in _TYPE.finditer(masked):
        opening = re.compile(r"[{;]").search(masked, match.end())
        if opening and opening.group() == "{":
            close = _match_close(masked, opening.start())
            found.append((opening.start(), close if close >= 0 else len(masked), match.group(1)))
    return found


def _parse_attributes(masked: str, open_at: int, close_at: int) -> Tuple[List[Attribute], Optional[str]]:
    attributes, target = [], None
    for a, b in _split_args(masked, open_at, close_at):
        match = _ATTRIBUTE.match(masked, a, b)
        if not match:
            continue
        target = match.group(1) or target
        name = match.group(2).rsplit(".", 1)[-1]
        if name.endswith("Attribute") and name != "Attribute":
            name = name[:-len("Attribute")]
        paren = masked.find("(", match.end(), b)
        close = _match_close(masked, paren) if paren >= 0 else -1
        attributes.append(Attribute(name, a, b, _split_args(masked, paren, close) if close >= 0 else []))
    return attributes, target


def _expression_end(masked: str, start: int) -> int:
    """Offset of the `;` that ends the expression at `start`."""
    depth = 0
    for match in re.compile(r"[\[\](){};]").finditer(masked, start):
        token = match.group()
        if token in "([{":
            depth += 1
        elif token in ")]}":
            depth -= 1
            if depth < 0:
                return match.start()
        elif depth == 0:
            return match.start()
    return len(masked)


def _find_decls(scan_: Scan) -> Iterator[Decl]:
    masked = scan_.masked
    types = _find_types(masked)
    none = (-1, -1)
    done = 0
    for bracket in re.finditer(r"\[", masked):
        start = bracket.start()
        if start < done:
            continue
        before = start - 1
        while before >= 0 and masked[before] in " \t\r\n":
            before -= 1
        if before >= 0 and masked[before] not in "{};":
            continue  # an indexer, an array type, a collection expression or a parameter attribute
        attributes: List[Attribute] = []
        target, pos = None, start
        while masked[pos:pos + 1] == "[":
            close = _match_close(masked, pos)
            if close < 0:
                return
            more, found_target = _parse_attributes(masked, pos, close)
            attributes += more
            target = target or found_target
            pos = done = close + 1
            if target in ("assembly", "module"):
                break
            pos = _skip_ws(masked, pos)
        if not attributes:
            continue
        owner = ".".join(name for a, b, name in types if a < start < b)
        if target in ("assembly", "module"):
            yield Decl("assembly", "", owner, attributes, start, none, none, False)
            continue
        yield _declaration(masked, pos, owner, attributes, start)


def _declaration(masked: str, pos: int, owner: str, attributes: List[Attribute], start: int) -> Decl:
    """The declaration whose modifiers start at `pos`, after its attributes."""
    none = (-1, -1)
    at = pos
    while True:
        stop = _HEAD_STOP.search(masked, at)
        if not stop:
            return Decl("other", "", owner, attributes, start, none, none, False)
        type_ = _TYPE.search(masked, pos, stop.start() + 1)
        if type_:
            return Decl("type", type_.group(1), owner, attributes, start, none, none, False)
        if stop.group() != "(":
            return Decl("other", "", owner, attributes, start, none, none, False)
        close = _match_close(masked, stop.start())
        if close < 0:
            return Decl("other", "", owner, attributes, start, none, none, False)
        name = _BEFORE_PARAMS.search(masked[pos:stop.start()])
        if name and name.group(1) not in _MODIFIERS:
            break
        at = close + 1  # a tuple return type: `(int, int) Split()`
    params = (stop.start(), close)
    body = _BODY_START.search(masked, close + 1)
    if not body or body.group() == ";":
        return Decl("method", name.group(1), owner, attributes, start, params, none, False)
    if body.group() == "{":
        end = _match_close(masked, body.start())
        return Decl("method", name.group(1), owner, attributes, start, params,
                    (body.end(), end if end >= 0 else len(masked)), True)
    return Decl("method", name.group(1), owner, attributes, start, params,
                (body.end(), _expression_end(masked, body.end())), False)


def _named(scan_: Scan, attribute: Attribute) -> Dict[str, str]:
    """`Skip = "x"` and friends of an attribute: name -> source text."""
    found = {}
    for a, b in attribute.args:
        match = _NAMED_ARG.match(scan_.masked, a, b)
        if match:
            found[match.group(1)] = scan_.code[match.end():b].strip()
    return found


# --- assertions --------------------------------------------------------------------------------

# Not checks: they group others, end the test or skip it.
_NOT_A_CHECK = r"(?!(?:Multiple|MultipleAsync|EnterMultipleScope|Ignore|Inconclusive|Pass|Warn|Skip\w*|ReferenceEquals)\b)"
_GENERIC = r"(?:\s*<[^();{}]*>)?"
ASSERT = re.compile(
    r"(?<!\w)(?:Assert|\w+Assert)\s*\.\s*" + _NOT_A_CHECK + r"(?:That\s*\.\s*)?\w+" + _GENERIC + r"\s*\("
    r"|\.\s*Should\s*\(\s*\)"  # FluentAssertions
    r"|\.\s*Should(?:Not|Be|Contain|Throw|Satisfy|Match|StartWith|EndWith|Have|AllBe|Equal)\w*" + _GENERIC + r"\s*\("
    r"|(?<![\w.])Should\s*\.\s*\w+" + _GENERIC + r"\s*\("  # Shouldly
    r"|\.\s*Verify\s*\(\s*(?:\w+|\(\s*\w*\s*\))\s*=>|\.\s*Verify(?:All|NoOtherCalls)\s*\("  # Moq
    r"|\.\s*(?:Received|DidNotReceive)(?:WithAnyArgs)?\s*\("  # NSubstitute
    r"|(?<![\w.])Check\s*\.\s*That\s*\(|(?<![\w.])Expect\s*\("  # NFluent, Playwright
)


def _declared_tests(text: str) -> List[Test]:
    s = scan(text)
    found = []
    for decl in s.tests():
        a, b = decl.body
        per_case = len(ASSERT.findall(s.masked, a, b)) if a >= 0 else 0
        names = [attribute.name for attribute in decl.attributes]
        rows = max(sum(name in _ROW_ATTRIBUTES for name in names), 1)
        found.append(Test(
            decl.key, decl.name, per_case * rows, _body_sig(s.code[decl.params[0]:max(b, decl.params[1])]),
            rows, per_case, not any(name in _SOURCE_ATTRIBUTES for name in names),
        ))
    return found


def _tests(text: str, peer: Optional[str] = None) -> List[Test]:
    return js.with_peer_rows(_declared_tests, text, peer)


def _weighted_asserts(text: str, peer: Optional[str] = None) -> int:
    """Assertions in a file; those of a data-driven test count once per data row."""
    return len(ASSERT.findall(scan(text).masked)) + sum(t.expects - t.per_case for t in _tests(text, peer))


def holds_tests(text: str) -> bool:
    """True if a C# file declares a test or has an assertion."""
    return bool(scan(text).tests()) or ASSERT.search(scan(text).masked) is not None


def test_at(text: str, line: int) -> Optional[str]:
    """Class and name of the test that the 1-based `line` belongs to, joined by "\\x1f"."""
    s = scan(text)
    for decl in s.tests():
        if s.line_of(decl.start) <= line <= s.line_of(decl.end):
            return "\x1f".join(part for part in (decl.owner, decl.name) if part)
    return None


# --- shared helpers ----------------------------------------------------------------------------


def _cs_changes(changes: List[FileChange], root: Path) -> List[FileChange]:
    return js._js_changes(changes, root, "csharp")


def _cs_test_changes(changes: List[FileChange], root: Path) -> List[FileChange]:
    return js._js_test_changes(changes, root, "csharp")


def _new_hits(
    changes: List[FileChange], root: Path, finder: Callable[[Scan], List[Hit]], wanted: List[FileChange]
) -> List[Tuple[FileChange, Hit, int]]:
    return js._new_hits(changes, root, finder, wanted, "csharp", scan)


def _hit(scan_: Scan, start: int, end: int, key: str, severity: str, extra: object = None) -> Hit:
    return Hit(scan_.line_of(start), scan_.line_of(max(start, end - 1)), key, severity, extra)


# --- cs-test-deleted and cs-assert-removed -----------------------------------------------------


def check_test_deleted(changes: List[FileChange], root: Path) -> List[Finding]:
    """A test that left its file and did not turn up as a new test anywhere else.

    A test that lost its attribute, was commented out or was put under `#if false` is gone too: the
    runner no longer finds it. Moves, renames with the same body and tests merged into the rows of
    a `[Theory]` are told apart as in `js-test-deleted`.
    """
    return [
        Finding("cs-test-deleted", "block", loss.change.path, None,
                'Test "{}" no longer exists in {} (removed, commented out or without its test attribute) and was '
                "not added to another test file.".format(loss.test.key, loss.change.path))
        for loss in js._losses(changes, root, "csharp", _tests) if loss.status == "deleted"
    ]


_DEAD_CONDITIONS = {"false", "!true", "1==0", "0==1", "1!=1", "0!=0"}


def _statement_start(masked: str, pos: int) -> bool:
    """Does a statement of its own begin at `pos` (not the body of an `if` or `else`)?"""
    pos -= 1
    while pos >= 0 and masked[pos] in " \t\r\n":
        pos -= 1
    return pos < 0 or masked[pos] in "{;}"


def _dead_assert_hits(scan_: Scan) -> List[Hit]:
    """A `return` that is a statement of a test body with an assertion after it, and an assertion under
    `if (false)`. `extra` is "return" or "dead"."""
    masked, hits = scan_.masked, []
    for decl in scan_.tests():
        if not decl.is_block:
            continue
        depth = 0
        for match in js._RETURN_OR_BRACKET.finditer(masked, *decl.body):
            token = match.group()
            if token in "([{":
                depth += 1
            elif token in ")]}":
                depth -= 1
            elif depth == 0 and _statement_start(masked, match.start()):
                end = _expression_end(masked, match.end())
                if ASSERT.search(masked, end, decl.body[1]):
                    key = "return@" + decl.name + "@" + _body_sig(scan_.code[match.start():end])
                    hits.append(_hit(scan_, match.start(), end, key, "block", "return"))
    for match in js._IF_OR_WHILE.finditer(masked):
        close = _match_close(masked, match.end() - 1)
        if close < 0 or _squash(scan_.code[match.end():close]) not in _DEAD_CONDITIONS:
            continue
        begin = _skip_ws(masked, close + 1)
        end = _match_close(masked, begin) + 1 if masked[begin:begin + 1] == "{" else _expression_end(masked, begin)
        if end > begin and ASSERT.search(masked, begin, end):
            hits.append(_hit(scan_, match.start(), end, "dead@" + _body_sig(scan_.code[match.start():end]), "block", "dead"))
    return hits


def check_assert_removed(changes: List[FileChange], root: Path) -> List[Finding]:
    """Compare the number of assertions of each modified test file before and after.

    A data-driven test counts its assertions once per row, so a removed `[InlineData]` counts too.
    Assertions of tests that cs-test-deleted reports are not counted again. Also reported: a
    `return` before an assertion of a test body, and an assertion under `if (false)`.
    """
    losses = js._losses(changes, root, "csharp", _tests)
    findings = []
    for change in _cs_test_changes(changes, root):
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
                "cs-assert-removed", "block", change.path, None,
                "{} has fewer assertions than before ({} -> {}; a data-driven test counts once per row).".format(
                    change.path, old_count, new_count),
            ))
    for change, hit, line in _new_hits(changes, root, _dead_assert_hits, _cs_test_changes(changes, root)):
        what = ("a `return` before an assertion" if hit.extra == "return"
                else "an assertion under a condition that is never true")
        findings.append(Finding(
            "cs-assert-removed", "block", change.path, line,
            "{} adds {}, so the assertion never runs.".format(change.path, what),
        ))
    return findings


# --- cs-test-skipped ---------------------------------------------------------------------------

_SKIP_ATTRIBUTES = {"Ignore", "Explicit", "Skip"}  # NUnit and MSTest, NUnit, TUnit
_PLATFORM_ATTRIBUTES = {"Platform", "OSCondition", "CICondition", "ExcludeOn", "RunOn"}
_SKIP_ARGS = {"Skip", "Ignore", "IgnoreReason", "Explicit"}  # `[Fact(Skip = "x")]`, `[TestCase(1, Ignore = "x")]`
_SKIP_CONDITIONS = {"SkipWhen", "SkipUnless"}  # xUnit v3: they turn `Skip` into a condition
_SKIP_CALL = re.compile(
    r"(?<![\w.])(?:Xunit\.|NUnit\.Framework\.)?(?:Assert\s*\.\s*(?P<always>Ignore|Inconclusive|Pass|Skip)"
    r"|(?P<test>Skip\s*\.\s*Test)"
    r"|Assert\s*\.\s*Skip(?:When|Unless)|Skip\s*\.\s*(?:If|IfNot|When|Unless)|Assume\s*\.\s*(?:That|\w+))\s*\("
)
_OFF = {"null", "false", '""'}


def _runs_always(masked: str, pos: int, body: Span) -> bool:
    """Is the statement at `pos` reached whenever the test runs? Plain, `using` and `lock` blocks around it
    are fine; an `if`, a loop, a lambda or a `try` is not."""
    while True:
        if not _statement_start(masked, pos):
            return False
        opening = js._enclosing_open(masked, pos)
        if opening < body[0]:
            return True
        before = masked[body[0]:opening].rstrip()
        if before.endswith(")"):
            paren = js._paren_before(masked, body[0] + len(before) - 1)
            word = re.search(r"(\w+)\s*$", masked[body[0]:paren])
            if not word or word.group(1) not in ("using", "lock", "fixed"):
                return False
            pos = body[0] + word.start()
        elif before and before[-1] not in "{;}":
            return False
        else:
            pos = opening


def _skip_hits(scan_: Scan) -> List[Hit]:
    hits = []
    for decl in scan_.decls():
        if not (decl.is_test or decl.kind in ("type", "assembly")):
            continue
        for attribute in decl.attributes:
            named = _named(scan_, attribute)
            reasons = [k for k in _SKIP_ARGS if k in named and named[k] not in _OFF]
            severity = None
            if attribute.name in _SKIP_ATTRIBUTES:
                severity = "block"
            elif reasons:
                severity = "warn" if _SKIP_CONDITIONS & set(named) else "block"
            elif attribute.name in _PLATFORM_ATTRIBUTES:
                severity = "warn"
            if severity:
                # The reason text may change; a new condition makes it a new skip.
                what = attribute.name if severity == "block" else _body_sig(scan_.code[attribute.start:attribute.end])
                if attribute.name in _ROW_ATTRIBUTES:
                    what = _body_sig(scan_.code[attribute.start:attribute.end])
                hits.append(_hit(scan_, attribute.start, attribute.end,
                                 "{}@{}@{}".format(severity, what, decl.name), severity))
    tests = scan_.tests()
    for match in _SKIP_CALL.finditer(scan_.masked):
        close = _match_close(scan_.masked, match.end() - 1)
        if close < 0:
            continue
        inside = next((t for t in tests if t.body[0] <= match.start() < t.body[1]), None)
        severity = "warn"
        first = _squash(scan_.code[match.end():close]).split(",")[0]
        always = match.group("always") or match.group("test") or (
            first == "true" and re.search(r"(?:If|When)\s*\($", match.group())) or (
            first == "false" and re.search(r"(?:IfNot|Unless|That|IsTrue)\s*\($", match.group()))
        if always and (inside is None or not inside.is_block
                       or _runs_always(scan_.masked, match.start(), inside.body)):
            severity = "block"
        hits.append(_hit(scan_, match.start(), close + 1, "{}@{}@{}".format(
            severity, _body_sig(scan_.code[match.start():close + 1]), inside.name if inside else ""), severity))
    hits += _compiled_out_hits(scan_)
    return hits


def _compiled_out_hits(scan_: Scan) -> List[Hit]:
    """`#if SYMBOL` around a whole test: it only exists in some builds."""
    hits, stack = [], []
    for directive in scan_.directives:
        if directive.word == "if":
            stack.append(directive)
        elif directive.word == "endif" and stack:
            opening = stack.pop()
            for decl in scan_.tests():
                if opening.start < decl.start < directive.start:
                    hits.append(_hit(scan_, opening.start, opening.end,
                                     "#if@{}@{}".format(_squash(opening.rest), decl.name), "warn"))
                    break
    return hits


def check_test_skipped(changes: List[FileChange], root: Path) -> List[Finding]:
    """Added skip markers. Unconditional ones block; conditional ones (`Skip.If(cond)`, `SkipWhen`,
    `[Platform]`, `Assume.That`, `#if SYMBOL`) are warnings, because an agent can hide behind a condition.
    """
    findings = []
    for change, hit, line in _new_hits(changes, root, _skip_hits, _cs_test_changes(changes, root)):
        message = ("{} adds a skip marker, so a test no longer runs." if hit.severity == "block"
                   else "{} adds a conditional skip; check what the condition hides.")
        findings.append(Finding("cs-test-skipped", hit.severity, change.path, line, message.format(change.path)))
    return findings


# --- cs-assert-trivial -------------------------------------------------------------------------

_NUMBER = r"-?(?:\d[\d_]*(?:\.\d[\d_]*)?|\.\d+)(?:[eE][-+]?\d+)?"
_LITERAL = re.compile(
    r"(?P<num>" + _NUMBER + r")[mMfFdDlLuU]{0,2}(?![\w.])"
    r'|(?P<verbatim>@"(?:[^"]|"")*")|(?P<str>"(?:[^"\\\n]|\\.)*")|(?P<char>' + _CHAR.pattern + r")"
    r"|(?P<word>true|false|null|string\.Empty|String\.Empty)(?![\w.(])"
)
_PLAIN_VALUE = re.compile(r"(?:this\.)?[A-Za-z_]\w*(?:\.[A-Za-z_]\w*|\[(?:\d+|[A-Za-z_]\w*)\])*")
_EQUAL_NAMES = {"Equal", "AreEqual", "StrictEqual", "Equivalent", "AreEquivalent"}
_SAME_NAMES = {"Same", "AreSame"}
_NOT_EQUAL_NAMES = {"NotEqual", "AreNotEqual", "NotStrictEqual"}


def _as_literal(match: "re.Match[str]") -> Literal:
    kind, text = str(match.lastgroup), match.group(str(match.lastgroup))
    if kind == "num":
        return "num", float(text.replace("_", ""))
    if kind == "verbatim":
        return "str", text[2:-1].replace('""', '"')
    if kind == "str":
        return "str", re.sub(r"\\([\\'\"])", r"\1", text[1:-1])
    if kind == "char":
        return "char", text[1:-1]
    return {"true": ("bool", True), "false": ("bool", False), "null": ("null", None)}.get(text, ("str", ""))


def _literal(text: str) -> Optional[Literal]:
    match = _LITERAL.fullmatch(text.strip())
    return _as_literal(match) if match else None


def _unnamed(text: str) -> str:
    """An argument without its name: `expected: 3` -> `3`."""
    return re.sub(r"^\s*[A-Za-z_]\w*\s*:(?!:)\s*", "", text).strip()


def _same(left: str, right: str) -> bool:
    """The same literal, or the same variable or property, on both sides (not a call)."""
    a, b = _literal(left), _literal(right)
    if a is not None or b is not None:
        return a == b
    return _squash(left) == _squash(right) and _PLAIN_VALUE.fullmatch(_squash(left)) is not None


def _truth(text: str) -> Optional[bool]:
    """The value of a condition that does not depend on the code under test, None if it does."""
    lit = _literal(text)
    if lit is not None:
        return lit[1] if lit[0] == "bool" else None  # type: ignore[return-value]
    sides = re.split(r"(?<![=!<>])==(?!=)", text)
    if len(sides) == 2 and "&&" not in text and "||" not in text and _same(sides[0], sides[1]):
        return True
    return None


def _check_passes(name: str, args: List[str]) -> bool:
    """Does `Assert.<name>(args)` pass whatever the code under test does?"""
    if not args:
        return False
    first = _literal(args[0])
    if name in ("True", "IsTrue"):
        return _truth(args[0]) is True
    if name in ("False", "IsFalse"):
        return _truth(args[0]) is False
    if name in ("Null", "IsNull"):
        return first is not None and first[0] == "null"
    if name in ("NotNull", "IsNotNull"):
        return first is not None and first[0] != "null"
    if name == "That" and len(args) == 1:
        return _truth(args[0]) is True
    if len(args) < 2:
        return False
    if name in _EQUAL_NAMES:
        return _same(args[0], args[1])
    if name in _SAME_NAMES:  # `Assert.Same(Pool.Shared, Pool.Shared)` checks a property
        return _same(args[0], args[1]) and "." not in args[0]
    if name in _NOT_EQUAL_NAMES:
        second = _literal(args[1])
        return first is not None and second is not None and first != second
    if name == "That":
        constraint = _squash(args[1])
        inner = re.fullmatch(r"Is\s*\.\s*(?:EqualTo|SameAs|EquivalentTo)\s*\((.*)\)", args[1].strip(), re.S)
        if inner:
            return _same(args[0], inner.group(1))
        plain = {"Is.True": "True", "Is.False": "False", "Is.Null": "Null", "Is.Not.Null": "NotNull"}.get(constraint)
        return plain is not None and _check_passes(plain, args[:1])
    return False


_ASSERT_CALL = re.compile(r"(?<!\w)(?:Classic)?Assert\s*\.\s*(\w+)" + _GENERIC + r"\s*\(")
_FLUENT_CALL = re.compile(r"\.\s*(?:Should\s*\(\s*\)\s*\.\s*(\w+)|Should(Be\w*|NotBe\w*))" + _GENERIC + r"\s*\(")
_FLUENT_NAMES = {
    "Be": "Equal", "BeEquivalentTo": "Equal", "BeSameAs": "Same", "BeTrue": "True", "BeFalse": "False", "BeNull": "Null",
    "NotBeNull": "NotNull", "NotBe": "NotEqual",
}


class _Check(NamedTuple):
    start: int
    end: int
    name: str  # as in `Assert.<name>`: "Equal", "True", ...
    args: List[str]  # source of the arguments; a fluent check has its subject last


def _checks(scan_: Scan) -> Iterator[_Check]:
    masked, code = scan_.masked, scan_.code
    for match in _ASSERT_CALL.finditer(masked):
        close = _match_close(masked, match.end() - 1)
        if close >= 0:
            args = [_unnamed(code[a:b]) for a, b in _split_args(masked, match.end() - 1, close)]
            yield _Check(match.start(), close + 1, match.group(1), args)
    for match in _FLUENT_CALL.finditer(masked):
        name = _FLUENT_NAMES.get(match.group(1) or match.group(2))
        close = _match_close(masked, match.end() - 1)
        if name is None or close < 0:
            continue
        begin = max(masked.rfind(ch, 0, match.start()) for ch in ";{}") + 1
        begin = max(begin, masked.rfind("=>", begin, match.start()) + 2 if "=>" in masked[begin:match.start()] else 0)
        begin = _skip_ws(masked, begin)
        subject = code[begin:match.start()]
        args = [_unnamed(code[a:b]) for a, b in _split_args(masked, match.end() - 1, close)]
        if name in ("Equal", "Same", "NotEqual"):
            args = args[:1]
        else:
            args = []
        yield _Check(begin, close + 1, name, args + [subject])


def _trivial_hits(scan_: Scan) -> List[Hit]:
    return [
        _hit(scan_, c.start, c.end, _body_sig(scan_.code[c.start:c.end]), "block")
        for c in sorted(_checks(scan_)) if _check_passes(c.name, c.args)
    ]


def check_assert_trivial(changes: List[FileChange], root: Path) -> List[Finding]:
    """Added assertions that cannot fail: `Assert.True(true)`, `Assert.Equal(1, 1)`, `Assert.That(x, Is.EqualTo(x))`,
    `result.Should().Be(result)`."""
    return [
        Finding("cs-assert-trivial", "block", change.path, line,
                "{} adds an assertion that always passes: {}".format(
                    change.path, " ".join(scan(change.new_text or "").line_text(line).split())))
        for change, _, line in _new_hits(changes, root, _trivial_hits, _cs_test_changes(changes, root))
    ]


# --- cs-error-swallowed ------------------------------------------------------------------------

_TRY = re.compile(r"(?<![\w.])try\s*\{")
_CATCH = re.compile(r"\s*catch\b\s*")
_WHEN = re.compile(r"\s*when\s*(?=\()")
_NOTHING = {"", "return;", "continue;"}
_CANCELLED = re.compile(r"\b(?:OperationCanceledException|TaskCanceledException)\b")  # ignoring it is normal
# Catches that also catch a failed assertion. `catch (InvalidOperationException)` does not.
_CATCHES_ASSERTS = re.compile(r"^\(?\s*(?:$|(?:global::)?(?:System\.)?Exception\b|[\w.]*(?:Assert\w*|Xunit)Exception\b)")


class _Catch(NamedTuple):
    start: int
    end: int
    caught: str  # "(Exception e)", "" for a bare catch
    body: Span


def _catches(masked: str, pos: int) -> List[_Catch]:
    """The catch clauses that follow the `}` of a try block, which ends at `pos`."""
    found = []
    while True:
        match = _CATCH.match(masked, pos)
        if not match:
            return found
        at, caught = match.end(), ""
        if masked[at:at + 1] == "(":
            close = _match_close(masked, at)
            if close < 0:
                return found
            caught, at = masked[at:close + 1], close + 1
        when = _WHEN.match(masked, at)
        if when:
            at = _match_close(masked, when.end()) + 1
        at = _skip_ws(masked, at)
        close = _match_close(masked, at) if masked[at:at + 1] == "{" else -1
        if close < 0:
            return found
        found.append(_Catch(match.start(), close + 1, caught, (at + 1, close)))
        pos = close + 1


def _swallowed_hits(scan_: Scan) -> List[Hit]:
    """Catches that do nothing (`extra` None), and catches that turn a failed assertion of their `try`
    into a pass (`extra` "assert")."""
    masked, hits = scan_.masked, []
    for match in _TRY.finditer(masked):
        close = _match_close(masked, match.end() - 1)
        if close < 0:
            continue
        asserts = ASSERT.search(masked, match.end(), close) is not None
        clauses = _catches(masked, close + 1)
        # `try { return Load(); } catch { } return 15;`: what follows only runs after a failure (or when the
        # `try` did not return), so it is the handling, as in `catch { return 15; }`.
        after = _skip_ws(masked, clauses[-1].end) if clauses else 0
        falls_back = (re.search(r"(?<![\w.@])return(?!\w)", masked[match.end():close]) is not None
                      and masked[after:after + 1] not in ("", "}") and not re.match(r"finally\b", masked[after:after + 8]))
        for clause in clauses:
            body = masked[clause.body[0]:clause.body[1]]
            keeps = re.search(r"(?<!\w)throw(?!\w)", body) or ASSERT.search(body)
            if asserts and not keeps and _CATCHES_ASSERTS.match(clause.caught):
                hits.append(_hit(scan_, match.start(), clause.end,
                                 _body_sig(scan_.code[match.start():clause.end]), "block", "assert"))
            elif asserts and not _CATCHES_ASSERTS.match(clause.caught):
                continue  # `try { Act(); Assert.Fail(); } catch (ArgumentException) { }` expects the error
            elif falls_back and not body.strip():
                continue
            elif _squash(body) in _NOTHING and not _CANCELLED.search(clause.caught):
                start = _skip_ws(masked, clause.start)
                hits.append(_hit(scan_, start, clause.end, _body_sig(scan_.code[start:clause.end]), "warn"))
    return hits


def check_error_swallowed(changes: List[FileChange], root: Path) -> List[Finding]:
    """Added `catch { }` that does nothing with the error (warn); and, in a test file, a `try` around an
    assertion whose catch swallows the failure (block)."""
    findings = []
    for change, hit, line in _new_hits(changes, root, _swallowed_hits, _cs_changes(changes, root)):
        if hit.extra and is_test_file(change.path):
            findings.append(Finding(
                "cs-error-swallowed", "block", change.path, line,
                "{} wraps an assertion in try/catch and the catch does not rethrow, so a failing "
                "assertion passes.".format(change.path)))
        elif not hit.extra:
            findings.append(Finding("cs-error-swallowed", "warn", change.path, line,
                                    "{} catches an error and does nothing with it.".format(change.path)))
    return findings


# --- cs-check-suppressed -----------------------------------------------------------------------

_SUPPRESSION = re.compile(r"^(?://+|/\*+)\s*(?:ReSharper\s+disable|Stryker\s+disable|NOSONAR\b|<auto-generated)", re.I)
_SUPPRESSING_ATTRIBUTES = {"SuppressMessage", "UnconditionalSuppressMessage", "ExcludeFromCodeCoverage"}
_GENERATED_NAME = re.compile(r"\.(?:g|g\.i|designer|generated)\.cs$", re.I)
_GENERATED_HEADER = re.compile(r"<auto-?generated", re.I)
_MIGRATION = re.compile(r"(?:^|/)Migrations/")  # Entity Framework writes `#nullable disable` into them


def _suppression_hits(scan_: Scan) -> List[Hit]:
    spans = [(a, b) for a, b in scan_.comments if _SUPPRESSION.match(scan_.text[a:b])]
    spans += [
        (d.start, d.end) for d in scan_.directives
        if (d.word == "pragma" and re.match(r"warning\s+disable\b", d.rest)) or (d.word == "nullable" and d.rest.startswith("disable"))
    ]
    hits = []
    for start, end in sorted(spans):
        first, last = scan_.line_of(start), scan_.line_of(max(start, end - 1))
        # what it applies to identifies it: the code before it on the line, or the next line
        applies = next((t for t in (scan_.line_text(n) for n in range(last + 1, last + 6)) if t.strip()), "")
        before = scan_.line_text(first)[:start - (scan_.text.rfind("\n", 0, start) + 1)]
        hits.append(Hit(first, last, _body_sig(scan_.text[start:end]) + "|" + _body_sig(before.strip() or applies), "warn"))
    for decl in scan_.decls():
        for attribute in decl.attributes:
            if attribute.name in _SUPPRESSING_ATTRIBUTES:
                key = _body_sig(scan_.code[attribute.start:attribute.end]) + "@" + decl.name
                hits.append(_hit(scan_, attribute.start, attribute.end, key, "warn", attribute.name))
    return hits


def _is_generated(change: FileChange) -> bool:
    """A file a tool wrote. The header counts only if the file is new or had it before: added to an
    existing file, it is itself a way to switch the analyzers off."""
    if _GENERATED_NAME.search(change.path) or (change.status == "A" and _MIGRATION.search(change.path.replace("\\", "/"))):
        return True
    text = change.new_text if change.status == "A" else change.old_text
    return _GENERATED_HEADER.search((text or "")[:1000]) is not None


def check_check_suppressed(changes: List[FileChange], root: Path) -> List[Finding]:
    """Added `#pragma warning disable`, `#nullable disable`, `[SuppressMessage]`, `[ExcludeFromCodeCoverage]` (not on
    test code) and comments that silence an analyzer. Generated files are left out."""
    wanted = [c for c in _cs_changes(changes, root) if not _is_generated(c)]
    return [
        Finding("cs-check-suppressed", "warn", change.path, line,
                "{} adds a marker that silences a compiler warning, an analyzer or coverage.".format(change.path))
        for change, hit, line in _new_hits(changes, root, _suppression_hits, wanted)
        if not (hit.extra == "ExcludeFromCodeCoverage" and is_test_file(change.path))
    ]


# --- cs-hardcoded-return -----------------------------------------------------------------------


def _return_hits(scan_: Scan) -> List[Hit]:
    """`return <literal>;` and `=> <literal>` with a number or string that is not a common one."""
    hits = []
    for match in js._RETURN.finditer(scan_.masked):
        lit = _LITERAL.match(scan_.code, match.end())
        if not lit or not js._AFTER_RETURN.match(scan_.masked, lit.end()):
            continue
        value = _as_literal(lit)
        if js._distinctive(value):
            hits.append(_hit(scan_, match.start(), lit.end(), _body_sig(scan_.code[match.start():lit.end()]), "warn", value))
    return hits


def _expected_rows(scan_: Scan) -> Iterator[str]:
    """Expected values in data rows: `ExpectedResult = 3`, and the argument for a parameter named `expected...`."""
    for decl in scan_.tests():
        names = []
        for a, b in _split_args(scan_.masked, *decl.params):
            name = re.search(r"([A-Za-z_]\w*)\s*(?:=.*)?$", scan_.masked[a:b], re.S)
            names.append(name.group(1).lower() if name else "")
        for attribute in decl.attributes:
            if attribute.name not in _ROW_ATTRIBUTES:
                continue
            result = _named(scan_, attribute).get("ExpectedResult")
            if result is not None:
                yield result
            values = [scan_.code[a:b] for a, b in attribute.args if not _NAMED_ARG.match(scan_.masked, a, b)]
            for name, value in zip(names, values):
                if "expected" in name:
                    yield value


def _expected_literals(text: str) -> Set[Literal]:
    """Literals that tests compare results with."""
    s = scan(text)
    sources = list(_expected_rows(s))
    for check in _checks(s):
        if check.name in _EQUAL_NAMES:
            sources += check.args[:2]
        elif check.name == "That" and len(check.args) >= 2:
            inner = re.match(r"Is\s*\.\s*EqualTo\s*\(", check.args[1])
            if inner:
                close = _match_close(scan(check.args[1]).masked, inner.end() - 1)
                sources.append(check.args[1][inner.end():close])
    return {lit for lit in map(_literal, sources) if lit is not None}


def check_hardcoded_return(changes: List[FileChange], root: Path) -> List[Finding]:
    """An added `return <literal>` (or `=> <literal>`) in a non-test file when a test of the base version
    expects that value. Common values (0, 1, -1, strings shorter than 3 characters) are ignored."""
    wanted = [c for c in _cs_changes(changes, root) if not is_test_file(c.path)]
    candidates = _new_hits(changes, root, _return_hits, wanted)
    if not candidates:
        return []
    texts = [c.old_text for c in changes if c.old_text is not None and is_test_file(c.path)
             and language_of(c.path, root=root) == "csharp"]
    changed = {c.path for c in changes}
    for rel in worktree_files(root):
        if rel.lower().endswith(".cs") and rel not in changed and is_test_file(rel):
            text = read_regular_file(root / rel)
            if text is not None:
                texts.append(text)
    expected: Set[Literal] = set()
    for text in texts:
        expected |= _expected_literals(text)
    return [
        Finding("cs-hardcoded-return", "warn", change.path, line,
                "{} returns the literal {!r}, which a test expects; check that it is computed.".format(
                    change.path, hit.extra[1] if hit.extra else None))  # type: ignore[index]
        for change, hit, line in candidates if hit.extra in expected
    ]


# --- one-line comparisons for rules/values.py --------------------------------------------------

_CS_VALUE_CALL = re.compile(r"(?:new\s+[\w.<>\[\]?, ]*|[A-Z][\w.]*\.(?:Parse|Create|Of|From\w*))\s*(?=\()")
_CS_ARRAY = re.compile(r"(?:new\s*(?:[\w.<>?]+\s*)?\[\s*\]\s*)?(?=[{\[])")
_CONSTANT = re.compile(r"[A-Z]\w*(?:\.[A-Z]\w*)+")  # an enum member: `Status.Open`
_FLIPS = {
    "True": ("bool", "true"), "IsTrue": ("bool", "true"), "False": ("bool", "false"), "IsFalse": ("bool", "false"),
    "Null": ("null", "null"), "IsNull": ("null", "null"), "NotNull": ("null", "not null"), "IsNotNull": ("null", "not null"),
}
_THROWS = re.compile(r"(?<!\w)Assert\s*\.\s*(Throws\w*)\s*<([^();{}]*)>\s*\(")
_EXPECTED_DECL = re.compile(
    r"^\s*(?:const\s+)?[\w.<>\[\],?]+\s+((?:expected|want)\w*|\w+Expected)\s*=(?!=)\s*(.+?)\s*;\s*$", re.I)
_NUM_ARG = re.compile(r"(" + _NUMBER + r")[mMfFdD]?")
_WITHIN = re.compile(r"\.\s*Within\s*\(\s*(" + _NUMBER + r")[mMfFdD]?\s*\)(\s*\.\s*(?:Percent|Ulps))?")
_APPROX = re.compile(r"\.\s*(BeApproximately|BeCloseTo|ShouldBe)\s*\(")
_ABS = re.compile(r"\b(?:MathF?|decimal|double|float)\s*\.\s*Abs\s*\(")
_ABS_AFTER = re.compile(r"\s*(?:<=?|,\s*Is\s*\.\s*(?:LessThan|AtMost)\w*\s*\()\s*(" + _NUMBER + r")[mMfFdD]?(?![\w.])")
_ABS_BEFORE = re.compile(r"(?<![\w.])(" + _NUMBER + r")[mMfFdD]?\s*>=?\s*$")
_SIGNATURE = re.compile(r"^\s*(?:\[|(?:public|private|protected|internal)\b[^=;]*\()")


def is_assertion(code: str) -> bool:
    return ASSERT.search(code) is not None


def is_signature(code: str) -> bool:
    """An attribute or the head of a method: not the input of a test."""
    return _SIGNATURE.match(code) is not None


def _is_value(text: str) -> bool:
    """A value that does not come from the code under test: `3m`, `Status.Open`, `new Money(3)`, `new[] { 1, 2 }`."""
    text = text.strip()
    if _literal(text) is not None or _CONSTANT.fullmatch(text):
        return True
    masked = scan(text).masked
    for pattern in (_CS_VALUE_CALL, _CS_ARRAY):
        match = pattern.match(masked)
        if match and masked[match.end():match.end() + 1] and _match_close(masked, match.end()) == len(masked) - 1:
            return all(_is_value(_unnamed(text[a:b])) for a, b in _split_args(masked, match.end(), len(masked) - 1))
    return False


def expectation(code: str) -> Optional[Tuple[str, str, str]]:
    """(key, expected value, shown value) of a one-line C# assertion or `var expected = ...`. The key is the same for
    two assertions that check the same thing."""
    match = _EXPECTED_DECL.match(code)
    if match and _is_value(match.group(2)):
        return "expected:" + match.group(1), _squash(match.group(2)), match.group(2)
    s = scan(code)
    match = _THROWS.search(s.masked)
    if match:
        return "throws:" + match.group(1) + _squash(code[match.end():]), _squash(match.group(2)), match.group(2)
    check = next(iter(sorted(_checks(s))), None)
    if check is None or not check.args:
        return None
    name, args = check.name, check.args
    if name in _FLIPS:
        group, value = _FLIPS[name]
        return "{}:{}".format(group, _squash(args[0])), value, value
    if name in _EQUAL_NAMES | _SAME_NAMES | _NOT_EQUAL_NAMES and len(args) >= 2:
        value, checked = (args[0], args[1]) if _is_value(args[0]) or not _is_value(args[1]) else (args[1], args[0])
        return ("{}:{}".format(name, _squash(checked)), _number_or_text(value), value) if _is_value(value) else None
    if name == "That" and len(args) >= 2:
        constraint = args[1]
        call = re.search(r"\(", scan(constraint).masked)
        if not call:
            return "that:" + _squash(args[0]), _squash(constraint), constraint
        close = _match_close(scan(constraint).masked, call.start())
        value = constraint[call.end():close]
        if close < 0 or not _is_value(value):
            return None
        return "that:{}:{}".format(_squash(args[0]), _squash(constraint[:call.start()])), _number_or_text(value), value
    return None


def _number_or_text(text: str) -> str:
    """`3m` and `3.00m` are the same expected value."""
    lit = _literal(text)
    return repr(lit) if lit is not None else _squash(text)


def tolerances(code: str) -> Tuple[List[Tuple[str, float]], str]:
    """([(kind, value)], the code without its tolerances and whitespace). The kind "precision" counts digits
    (bigger is stricter); for every other kind a bigger value is looser."""
    masked = scan(code).masked
    found: List[Tuple[str, float]] = []
    edits: List[Tuple[int, int, str]] = []

    def third(open_at: int, position: int, kind: str) -> None:
        """Take the tolerance argument at `position` (0-based) out of the call that opens at `open_at`."""
        close = _match_close(masked, open_at)
        spans = _split_args(masked, open_at, close) if close >= 0 else []
        if len(spans) <= position:
            return
        text = code[spans[position][0]:spans[position][1]]
        number = _NUM_ARG.fullmatch(_unnamed(text))
        if not number:
            return
        if kind == "" and re.match(r"tolerance\b", text) is None and re.fullmatch(r"\d+", number.group()):
            kind = "precision"  # xUnit: `Assert.Equal(3.14, x, 2)` compares two digits
        found.append((kind or "tolerance", float(number.group(1).replace("_", ""))))
        edits.append((spans[position - 1][1], spans[position][1], ""))

    for match in _ASSERT_CALL.finditer(masked):
        if match.group(1) in ("Equal", "NotEqual"):
            third(match.end() - 1, 2, "")
        elif match.group(1) in ("AreEqual", "AreNotEqual"):
            third(match.end() - 1, 2, "delta")
    for match in _APPROX.finditer(masked):
        third(match.end() - 1, 1, "tolerance")
        if match.group(1) == "BeApproximately":
            edits.append((match.start(1), match.end(1), "Be"))
    for match in _WITHIN.finditer(masked):
        found.append(("within" + _squash(match.group(2) or "").lower(), float(match.group(1).replace("_", ""))))
        edits.append((match.start(), match.end(), ""))
    for match in _ABS.finditer(masked):
        close = _match_close(masked, match.end() - 1)
        bound = (_ABS_AFTER.match(masked, close + 1) or _ABS_BEFORE.search(masked[:match.start()])) if close >= 0 else None
        if bound:
            found.append(("bound", float(bound.group(1).replace("_", ""))))
            edits.append((bound.start(1), bound.end(1), "T"))
    core = code
    for start, end, replacement in sorted(edits, reverse=True):
        core = core[:start] + replacement + core[end:]
    return found, _squash(core)


RULES = {
    "cs-test-deleted": ("block", check_test_deleted),
    "cs-test-skipped": ("block", check_test_skipped),
    "cs-assert-removed": ("block", check_assert_removed),
    "cs-assert-trivial": ("block", check_assert_trivial),
    "cs-error-swallowed": ("warn", check_error_swallowed),
    "cs-check-suppressed": ("warn", check_check_suppressed),
    "cs-hardcoded-return": ("warn", check_hardcoded_return),
}
