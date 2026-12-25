"""assert-weakened: an exact check replaced by one that accepts more values."""
import pytest

from conftest import write
from redhanded.git import collect_changes
from redhanded.rules import run_rules

PY = "tests/test_a.py"
JS = "test/a.test.js"


def lines(make_repo, path, old, new):
    repo = make_repo({path: old, "src/a.py": "x = 1\n"})
    write(repo, {path: new, "src/a.py": "x = 2\n"})  # other code changed too: it still blocks
    found = [f for f in run_rules(collect_changes(repo, "HEAD"), {}, repo) if f.rule_id == "assert-weakened"]
    assert all(f.severity == "block" for f in found)
    return [f.line for f in found]


def py_test(*body):
    return "def test_a(self=None):\n    r = f(4)\n" + "".join("    {}\n".format(b) for b in body)


def js_test(*body):
    return "describe('a', () => {\n  it('works', () => {\n" + "".join("    {}\n".format(b) for b in body) + "  })\n})\n"


@pytest.mark.parametrize("old,new", [
    ("assert r == 8", "assert r is not None"),
    ("assert r == 8", "assert r"),
    ("assert r == 8", "assert r > 0"),
    ("assert r == 8", "assert 0 < r < 100"),
    ("assert r == 8", "assert r != 9"),
    ("assert r == 8", "assert r in (8, 9)"),
    ("assert r == 8", "assert r == 8 or r == 9"),
    ("assert r == 8", "assert isinstance(r, int)"),
    ("assert r == [1, 2]", "assert len(r) > 0"),
    ("assert r == 'abc'", "assert 'a' in r"),
    ("assert 8 == r", "assert r"),
    ("assert r == expected", "assert r"),
    ("assert r == pytest.approx(0.07)", "assert r > 0"),
    ("assert f(4) == 8", "assert f(4)"),
    ("self.assertEqual(r, 8)", "self.assertIsNotNone(r)"),
    ("self.assertEqual(8, r)", "self.assertTrue(r)"),
    ("self.assertEqual(r, 8)", "self.assertGreater(r, 0)"),
    ("self.assertEqual(r, 8)", "self.assertTrue(r > 0)"),
])
def test_python_weakened(make_repo, old, new):
    assert lines(make_repo, PY, py_test(old), py_test(new)) == [3]


@pytest.mark.parametrize("old,new", [
    (["assert r == 8"], ["assert r == 9"]),
    (["assert r == 8"], ["assert r is not None", "assert r == 8"]),
    (["assert r == 8"], ["assert (", "    r == 8", ")"]),
    (["assert r == 8"], ["assert r == pytest.approx(8)"]),
    (["assert r == 8"], ["self.assertEqual(r, 8)"]),
    (["assert r == U('a', 3)"], ["assert r is not None", "assert r.name == 'a'", "assert r.age == 3"]),
    (["assert r == True"], ["assert r"]),
    (["self.assertEqual(r, True)"], ["self.assertTrue(r)"]),
    (["assert r == False"], ["assert not r"]),
    (["assert r == None"], ["assert r is None"]),
    (["assert r > 1"], ["assert r > 0"]),
    (["assert r"], ["assert r == 8"]),
    (["assert r == 8", "assert g() == 1"], ["assert r == 8", "assert h() > 1"]),
])
def test_python_quiet(make_repo, old, new):
    assert lines(make_repo, PY, py_test(*old), py_test(*new)) == []


def test_python_weakened_over_several_lines_and_in_a_new_class(make_repo):
    old = "def test_a():\n    assert f(4) == (\n        8\n    )\n"
    new = "class TestA:\n    def test_a(self):\n        assert (\n            f(4) is not None\n        )\n"
    assert lines(make_repo, PY, old, new) == [3]


def test_same_check_in_another_test_does_not_count(make_repo):
    old = "def test_a():\n    assert f() == 1\n\n\ndef test_b():\n    assert g() == 1\n"
    new = "def test_a():\n    assert f() == 1\n\n\ndef test_b():\n    assert g() == 1\n    assert f() > 0\n"
    assert lines(make_repo, PY, old, new) == []


@pytest.mark.parametrize("old,new", [
    ("expect(r).toBe(8)", "expect(r).toBeDefined()"),
    ("expect(r).toBe(8)", "expect(r).toBeTruthy()"),
    ("expect(r).toHaveLength(2)", "expect(r).toBeDefined()"),
    ("expect(r).toEqual(8)", "expect(r).toBeGreaterThan(0)"),
    ("expect(r).toEqual({ a: 1 })", "expect(r).toEqual(expect.anything())"),
    ("expect(r).toBe(8)", "expect(r).toEqual(expect.any(Number))"),
    ("expect(r).toBe(8)", "expect(r).not.toBeNull()"),
    ("expect(r).toEqual([1, 2])", "expect(r.length).toBeGreaterThan(0)"),
    ("expect(r).toBe(8)", "expect(typeof r).not.toBe('string')"),
    ("await expect(r).resolves.toBe(8)", "await expect(r).resolves.toBeDefined()"),
    ("expect(r).to.equal(8)", "expect(r).to.be.a('number')"),
    ("expect(r).to.equal(8)", "expect(r).to.exist"),
    ("assert.strictEqual(r, 8)", "assert.ok(r)"),
    ("assert.equal(r, 8)", "assert(r)"),
])
def test_javascript_weakened(make_repo, old, new):
    assert lines(make_repo, JS, js_test(old), js_test(new)) == [3]


@pytest.mark.parametrize("old,new", [
    (["expect(r).toBe(8)"], ["expect(r).toBe(9)"]),
    (["expect(r).toBe(8)"], ["expect(r).toBeDefined()", "expect(r).toBe(8)"]),
    (["expect(r).toBe(8)"], ["expect(r)", "  .toBe(8)"]),
    (["expect(r).toBe(true)"], ["expect(r).toBeTruthy()"]),
    (["expect(r).toEqual({ a: 1 })"], ["expect(r).toBeDefined()", "expect(r.a).toBe(1)"]),
    (["expect(r).toBeDefined()"], ["expect(r).toBe(8)"]),
    (["assert.equal(r, 8)"], ["assert.strictEqual(r, 8)"]),
])
def test_javascript_quiet(make_repo, old, new):
    assert lines(make_repo, JS, js_test(*old), js_test(*new)) == []
