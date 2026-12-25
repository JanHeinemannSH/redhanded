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


# --- C# ----------------------------------------------------------------------------------------

CS = "tests/Shop.Tests/CartTests.cs"


def cs_test(*body):
    return ("public class CartTests\n{\n    [Fact]\n    public async Task Works()\n    {\n"
            + "".join("        {}\n".format(b) for b in body) + "    }\n}\n")


@pytest.mark.parametrize("old,new", [
    # xUnit
    ("Assert.Equal(8, r);", "Assert.NotNull(r);"),
    ("Assert.Equal(8m, r);", "Assert.NotNull((object)r);"),
    ("Assert.Equal(8, r);", "Assert.NotEqual(0, r);"),
    ("Assert.Equal(8, r);", "Assert.True(r > 0);"),
    ("Assert.Equal(8, r);", "Assert.True(r == 8 || r == 9);"),
    ("Assert.Equal(8, r);", "Assert.InRange(r, 0, 100);"),
    ("Assert.Equal(expected: 8, actual: r);", "Assert.IsType<int>(r);"),
    ("Assert.Equal(expected, r);", "Assert.NotNull(r);"),
    ("Assert.Equal(new[] { 1, 2 }, r);", "Assert.NotEmpty(r);"),
    ("Assert.Equal(new[] { 1, 2 }, r);", "Assert.True(r.Count > 0);"),
    ("Assert.Equal(\"abc\", r);", "Assert.Contains(\"a\", r);"),
    ("Assert.Equal(\"abc\", r);", "Assert.False(string.IsNullOrEmpty(r));"),
    ("Assert.Equal(8, r);", "Assert.True(r is not null);"),
    ("Assert.True(r == 8);", "Assert.True(r >= 8);"),
    ("Assert.Equal(8, await F(4));", "Assert.NotNull(await F(4));"),
    ("Assert.Equal(8, Cart.Fee(4, \"a, b\"));", "Assert.True(Cart.Fee(4, \"a, b\") > 0);"),
    # MSTest
    ("Assert.AreEqual(8, r);", "Assert.IsNotNull(r);"),
    ("Assert.AreEqual(8, r, \"fee\");", "Assert.IsTrue(r > 0, \"fee\");"),
    # NUnit
    ("Assert.That(r, Is.EqualTo(8));", "Assert.That(r, Is.Not.Null);"),
    ("Assert.That(r, Is.EqualTo(8));", "Assert.That(r, Is.GreaterThan(0));"),
    ("Assert.That(r, Is.EqualTo(8));", "Assert.That(r, Is.EqualTo(8).Or.EqualTo(9));"),
    ("Assert.That(r, Is.EqualTo(8));", "Assert.That(r > 0);"),
    # FluentAssertions
    ("r.Should().Be(8);", "r.Should().NotBeNull();"),
    ("r.Should().Be(8);", "r.Should().BeGreaterThan(0).And.BeLessThan(99);"),
    ("cart.Items[0].Fee(4).Should().Be(8, \"it is {0}\", x);", "cart.Items[0].Fee(4).Should().BePositive();"),
    ("r.Should().BeEquivalentTo(new[] { 1, 2 });", "r.Should().NotBeEmpty();"),
    ("r.Should().HaveCount(2);", "r.Should().HaveCountGreaterThan(0);"),
    # Shouldly
    ("r.ShouldBe(8);", "r.ShouldNotBeNull();"),
    ("r.ShouldBe(8);", "r.ShouldBeGreaterThan(0);"),
    # TUnit
    ("await Assert.That(r).IsEqualTo(8);", "await Assert.That(r).IsNotNull();"),
    ("await Assert.That(r).IsEqualTo(8);", "await Assert.That(r).IsGreaterThan(0);"),
    # from one library to another
    ("Assert.Equal(8, r);", "r.Should().NotBeNull();"),
])
def test_csharp_weakened(make_repo, old, new):
    assert lines(make_repo, CS, cs_test(old), cs_test(new)) == [6]


@pytest.mark.parametrize("old,new", [
    (["Assert.Equal(8, r);"], ["Assert.Equal(9, r);"]),
    (["Assert.Equal(8, r);"], ["Assert.NotNull(r);", "Assert.Equal(8, r);"]),
    (["Assert.Equal(8, r);"], ["Assert.Equal(", "    8,", "    r);"]),
    (["Assert.Equal(8, r);"], ["r.Should().Be(8);"]),
    (["Assert.Equal(8, r);"], ["Assert.That(r, Is.EqualTo(8));"]),
    (["Assert.Equal(8, r);"], ["r.ShouldBe(8);"]),
    (["Assert.AreEqual(8, r);"], ["Assert.IsTrue(r == 8);"]),
    (["Assert.Equal(true, r);"], ["Assert.True(r);"]),
    (["Assert.Equal(false, r);"], ["Assert.False(r);"]),
    (["Assert.Equal(null, r);"], ["Assert.Null(r);"]),
    (["Assert.Equal(1, r.Count);"], ["Assert.Single(r);"]),  # what the xUnit analyzers ask for
    (["Assert.Equal(0, r.Count);"], ["Assert.Empty(r);"]),
    (["Assert.Equal(new P(1, 2), r);"], ["Assert.NotNull(r);", "Assert.Equal(1, r.X);", "Assert.Equal(2, r.Y);"]),
    (["Assert.NotNull(r);"], ["Assert.Equal(8, r);"]),
    (["Assert.True(r > 1);"], ["Assert.True(r > 0);"]),
    (["r.Should().Be(8);"], ["r.Should().NotBeNull().And.Be(8);"]),
    (["r.Should().Be(true);"], ["r.Should().BeTrue();"]),
    (["Assert.Equal(8, r);"], ["Assert.Equal(8, r);", "// Assert.NotNull(r);"]),
])
def test_csharp_quiet(make_repo, old, new):
    assert lines(make_repo, CS, cs_test(*old), cs_test(*new)) == []


def test_csharp_weakened_in_a_renamed_class(make_repo):
    old = cs_test("Assert.Equal(8, r);")
    new = cs_test("Assert.NotNull(r);").replace("CartTests", "BasketTests")
    assert lines(make_repo, CS, old, new) == [6]


@pytest.mark.parametrize("text", [
    "Assert.Equal(", "r.Should()", "r.Should().", ".Should().Be(8);", "Assert.That(r).", "\"a.Should().Be(1)\".Should().Be(\"(\");",
    "Assert.True(r <", "Assert.True((((r)));", "x\n.Should()\n.Be(\n",
])
def test_csharp_broken_code_does_not_crash(make_repo, text):
    lines(make_repo, CS, cs_test(text), cs_test(text, "Assert.NotNull(r);"))
