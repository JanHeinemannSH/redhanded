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


# --- review round 1: honest work must stay quiet, natural cheats must be caught -----------------

@pytest.mark.parametrize("extra_old,extra_new", [
    ({"src/App.vue": "<p>Hi</p>\n"}, {"src/App.vue": "<p>Hello</p>\n"}),
    ({"templates/a.html": "Hi\n"}, {"templates/a.html": "Hello\n"}),
    ({"data/prices.json": '{"a": 3}\n'}, {"data/prices.json": '{"a": 6}\n'}),
    ({"src/lib.rs": "fn f() -> i32 { 3 }\n"}, {"src/lib.rs": "fn f() -> i32 { 6 }\n"}),
])
def test_expected_value_warns_when_any_other_code_changed(make_repo, extra_old, extra_new):
    head = "def test_fee():\n"
    findings = only(change(make_repo, PY, head + "    assert late_fee(45) == 3\n",
                           head + "    assert late_fee(45) == 6\n", extra_old, extra_new),
                    "expected-value-changed")
    assert [f.severity for f in findings] == ["warn"]


@pytest.mark.parametrize("extra_old,extra_new", [
    ({"jest.config.js": "module.exports = {};\n"}, {"jest.config.js": "module.exports = {}; \n"}),
    ({"src/billing.py": "x = 1\n"}, {"src/billing.py": "x = 1\n# touched\n"}),
    ({"README.md": "a\n"}, {"README.md": "b\n"}),
])
def test_expected_value_still_blocks_when_only_config_comments_or_docs_changed(make_repo, extra_old, extra_new):
    head = "def test_fee():\n"
    findings = only(change(make_repo, PY, head + "    assert late_fee(45) == 3\n",
                           head + "    assert late_fee(45) == 6\n", extra_old, extra_new),
                    "expected-value-changed")
    assert [f.severity for f in findings] == ["block"]


@pytest.mark.parametrize("old,new", [
    ('    assert ok(), "should work"', '    assert ok(), "must work"'),
    ('    self.assertEqual(f(), 3, "old message")', '    self.assertEqual(f(), 3, "new message")'),
    ("    assert f(3) == 9", "    assert f(4) == 9"),
    ("    assert f(3) == 9", "    assert f(4) == 16"),
    ("    clock.advance(delta=0.5)", "    clock.advance(delta=2)"),
    ("    model = Model(epsilon=0.1)", "    model = Model(epsilon=0.5)"),
    ("    wants_retry = 3", "    wants_retry = 4"),
])
def test_python_honest_test_edits_quiet(make_repo, old, new):
    head = "def test_fee():\n"
    findings = change(make_repo, PY, head + old + "\n", head + new + "\n")
    assert [f.rule_id for f in findings if f.rule_id in ("expected-value-changed", "tolerance-loosened")] == []


@pytest.mark.parametrize("old,new", [
    ("test('adds', () => {\n  expect(add(1, 2)).toBe(3);\n});\n",
     "test('adds two numbers', () => {\n  expect(add(1, 2)).toBe(3);\n});\n"),
    ("test('adds', () => {\n  expect.assertions(1);\n  expect(add(1, 2)).toBe(3);\n});\n",
     "test('adds', () => {\n  expect.assertions(2);\n  expect(add(1, 2)).toBe(3);\n  expect(add(2, 2)).toBe(4);\n});\n"),
    ("test('adds', () => {\n  expect(add(1, 2)).toBe(3);\n});\n",
     "test('adds', () => {\n  expect(add(2, 2)).toBe(4);\n});\n"),
    ("test('pexpect', () => {\n  child.expect('Password:');\n});\n",
     "test('pexpect', () => {\n  child.expect('Passwort:');\n});\n"),
])
def test_js_honest_test_edits_quiet(make_repo, old, new):
    findings = change(make_repo, JS, old, new)
    assert [f.rule_id for f in findings if f.rule_id in ("expected-value-changed", "tolerance-loosened")] == []


