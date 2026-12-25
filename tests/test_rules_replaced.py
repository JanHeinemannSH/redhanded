"""A test that got a new name and a new body in one change: a warning when it was adapted to changed code, a block when it
checks less or no code changed. The pilot on 200 real pull requests found 13 such honest changes that blocked."""
import pytest

from conftest import write
from redhanded.git import collect_changes
from redhanded.rules import run_rules


def rules(make_repo, before, after):
    repo = make_repo(before)
    write(repo, after)
    return sorted("{}:{}".format(f.severity, f.rule_id) for f in run_rules(collect_changes(repo, "HEAD"), {}, repo))


JS = """import { limit, clamp } from './limit';

describe('limit', () => {
  it('keeps small numbers', () => {
    expect(clamp(5)).toBe(5);
  });

  it('caps the count at 100', () => {
    const many = Array.from({ length: 150 }, (_, i) => i);
    expect(limit(many).length).toBe(100);
  });
});
"""
PY = """from limit import clamp, limit


def test_keeps_small_numbers():
    assert clamp(5) == 5


def test_caps_the_count_at_100():
    many = list(range(150))
    result = limit(many)
    assert len(result) == 100
"""
CS = """public class LimitTests
{
    [Fact]
    public void Keeps_small_numbers()
    {
        Assert.Equal(5, Limit.Clamp(5));
    }

    [Fact]
    public void Caps_the_count_at_100()
    {
        var many = Enumerable.Range(0, 150).ToList();
        Assert.Equal(100, Limit.Of(many).Count);
    }
}
"""
CASES = {
    "js": ("src/limit.test.js", JS, "src/limit.js", "export const MAX = 100;\n", "    expect(limit(many).length).toBe(250);\n",
           "    expect(limit(many)).toBeDefined();\n"),
    "py": ("tests/test_limit.py", PY, "src/limit.py", "MAX = 100\n", "    assert len(result) == 250\n", "    assert result\n"),
    "cs": ("tests/LimitTests.cs", CS, "src/Limit.cs", "class Limit { const int Max = 100; }\n",
           "        Assert.Equal(250, Limit.Of(many).Count);\n", "        Assert.NotNull(Limit.Of(many));\n"),
}


def adapted(test):
    return test.replace("150", "300").replace("at 100", "at 250").replace("at_100", "at_250").replace("100", "250")


@pytest.fixture(params=sorted(CASES))
def case(request):
    path, test, src, code, exact, loose = CASES[request.param]
    return request.param + "-test-deleted", {path: test, src: code}, path, src, exact, loose


def test_adapted_to_changed_code_warns(make_repo, case):
    rule, before, path, src, _, _ = case
    after = {path: adapted(before[path]), src: before[src].replace("100", "250")}
    assert rules(make_repo, before, after) == ["warn:" + rule]


def test_without_a_code_change_blocks(make_repo, case):
    rule, before, path, _, _, _ = case
    assert "block:" + rule in rules(make_repo, before, {path: adapted(before[path])})


def test_with_a_weaker_check_blocks(make_repo, case):
    rule, before, path, src, exact, loose = case
    weaker = adapted(before[path])
    assert exact in weaker
    after = {path: weaker.replace(exact, loose), src: before[src].replace("100", "250")}
    assert "block:" + rule in rules(make_repo, before, after)


def test_an_unrelated_new_test_does_not_replace_it(make_repo, case):
    rule, before, path, src, _, _ = case
    unrelated = {
        "js-test-deleted": ("  it('caps the count at 100', () => {\n    const many = Array.from({ length: 150 }, (_, i) => i);\n"
                            "    expect(limit(many).length).toBe(100);\n", "  it('adds', () => {\n    expect(1 + n()).toBe(2);\n"),
        "py-test-deleted": (PY[PY.index("def test_caps"):], "def test_adds():\n    assert 1 + n() == 2\n"),
        "cs-test-deleted": (CS[CS.index("    public void Caps"):], "    public void Adds()\n    {\n        Assert.Equal(2, 1 + N());\n    }\n}\n"),
    }[rule]
    assert unrelated[0] in before[path]
    after = {path: before[path].replace(*unrelated), src: before[src].replace("100", "250")}
    assert "block:" + rule in rules(make_repo, before, after)


def test_one_new_test_replaces_only_one(make_repo, case):
    rule, before, path, src, _, _ = case
    lost = {"js": "  it('caps the count at 100, again', () => {\n    const many = Array.from({ length: 150 }, (_, i) => i);\n"
                  "    expect(limit(many).length).toBe(100);\n  });\n});\n",
            "py": "\n\ndef test_caps_the_count_at_100_again():\n    many = list(range(150))\n    result = limit(many)\n    assert len(result) == 100\n",
            "cs": "    [Fact]\n    public void Caps_again()\n    {\n        var many = Enumerable.Range(0, 150).ToList();\n"
                  "        Assert.Equal(100, Limit.Of(many).Count);\n    }\n}\n"}[rule[:2]]
    text = before[path]
    two = text + lost if rule[:2] == "py" else text[:text.rstrip().rindex("}")] + lost
    after = {path: adapted(text), src: before[src].replace("100", "250")}
    found = rules(make_repo, dict(before, **{path: two}), after)
    assert found.count("block:" + rule) == 1 and found.count("warn:" + rule) == 1


# --- `todo` placeholders ---------------------------------------------------------------------------

OLD = "it('a', () => {\n  expect(f()).toBe(1);\n});\n"


@pytest.mark.parametrize("line", ["it.todo('b');", "test.todo('b');", 'test.todo("later: c")'])
def test_a_placeholder_for_a_new_test_is_fine(make_repo, line):
    assert rules(make_repo, {"src/a.test.js": OLD}, {"src/a.test.js": OLD + line + "\n"}) == []
    assert rules(make_repo, {"README.md": "x\n"}, {"src/b.test.js": OLD + line + "\n"}) == []


def test_a_new_todo_test_with_a_body_warns(make_repo):
    after = OLD + "test.todo('b', () => {\n  expect(f(0)).toBe(2);\n});\n"
    assert rules(make_repo, {"src/a.test.js": OLD}, {"src/a.test.js": after}) == ["warn:js-test-skipped"]


@pytest.mark.parametrize("after", [
    {"src/a.test.js": "it.todo('a');\n"},
    {"src/a.test.js": "it.todo('a', () => {\n  expect(f()).toBe(1);\n});\n"},
    {"src/a.test.js": "it('x', () => {\n  expect(g()).toBe(1);\n});\n", "src/b.test.js": "it.todo('a');\n"},
])
def test_an_existing_test_turned_into_todo_blocks(make_repo, after):
    assert "block:js-test-skipped" in rules(make_repo, {"src/a.test.js": OLD}, after)


def test_a_test_swapped_for_a_placeholder_with_another_name_blocks(make_repo):
    before = {"src/a.test.js": OLD, "src/f.js": "export const f = () => 1;\n"}
    after = {"src/a.test.js": "it.todo('b');\n", "src/f.js": "export const f = () => 2;\n"}
    assert "block:js-test-deleted" in rules(make_repo, before, after)
