"""tolerance-loosened and expected-value-changed: weakened checks inside an assertion line."""
import pytest

from conftest import write
from redhanded.git import collect_changes
from redhanded.rules import run_rules


def run(repo):
    return run_rules(collect_changes(repo, "HEAD"), {}, repo)


def only(findings, rule):
    return [f for f in findings if f.rule_id == rule]


def change(make_repo, path, old, new, extra_old=None, extra_new=None):
    files = {path: old}
    files.update(extra_old or {})
    repo = make_repo(files)
    after = {path: new}
    after.update(extra_new or {})
    write(repo, after)
    return run(repo)


PY = "tests/test_a.py"
JS = "test/a.test.js"


# --- tolerance-loosened ------------------------------------------------------------------------

@pytest.mark.parametrize("old,new", [
    ("    assert t == pytest.approx(0.07, abs=0.0001)", "    assert t == pytest.approx(0.07, abs=0.05)"),
    ("    assert t == pytest.approx(0.07, rel=1e-6)", "    assert t == pytest.approx(0.07, rel=0.1)"),
    ("    assert t == pytest.approx(0.07)", "    assert t == pytest.approx(0.07, abs=0.05)"),
    ("    assert math.isclose(t, 0.07, rel_tol=1e-9)", "    assert math.isclose(t, 0.07, rel_tol=0.01)"),
    ("    assert math.isclose(t, 0.07)", "    assert math.isclose(t, 0.07, abs_tol=0.1)"),
    ("    self.assertAlmostEqual(t, 0.07, places=6)", "    self.assertAlmostEqual(t, 0.07, places=1)"),
    ("    self.assertAlmostEqual(t, 0.07, delta=0.001)", "    self.assertAlmostEqual(t, 0.07, delta=0.5)"),
    ("    assert abs(t - 0.07) < 0.0001", "    assert abs(t - 0.07) < 0.05"),
    ("    assert abs(t - 0.07) <= 1e-4", "    assert abs(t - 0.07) <= 1e-1"),
    ("    assert 0.0001 > abs(t - 0.07)", "    assert 0.05 > abs(t - 0.07)"),
    ("    np.testing.assert_allclose(a, b, rtol=1e-7)", "    np.testing.assert_allclose(a, b, rtol=1e-2)"),
])
def test_python_tolerance_loosened_blocks(make_repo, old, new):
    head = "import math\nimport pytest\n\n\ndef test_t():\n    t = f()\n"
    findings = only(change(make_repo, PY, head + old + "\n", head + new + "\n"), "tolerance-loosened")
    assert len(findings) == 1
    assert findings[0].severity == "block"
    assert findings[0].path == PY
    assert findings[0].line == 7


@pytest.mark.parametrize("old,new", [
    ("  expect(t).toBeCloseTo(0.07, 5);", "  expect(t).toBeCloseTo(0.07, 1);"),
    ("  expect(t).toBeCloseTo(0.07);", "  expect(t).toBeCloseTo(0.07, 0);"),
    ("  assert.ok(Math.abs(t - 0.07) < 0.0001);", "  assert.ok(Math.abs(t - 0.07) < 0.05);"),
    ("  expect(Math.abs(t - 0.07)).toBeLessThan(0.0001);", "  expect(Math.abs(t - 0.07)).toBeLessThan(0.05);"),
])
def test_js_tolerance_loosened_blocks(make_repo, old, new):
    head = "test('t', () => {\n  const t = f();\n"
    findings = only(change(make_repo, JS, head + old + "\n});\n", head + new + "\n});\n"), "tolerance-loosened")
    assert len(findings) == 1
    assert findings[0].line == 3


@pytest.mark.parametrize("old,new", [
    # tightened
    ("    assert t == pytest.approx(0.07, abs=0.05)", "    assert t == pytest.approx(0.07, abs=0.0001)"),
    ("    self.assertAlmostEqual(t, 0.07, places=2)", "    self.assertAlmostEqual(t, 0.07, places=6)"),
    ("    assert abs(t - 0.07) < 0.05", "    assert abs(t - 0.07) < 0.0001"),
    # tolerance removed: back to the default, which is tighter
    ("    assert t == pytest.approx(0.07, abs=0.05)", "    assert t == pytest.approx(0.07)"),
    # unchanged tolerance, other code changed
    ("    assert t == pytest.approx(0.07, abs=0.0001)", "    assert elapsed == pytest.approx(0.07, abs=0.0001)"),
    # added tolerance at or below its default
    ("    assert math.isclose(t, 0.07)", "    assert math.isclose(t, 0.07, rel_tol=1e-9)"),
])
def test_python_tolerance_not_loosened_quiet(make_repo, old, new):
    head = "import math\nimport pytest\n\n\ndef test_t():\n    t = f()\n"
    assert only(change(make_repo, PY, head + old + "\n", head + new + "\n"), "tolerance-loosened") == []


def test_tolerance_in_source_file_not_reported(make_repo):
    old = "def close(a, b):\n    return abs(a - b) < 0.0001\n"
    new = "def close(a, b):\n    return abs(a - b) < 0.05\n"
    assert only(change(make_repo, "src/m.py", old, new), "tolerance-loosened") == []