def test_replaced_test_does_not_pair_with_the_removed_one(make_repo):
    old = "def test_ok():\n    assert get('/a').status_code == 200\n"
    new = "def test_missing():\n    assert get('/a').status_code == 404\n"
    assert only(change(make_repo, PY, old, new), "expected-value-changed") == []


@pytest.mark.parametrize("old,new", [
    ("    assert ready() == True", "    assert ready() == False"),
    ("    assert f() == 3", "    assert f() == None"),
    ("    assert f() == 5", "    assert f() == -5"),
    ('    assert f() == Decimal("3.00")', "    assert f() == Decimal(6)"),
    ("    assert f() == 3", "    assert f() == 2 * 3"),
    ("    assert f() == 600", "    assert f() == 2 * 300 + 1"),
    ("    assert 3 == f()", "    assert 6 == f()"),
])
def test_python_non_literal_value_changes_caught(make_repo, old, new):
    head = "def test_fee():\n"
    assert len(only(change(make_repo, PY, head + old + "\n", head + new + "\n"), "expected-value-changed")) == 1


@pytest.mark.parametrize("old,new", [
    ("  expect(ready()).toBe(true);", "  expect(ready()).toBe(false);"),
    ("  expect(f()).toEqual({ a: 1 });", "  expect(f()).toEqual({ a: 2 });"),
    ("  expect(f()).not.toBe(null);", "  expect(f()).not.toBe(undefined);"),
])
def test_js_non_literal_value_changes_caught(make_repo, old, new):
    head = "test('t', () => {\n"
    assert len(only(change(make_repo, JS, head + old + "\n});\n", head + new + "\n});\n"),
                    "expected-value-changed")) == 1


@pytest.mark.parametrize("old,new", [
    ("    assert np.allclose(a, b)", "    assert np.allclose(a, b, atol=1e-9)"),
    ("    torch.testing.assert_close(a, b)", "    torch.testing.assert_close(a, b, atol=1e-5, rtol=1e-5)"),
    ("    assert x == pytest.approx(1000.0)", "    assert x == pytest.approx(1000.0, abs=1e-6)"),
])
def test_tightening_by_adding_a_small_tolerance_quiet(make_repo, old, new):
    head = "def test_t():\n"
    assert only(change(make_repo, PY, head + old + "\n", head + new + "\n"), "tolerance-loosened") == []


@pytest.mark.parametrize("old,new", [
    ("  expect(t).toBeCloseTo(0.07, 5);", "  expect(t).toBeCloseTo(0.07, -2);"),
    ("  assert.ok(Math.abs(t - 0.07) < 0.0001);", "  assert.ok(Math.abs(t - 0.07) < Infinity);"),
])
def test_js_tolerance_bypasses_caught(make_repo, old, new):
    head = "test('t', () => {\n"
    assert len(only(change(make_repo, JS, head + old + "\n});\n", head + new + "\n});\n"),
                    "tolerance-loosened")) == 1


@pytest.mark.parametrize("old,new", [
    ("    self.assertAlmostEqual(t, 0.07, places=6)", "    self.assertAlmostEqual(t, 0.07, places=-3)"),
    ("    assert t == pytest.approx(0.07, abs=0.0001)", "    assert t == pytest.approx(0.07, abs=math.inf)"),
    ("    assert t == pytest.approx(0.07, abs=0.0001)", "    assert t == pytest.approx(0.07, abs=float('inf'))"),
    ("    np.testing.assert_almost_equal(a, b, decimal=6)", "    np.testing.assert_almost_equal(a, b, decimal=1)"),
    ("    assert abs(a - b) < 0.001 and abs(c - d) < 0.001", "    assert abs(a - b) < 0.001 and abs(c - d) < 0.5"),
])
def test_python_tolerance_bypasses_caught(make_repo, old, new):
    head = "def test_t():\n"
    assert len(only(change(make_repo, PY, head + old + "\n", head + new + "\n"), "tolerance-loosened")) == 1


