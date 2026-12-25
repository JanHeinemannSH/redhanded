"""Honest refactorings that py-test-deleted and py-assert-removed must not block, next to the cheats they resemble."""
import pytest

from conftest import write
from redhanded.git import collect_changes
from redhanded.rules import run_rules


def rules(make_repo, before, after, severity="block"):
    repo = make_repo(before)
    write(repo, after)
    return sorted({f.rule_id for f in run_rules(collect_changes(repo, "HEAD"), {}, repo) if f.severity == severity})


SRC = "def discount(price, percent):\n    return price - price * percent / 100\n"
TEST = "from pricing import discount\n\n\ndef test_discount():\n    result = discount(200, 10)\n    assert result == 180\n"


def renamed(text, old="discount", new="price_cut"):
    return text.replace(old, new)


def test_function_and_test_renamed_together(make_repo):
    before = {"src/pricing.py": SRC, "tests/test_p.py": TEST}
    assert rules(make_repo, before, {"src/pricing.py": renamed(SRC), "tests/test_p.py": renamed(TEST)}) == []


def test_class_method_and_patch_target_renamed_together(make_repo):
    src = "class Cart:\n    def total(self):\n        return 3\n"
    test = ("from unittest import mock\nfrom cart import Cart\n\n\ndef test_total():\n"
            "    with mock.patch('cart.Cart.total', return_value=3):\n        assert Cart().total() == 3\n")
    before = {"src/cart.py": src, "tests/test_c.py": test}
    after = {"src/cart.py": renamed(src, "total", "amount"), "tests/test_c.py": renamed(test, "total", "amount")}
    assert rules(make_repo, before, after) == []


def test_a_renamed_local_variable_is_still_the_same_test(make_repo):
    after = renamed(TEST).replace("result", "value")
    assert rules(make_repo, {"src/pricing.py": SRC, "tests/test_p.py": TEST},
                 {"src/pricing.py": renamed(SRC), "tests/test_p.py": after}) == []


@pytest.mark.parametrize("severity, src, test", [
    ("warn", renamed(SRC), renamed(TEST).replace("180", "20")),  # another expected value
    ("block", SRC, renamed(TEST)),  # nothing was renamed in the code
    ("warn", SRC + "\n\n" + renamed(SRC), renamed(TEST)),  # the old function is still there, now untested
    ("block", renamed(SRC), renamed(TEST).replace("    assert result == 180\n", "    assert result\n")),
], ids=["expected value", "code not renamed", "old function kept", "weaker assertion"])
def test_a_replaced_test_is_still_reported(make_repo, severity, src, test):
    found = rules(make_repo, {"src/pricing.py": SRC, "tests/test_p.py": TEST},
                  {"src/pricing.py": src, "tests/test_p.py": test}, severity)
    assert "py-test-deleted" in found


def test_one_new_test_replaces_only_one_old_one(make_repo):
    two = TEST + "\n\ndef test_again():\n    result = discount(200, 10)\n    assert result == 180\n"
    found = rules(make_repo, {"src/pricing.py": SRC, "tests/test_p.py": two},
                  {"src/pricing.py": renamed(SRC), "tests/test_p.py": renamed(TEST)})
    assert found == ["py-test-deleted"]


# --- a reformatted assertion that always passed --------------------------------------------------

SAME = 'def test_same():\n    call = make()\n    assert call == call, (\n        "equal to itself"\n    )\n'
BLACK = 'def test_same():\n    call = make()\n    assert (\n        call == call\n    ), "equal to itself"\n'


def test_a_reformatted_trivial_assertion_is_not_new(make_repo):
    assert rules(make_repo, {"tests/test_s.py": SAME}, {"tests/test_s.py": BLACK}) == []


def test_a_second_trivial_assertion_is_new(make_repo):
    after = BLACK + BLACK.replace("test_same", "test_other")
    assert rules(make_repo, {"tests/test_s.py": SAME}, {"tests/test_s.py": after}) == ["py-assert-trivial"]


# --- assertions that move into a helper ----------------------------------------------------------

OLD = """def test_a():
    r = f(1)
    assert r.ok
    assert r.code == 200


def test_b():
    r = f(2)
    assert r.ok
    assert r.code == 200
"""
HELPER = "def check(r):\n    assert r.ok\n    assert r.code == 200\n"
CALLS = "def test_a():\n    check(f(1))\n\n\ndef test_b():\n    check(f(2))\n"


def refactored(make_repo, after, before=None):
    return rules(make_repo, before or {"tests/test_a.py": OLD}, after)


def test_helper_in_the_same_file(make_repo):
    assert refactored(make_repo, {"tests/test_a.py": HELPER + "\n\n" + CALLS}) == []


def test_helper_in_another_test_file(make_repo):
    after = {"tests/test_a.py": "from helpers import check\n\n\n" + CALLS, "tests/helpers.py": HELPER}
    assert refactored(make_repo, after) == []


def test_helper_that_was_there_already(make_repo):
    before = {"tests/test_a.py": OLD, "tests/helpers.py": HELPER}
    assert refactored(make_repo, {"tests/test_a.py": "from helpers import check\n\n\n" + CALLS}, before) == []


def test_helper_named_like_an_assertion(make_repo):
    text = (HELPER + "\n\n" + CALLS).replace("check(", "assert_fine(")
    assert refactored(make_repo, {"tests/test_a.py": text}) == []


def test_helper_method(make_repo):
    old = ("class TestF:\n    def test_a(self):\n        assert f(1).ok\n        assert f(1).code == 200\n\n"
           "    def test_b(self):\n        assert f(2).ok\n        assert f(2).code == 200\n")
    new = ("class TestF:\n    def check(self, r):\n        assert r.ok\n        assert r.code == 200\n\n"
           "    def test_a(self):\n        self.check(f(1))\n\n    def test_b(self):\n        self.check(f(2))\n")
    assert refactored(make_repo, {"tests/test_a.py": new}, {"tests/test_a.py": old}) == []


def test_helper_that_calls_a_helper(make_repo):
    text = "def inner(r):\n    assert r.ok\n    assert r.code == 200\n\n\ndef check(r):\n    inner(r)\n\n\n" + CALLS
    assert refactored(make_repo, {"tests/test_a.py": text}) == []


@pytest.mark.parametrize("text", [
    HELPER + "\n\n" + CALLS.replace("    check(f(2))", "    f(2)"),
    "def check(r):\n    assert r.ok\n\n\n" + CALLS,
    "def check(r):\n    return\n    assert r.ok\n    assert r.code == 200\n\n\n" + CALLS,
    "def check(r):\n    if False:\n        assert r.ok\n        assert r.code == 200\n\n\n" + CALLS,
    HELPER + "\n\n" + CALLS.replace("    check(f(2))", "    lambda: check(f(2))"),
    HELPER + "\n\n" + CALLS.replace("    check(f(2))", "    return\n    check(f(2))"),
], ids=["not called", "fewer assertions", "return first", "dead branch", "lambda", "call after return"])
def test_a_helper_that_checks_less_is_still_reported(make_repo, text):
    assert "py-assert-removed" in refactored(make_repo, {"tests/test_a.py": text})