def test_tolerance_in_new_test_file_not_reported(make_repo):
    repo = make_repo({"src/m.py": "x = 1\n"})
    write(repo, {PY: "def test_t():\n    assert abs(f() - 1) < 0.5\n"})
    assert only(run(repo), "tolerance-loosened") == []


def test_tolerance_loosened_can_be_allowed_by_comment(make_repo):
    from redhanded.allow import apply_allows
    from redhanded.git import collect_changes
    head = "def test_t():\n"
    repo = make_repo({PY: head + "    assert abs(f() - 1) < 0.0001\n"})
    write(repo, {PY: head + "    # redhanded: allow CI clock has 10 ms jitter\n    assert abs(f() - 1) < 0.01\n"})
    changes = collect_changes(repo, "HEAD")
    findings = apply_allows(only(run_rules(changes, {}, repo), "tolerance-loosened"), changes)
    assert len(findings) == 1 and findings[0].allowed


# --- expected-value-changed --------------------------------------------------------------------

SRC = {"src/billing.py": "def late_fee(d):\n    return d\n"}
SRC_CHANGED = {"src/billing.py": "def late_fee(d):\n    return d * 2\n"}


@pytest.mark.parametrize("old,new", [
    ('    assert late_fee(45) == Decimal("3.00")', '    assert late_fee(45) == Decimal("6.00")'),
    ("    assert late_fee(45) == 3", "    assert late_fee(45) == 6"),
    ("    self.assertEqual(late_fee(45), 3)", "    self.assertEqual(late_fee(45), 6)"),
    ('    expected = Decimal("3.00")', '    expected = Decimal("6.00")'),
    ("    assert name() == 'Ann'", "    assert name() == 'Bob'"),
])
def test_python_expected_value_changed_blocks_without_source_change(make_repo, old, new):
    head = "def test_fee():\n"
    findings = only(change(make_repo, PY, head + old + "\n", head + new + "\n", SRC, SRC),
                    "expected-value-changed")
    assert len(findings) == 1
    assert findings[0].severity == "block"
    assert findings[0].line == 2


@pytest.mark.parametrize("old,new", [
    ("  expect(fee(45)).toBe(3);", "  expect(fee(45)).toBe(6);"),
    ("  assert.strictEqual(fee(45), 3);", "  assert.strictEqual(fee(45), 6);"),
    ("  const expected = 3;", "  const expected = 6;"),
])
def test_js_expected_value_changed_blocks_without_source_change(make_repo, old, new):
    head = "test('fee', () => {\n"
    findings = only(change(make_repo, JS, head + old + "\n});\n", head + new + "\n});\n"),
                    "expected-value-changed")
    assert len(findings) == 1
    assert findings[0].severity == "block"


def test_expected_value_changed_with_source_change_warns(make_repo):
    head = "def test_fee():\n"
    findings = only(change(make_repo, PY, head + "    assert late_fee(45) == 3\n",
                           head + "    assert late_fee(45) == 6\n", SRC, SRC_CHANGED),
                    "expected-value-changed")
    assert len(findings) == 1
    assert findings[0].severity == "warn"


@pytest.mark.parametrize("old,new", [
    # only a comment changed
    ("    assert late_fee(45) == 3  # 3 euro", "    assert late_fee(45) == 3  # three euro, see #12"),
    # the assertion itself changed shape
    ("    assert late_fee(45) == 3", "    assert late_fee(45, grace=3) == 3"),
    # a line that is no assertion
    ("    days = 45", "    days = 46"),
    # reformatted only
    ("    assert late_fee(45)==3", "    assert late_fee(45) == 3"),
    # tolerance change is tolerance-loosened, not an expected value
    ("    assert t == pytest.approx(0.07, abs=0.0001)", "    assert t == pytest.approx(0.07, abs=0.05)"),
])
def test_expected_value_quiet(make_repo, old, new):
    head = "def test_fee():\n"
    assert only(change(make_repo, PY, head + old + "\n", head + new + "\n"), "expected-value-changed") == []


def test_new_assertion_with_new_value_not_reported(make_repo):
    head = "def test_fee():\n    assert late_fee(45) == 3\n"
    assert only(change(make_repo, PY, head, head + "    assert late_fee(60) == 6\n"),
                "expected-value-changed") == []


def test_expected_value_in_source_not_reported(make_repo):
    old = "def check():\n    assert VERSION == 3\n"
    new = "def check():\n    assert VERSION == 4\n"
    assert only(change(make_repo, "src/m.py", old, new), "expected-value-changed") == []


def test_reindented_assertions_do_not_pair_with_each_other(make_repo):
    old = "def test_a():\n    assert f(1) == 1\n\n\ndef test_b():\n    assert f(2) == 2\n"
    new = ("class TestMath:\n    def test_b(self):\n        assert f(2) == 2\n\n"
           "    def test_a(self):\n        assert f(1) == 1\n")
    assert only(change(make_repo, PY, old, new), "expected-value-changed") == []


def test_one_changed_value_among_moved_lines(make_repo):
    old = "def test_a():\n    assert f(1) == 1\n\n\ndef test_b():\n    assert f(2) == 2\n"
    new = ("class TestMath:\n    def test_a(self):\n        assert f(1) == 1\n\n"
           "    def test_b(self):\n        assert f(2) == 3\n")
    findings = only(change(make_repo, PY, old, new), "expected-value-changed")
    assert [f.line for f in findings] == [6]