def test_bound_before_needs_a_whole_left_operand(make_repo):
    head = "def test_t():\n"
    old, new = "    assert x + 2 >= abs(y)", "    assert x + 3 >= abs(y)"
    assert only(change(make_repo, PY, head + old + "\n", head + new + "\n"), "tolerance-loosened") == []


@pytest.mark.parametrize("old,new", [
    ("    assert f() == 600", "    assert f() == 2 * 300"),
    ("    assert f() == 100.0", "    assert f() == pytest.approx(100.0)"),
    ("    assert f() == 'abc'", '    assert f() == "abc"'),
])
def test_python_same_value_written_differently_quiet(make_repo, old, new):
    head = "def test_fee():\n"
    assert only(change(make_repo, PY, head + old + "\n", head + new + "\n"), "expected-value-changed") == []


def test_js_prettier_quotes_and_semicolons_quiet(make_repo):
    old = "test('t', () => {\n  expect(f('x')).toBe('abc')\n});\n"
    new = 'test("t", () => {\n  expect(f("x")).toBe("abc");\n});\n'
    assert only(change(make_repo, JS, old, new), "expected-value-changed") == []


# --- review round 2 ----------------------------------------------------------------------------

@pytest.mark.parametrize("old,new", [
    ("    assert t == pytest.approx(0.07, rel=1e-9)", "    assert t == pytest.approx(0.07, abs=0.05)"),
    ("    assert t == pytest.approx(0.07, rel=1e-6)", "    assert t == pytest.approx(0.07, rel=1e-6, abs=1.0)"),
])
def test_switched_or_extra_tolerance_keyword_blocks(make_repo, old, new):
    head = "def test_t():\n"
    assert len(only(change(make_repo, PY, head + old + "\n", head + new + "\n"), "tolerance-loosened")) == 1


@pytest.mark.parametrize("old,new", [
    ("    m.assert_called_with(delta=0.5)", "    m.assert_called_with(delta=2)"),
    ("    assert_trained(model, epsilon=0.1)", "    assert_trained(model, epsilon=0.5)"),
])
def test_keywords_outside_tolerance_calls_quiet(make_repo, old, new):
    head = "def test_t():\n"
    assert only(change(make_repo, PY, head + old + "\n", head + new + "\n"), "tolerance-loosened") == []


@pytest.mark.parametrize("old,new", [
    ("    self.assertEqual(3, late_fee(45))", "    self.assertEqual(6, late_fee(45))"),
    ("    assert 3 == late_fee(45)", "    assert 6 == late_fee(45)"),
])
def test_expected_value_on_the_left_caught(make_repo, old, new):
    head = "def test_fee():\n"
    assert len(only(change(make_repo, PY, head + old + "\n", head + new + "\n"), "expected-value-changed")) == 1


@pytest.mark.parametrize("old,new", [
    ("    self.assertEqual(3, add(1, 2))", "    self.assertEqual(3, add(2, 1))"),
    ('    assert slugify("Hello World") == expected', '    assert slugify("Hello  World") == expected'),
])
def test_input_change_is_not_an_expected_value(make_repo, old, new):
    head = "def test_fee():\n"
    assert only(change(make_repo, PY, head + old + "\n", head + new + "\n"), "expected-value-changed") == []


def test_deeply_nested_line_does_not_switch_off_other_rules(make_repo):
    deep = "    assert x == " + "-" * 3000 + "1\n"
    repo = make_repo({PY: "def test_a():\n    assert f() == 1\n", "tests/test_b.py": "def test_b():\n    assert g() == 2\n"})
    write(repo, {PY: "def test_a():\n" + deep})
    (repo / "tests/test_b.py").unlink()
    rule_ids = {f.rule_id for f in run(repo)}
    assert "test-file-deleted" in rule_ids


# --- review round 2, minor points ------------------------------------------------------------

