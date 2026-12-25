"""Tests that were renamed and adapted in one change.

`*-test-deleted` compares tests by name and by body. A test that got a new name *and* a new body
looks deleted next to an unrelated new test. It counts as replaced if its file gained a test that

- is in the same class or `describe` block (or the old one is gone),
- has mostly the same words in its body,
- has at least as many assertions and at least as many checks for an exact value.

One new test replaces one old one. A replacement is a warning if the change also touches real code,
because then the behaviour may have changed. In a change of tests only it blocks: otherwise a new
name would be enough to hide a changed expectation.
"""
from __future__ import annotations

import re
from collections import Counter
from difflib import SequenceMatcher
from typing import Dict, List, NamedTuple, Optional, Sequence, Tuple

from ..model import FileChange, Finding

_ALIKE = 0.6  # share of the words that both bodies must have in common, in order
_WORD = re.compile(r"[^\W\d_]+|\d+")  # `test_caps_at_100` and `capsAt100` are several words
# Words of the language and the test framework, which any two tests share.
_COMMON = set("""
    a an and as assert async await be by const def do equal equals eq expect fact false for from function if in is it
    let new none null of or public return self should test that the this to true undefined var void with
""".split())


class Body(NamedTuple):
    key: str  # full name of the test
    text: str
    asserts: int


def _glue(language: str) -> str:
    return " > " if language == "javascript" else "."


def group_of(key: str, language: str) -> str:
    """The class or the `describe` blocks in the full name of a test."""
    return key.rpartition(_glue(language))[0]


def _words(text: str) -> List[str]:
    split = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", text)
    return [w for w in (m.lower() for m in _WORD.findall(split)) if w not in _COMMON]


def _exact_checks(text: Optional[str], language: str) -> Dict[str, int]:
    from .weakened import _SEP, _checks  # imported here, because it imports the language modules

    return {key.replace(_SEP, _glue(language)): sum(c.exact for c in checks) for key, checks in _checks(text, language).items()}


def replacements(
    change: FileChange, language: str, lost: Sequence[Body], fresh: Sequence[Body], new_keys: Sequence[str]
) -> Dict[int, str]:
    """Index in `lost` -> name of the test in `fresh` that replaces it, best pairs first.

    `new_keys`: full names of all tests in the new version of the file, one entry per test.
    """
    if not lost or not fresh:
        return {}
    occurs = Counter(new_keys)
    groups_left = {group_of(key, language) for key in new_keys}
    old_exact, new_exact = _exact_checks(change.old_text, language), _exact_checks(change.new_text, language)
    old_words, new_words = [_words(b.text) for b in lost], [_words(b.text) for b in fresh]
    pairs: List[Tuple[float, int, int]] = []
    for j, new in enumerate(fresh):
        if occurs[new.key] != 1:  # the checks of two tests with one name cannot be told apart
            continue
        matcher = SequenceMatcher(None, autojunk=False)
        matcher.set_seq2(new_words[j])
        for i, old in enumerate(lost):
            group = group_of(old.key, language)
            if group != group_of(new.key, language) and group in groups_left:
                continue
            if new.asserts < old.asserts or new_exact.get(new.key, 0) < old_exact.get(old.key, 0):
                continue
            matcher.set_seq1(old_words[i])
            if min(matcher.real_quick_ratio(), matcher.quick_ratio()) < _ALIKE:
                continue
            ratio = matcher.ratio()
            if ratio >= _ALIKE:
                pairs.append((-ratio, i, j))
    found: Dict[int, str] = {}
    used = set()
    for _, i, j in sorted(pairs):
        if i not in found and j not in used:
            found[i] = fresh[j].key
            used.add(j)
    return found


def severity(changes: List[FileChange]) -> str:
    from .values import _real_code_change  # imported here, because it imports the language modules

    return "warn" if any(_real_code_change(c) for c in changes) else "block"


def finding(rule: str, level: str, path: str, old: str, new: str) -> Finding:
    tail = ("Check that it still tests the same behaviour." if level == "warn"
            else "Its body changed too, although no code changed.")
    return Finding(rule, level, path, None, 'Test "{}" was replaced by "{}" in {}. {}'.format(old, new, path, tail))