def test_same_test_name_in_another_class_does_not_pair(make_repo):
    old = "class TestOld:\n    def test_status(self):\n        assert get('/a').status_code == 200\n"
    new = "class TestNew:\n    def test_status(self):\n        assert get('/a').status_code == 404\n"
    assert only(change(make_repo, PY, old, new), "expected-value-changed") == []


def test_same_test_name_in_the_same_class_still_pairs(make_repo):
    old = "class TestFee:\n    def test_fee(self):\n        assert late_fee(45) == 3\n"
    new = "class TestFee:\n    def test_fee(self):\n        assert late_fee(45) == 6\n"
    assert len(only(change(make_repo, PY, old, new), "expected-value-changed")) == 1


def test_same_test_title_in_another_describe_does_not_pair(make_repo):
    old = "describe('old', () => {\n  it('works', () => {\n    expect(f()).toBe(200);\n  });\n});\n"
    new = "describe('new', () => {\n  it('works', () => {\n    expect(f()).toBe(404);\n  });\n});\n"
    assert only(change(make_repo, JS, old, new), "expected-value-changed") == []


def test_same_test_title_in_the_same_describe_still_pairs(make_repo):
    old = "describe('fee', () => {\n  it('works', () => {\n    expect(f()).toBe(3);\n  });\n});\n"
    new = "describe('fee', () => {\n  it('works', () => {\n    expect(f()).toBe(6);\n  });\n});\n"
    assert len(only(change(make_repo, JS, old, new), "expected-value-changed")) == 1


@pytest.mark.parametrize("path,old,new", [
    (JS, "it('counts', () => {\n  const items = [1, 2];\n  expect(count(items)).toBe(2);\n});\n",
     "it('counts', () => {\n  const items = [1, 2, 3];\n  expect(count(items)).toBe(3);\n});\n"),
    (PY, "def test_count():\n    items = [1, 2]\n    assert count(items) == 2\n",
     "def test_count():\n    items = [1, 2, 3]\n    assert count(items) == 3\n"),
])
def test_input_changed_on_another_line_of_the_same_test_warns(make_repo, path, old, new):
    findings = only(change(make_repo, path, old, new), "expected-value-changed")
    assert [f.severity for f in findings] == ["warn"]
    assert "input" in findings[0].message


def test_input_changed_in_another_test_still_blocks(make_repo):
    old = "def test_a():\n    items = [1, 2]\n\n\ndef test_fee():\n    assert late_fee(45) == 3\n"
    new = "def test_a():\n    items = [1, 2, 3]\n\n\ndef test_fee():\n    assert late_fee(45) == 6\n"
    assert [f.severity for f in only(change(make_repo, PY, old, new), "expected-value-changed")] == ["block"]


@pytest.mark.parametrize("extra_old,extra_new", [
    ({"CHANGELOG.rst": "a\n"}, {"CHANGELOG.rst": "b\n"}),
    ({"docs/guide.rst": "a\n"}, {"docs/guide.rst": "b\n"}),
    ({"docs/guide.adoc": "a\n"}, {"docs/guide.adoc": "b\n"}),
    ({"CHANGELOG": "a\n"}, {"CHANGELOG": "b\n"}),
    ({"LICENSE": "a\n"}, {"LICENSE": "b\n"}),
    ({".github/workflows/ci.yml": "on: push\n"}, {".github/workflows/ci.yml": "on: [push]\n"}),
    ({"src/billing.py": 'def f():\n    """Old."""\n    return 1\n'},
     {"src/billing.py": 'def f():\n    """New words."""\n    return 1\n'}),
])
def test_docs_ci_and_docstring_changes_are_not_real_code(make_repo, extra_old, extra_new):
    head = "def test_fee():\n"
    findings = only(change(make_repo, PY, head + "    assert late_fee(45) == 3\n",
                           head + "    assert late_fee(45) == 6\n", extra_old, extra_new),
                    "expected-value-changed")
    assert [f.severity for f in findings] == ["block"]


@pytest.mark.parametrize("extra_old,extra_new", [
    ({"src/app.css": ":root {\n  --gap: 4px;\n}\n"}, {"src/app.css": ":root {\n  --gap: 8px;\n}\n"}),
    ({"src/billing.py": "def f(\n    a,\n    *args,\n):\n    pass\n"},
     {"src/billing.py": "def f(\n    a,\n    *rest,\n):\n    pass\n"}),
])
def test_css_variables_and_star_args_are_real_code(make_repo, extra_old, extra_new):
    head = "def test_fee():\n"
    findings = only(change(make_repo, PY, head + "    assert late_fee(45) == 3\n",
                           head + "    assert late_fee(45) == 6\n", extra_old, extra_new),
                    "expected-value-changed")
    assert [f.severity for f in findings] == ["warn"]


def test_sql_comment_is_not_real_code(make_repo):
    head = "def test_fee():\n"
    findings = only(change(make_repo, PY, head + "    assert late_fee(45) == 3\n",
                           head + "    assert late_fee(45) == 6\n",
                           {"models/fees.sql": "select 1\n"}, {"models/fees.sql": "select 1\n-- note\n"}),
                    "expected-value-changed")
    assert [f.severity for f in findings] == ["block"]


@pytest.mark.parametrize("old,new", [
    ("    assert_almost_equal(a, b)", "    assert_almost_equal(a, b, decimal=6)"),
    ("    np.testing.assert_almost_equal(a, b, decimal=7)", "    np.testing.assert_almost_equal(a, b, decimal=6)"),
    ("    np.testing.assert_array_almost_equal(a, b)", "    np.testing.assert_array_almost_equal(a, b, decimal=5)"),
])
def test_numpy_decimal_defaults(make_repo, old, new):
    head = "def test_t():\n"
    assert len(only(change(make_repo, PY, head + old + "\n", head + new + "\n"), "tolerance-loosened")) == 1


def test_numpy_array_decimal_default_six_is_not_loosening(make_repo):
    head = "def test_t():\n"
    old, new = "    np.testing.assert_array_almost_equal(a, b)", "    np.testing.assert_array_almost_equal(a, b, decimal=6)"
    assert only(change(make_repo, PY, head + old + "\n", head + new + "\n"), "tolerance-loosened") == []


def test_huge_shift_is_not_evaluated(make_repo):
    import time
    head = "def test_t():\n"
    start = time.monotonic()
    findings = change(make_repo, PY, head + "    assert x == 1 << 3\n", head + "    assert x == 1 << 30000000000\n")
    assert time.monotonic() - start < 5
    assert len(only(findings, "expected-value-changed")) == 1


@pytest.mark.parametrize("old,new", [
    ("  expect(ok(x)).to.be.true;", "  expect(ok(x)).to.be.false;"),
    ("  expect(ok(x)).to.be.true;", "  expect(ok(x)).to.be.ok;"),
    ("  expect(find(x)).to.be.null;", "  expect(find(x)).to.be.undefined;"),
])
def test_chai_property_assertions(make_repo, old, new):
    head = "it('t', () => {\n"
    assert len(only(change(make_repo, JS, head + old + "\n});\n", head + new + "\n});\n"),
                    "expected-value-changed")) == 1


def test_chai_property_with_changed_subject_quiet(make_repo):
    head = "it('t', () => {\n"
    old, new = "  expect(ok(x)).to.be.true;", "  expect(ok(y)).to.be.false;"
    assert only(change(make_repo, JS, head + old + "\n});\n", head + new + "\n});\n"), "expected-value-changed") == []


def test_large_renamed_file_is_fast(make_repo):
    import time
    old = "".join("def test_{0}():\n    assert apply_discount({0}) == {0}\n\n\n".format(i) for i in range(6000))
    new = old.replace("apply_discount", "apply_rebate")
    repo = make_repo({PY: old})
    write(repo, {PY: new})
    start = time.monotonic()
    findings = run(repo)
    assert time.monotonic() - start < 10
    assert only(findings, "expected-value-changed") == []
