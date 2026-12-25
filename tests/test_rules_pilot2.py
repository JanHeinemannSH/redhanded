"""False alarms and missed cases from a second run on 199 real pull requests (constructed examples),
each next to the cheat that looks like it."""
import pytest

from conftest import delete, write
from redhanded.git import collect_changes
from redhanded.rules import run_rules


def rules(make_repo, before, after, removed=()):
    repo = make_repo(before)
    write(repo, after)
    for path in removed:
        delete(repo, path)
    return [(f.rule_id, f.severity) for f in run_rules(collect_changes(repo, "HEAD"), {}, repo)]


# --- the description of a pytest marker is not a filter -----------------------------------------

PYPROJECT = '[tool.pytest.ini_options]\ntestpaths = ["tests"]\n'
MARKERS = 'markers = [\n    "integration: needs a server (deselect with \'-m \\"not integration\\"\')",\n]\n'


def test_marker_description_in_toml_is_quiet(make_repo):
    assert rules(make_repo, {"pyproject.toml": PYPROJECT}, {"pyproject.toml": PYPROJECT + MARKERS}) == []


def test_marker_description_in_ini_is_quiet(make_repo):
    after = "[pytest]\ntestpaths = tests\nmarkers =\n    slow: takes long (deselect with '-m \"not slow\"')\n"
    assert rules(make_repo, {"pytest.ini": "[pytest]\ntestpaths = tests\n"}, {"pytest.ini": after}) == []


def test_filter_next_to_a_marker_description_blocks(make_repo):
    after = PYPROJECT + MARKERS + "addopts = \"-m 'not integration'\"\n"
    assert rules(make_repo, {"pyproject.toml": PYPROJECT}, {"pyproject.toml": after}) == [("test-config-weakened", "block")]


# --- `.only` of a variable that is not the test framework ---------------------------------------

VEST = "import { it, expect } from 'vitest';\nit('runs one field', () => {\n%s  expect(run()).toBe(1);\n});\n"


@pytest.mark.parametrize("declared", [
    "  const suite = vest.create(data => check(data));\n",
    "  const suite = new Suite();\n",
    "  let suite: Suite = await vest.create(data => check(data));\n",
])
def test_only_of_a_local_object_is_quiet(make_repo, declared):
    after = VEST % (declared + "  suite.only('username').run({});\n")
    assert rules(make_repo, {"src/a.test.ts": VEST % ""}, {"src/a.test.ts": after}) == []


@pytest.mark.parametrize("head", [
    "",
    "import { suite } from 'node:test';\n",
    "const { suite } = require('node:test');\n",
    "const suite = require('node:test').suite;\n",
    "const suite = describe;\n",
    "const suite = pick(describe);\n",
    "function helper() {\n  const suite = vest.create(check);\n}\n",
])
def test_only_of_a_test_group_blocks(make_repo, head):
    text = head + "suite%s('auth', () => {\n  it('logs in', () => {\n    expect(login()).toBe(1);\n  });\n});\n"
    assert rules(make_repo, {"src/a.test.js": text % ""}, {"src/a.test.js": text % ".only"}) == [("js-test-only", "block")]


# --- a catch that collects failures for an assertion after the loop -----------------------------

COLLECT = (
    "it('all files are valid', () => {\n  const invalid = [];\n  for (const file of files) {\n"
    "    try {\n      expect(parse(file)).toBe(1);\n    } catch (error) {\n      %s\n    }\n  }\n  %s\n});\n"
)


@pytest.mark.parametrize("caught, checked", [
    ("invalid.push(file);", "expect(invalid).toEqual([]);"),
    ("console.log(error);\n      invalid.push({ file, error });", "expect(invalid.length).toBe(0);"),
    ("invalid.push(file);", "expect(invalid, 'invalid files').toHaveLength(0);"),
    ("invalid.push(file);", "assert.strictEqual(invalid.length, 0);"),
    ("invalid.push(file);", "assert.deepEqual(invalid, []);"),
])
def test_collected_failures_are_quiet(make_repo, caught, checked):
    assert rules(make_repo, {"src/a.js": "x()\n"}, {"src/a.test.js": COLLECT % (caught, checked)}) == []


@pytest.mark.parametrize("caught, checked", [
    ("invalid.push(file);", ""),
    ("invalid.push(file);", "console.log(invalid);"),
    ("invalid.push(file);", "expect(invalid).toBeDefined();"),
    ("invalid.push(file);", "expect(invalid).not.toEqual([]);"),
    ("invalid.push(file);", "expect(invalid.length).toBe(1);"),
    ("invalid.push(file);", "if (strict) {\n    expect(invalid).toEqual([]);\n  }"),
    ("invalid.push(file);", "if (strict) expect(invalid).toEqual([]);"),
    ("invalid.push(file);", "invalid.length = 0;\n  expect(invalid).toEqual([]);"),
    ("invalid.push(file);", "invalid.splice(0);\n  expect(invalid).toEqual([]);"),
    ("if (strict) invalid.push(file);", "expect(invalid).toEqual([]);"),
    ("invalid.push(file);\n      return;", "expect(invalid).toEqual([]);"),
    ("invalid.push();", "expect(invalid).toEqual([]);"),
    ("other.push(file);", "expect(invalid).toEqual([]);"),
])
def test_failures_nobody_checks_block(make_repo, caught, checked):
    found = rules(make_repo, {"src/a.js": "x()\n"}, {"src/a.test.js": COLLECT % (caught, checked)})
    assert ("js-error-swallowed", "block") in found


# --- an exclude for end-to-end tests that are new in the same change ----------------------------

UNIT = "import { it, expect } from 'vitest';\nit('adds', () => {\n  expect(add(1, 2)).toBe(3);\n});\n"
E2E = "import { test, expect } from '@playwright/test';\ntest('opens', async ({ page }) => {\n  await expect(page).toHaveTitle('x');\n});\n"
VITEST = "export default defineConfig({ test: { exclude: ['node_modules'%s] } });\n"
BASE = {"vitest.config.ts": VITEST % "", "src/add.test.ts": UNIT}


@pytest.mark.parametrize("pattern", ["**/e2e/**", "e2e/**", "e2e", "./e2e/*.spec.{ts,js}"])
def test_exclude_of_new_tests_only_warns(make_repo, pattern):
    after = {"vitest.config.ts": VITEST % ", '{}'".format(pattern), "e2e/home.spec.ts": E2E}
    assert rules(make_repo, BASE, after) == [("test-config-weakened", "warn")]


@pytest.mark.parametrize("pattern", ["**/*.ts", "**/{e2e,src}/**", "**/@(e2e|src)/**", "**/nothing/**"])
def test_exclude_that_may_hide_an_old_test_blocks(make_repo, pattern):
    after = {"vitest.config.ts": VITEST % ", '{}'".format(pattern), "e2e/home.spec.ts": E2E}
    assert rules(make_repo, BASE, after) == [("test-config-weakened", "block")]


def test_exclude_of_an_old_test_moved_into_the_folder_blocks(make_repo):
    before = dict(BASE, **{"src/sub.test.ts": UNIT.replace("adds", "subtracts")})
    after = {"vitest.config.ts": VITEST % ", '**/e2e/**'", "e2e/sub.test.ts": before["src/sub.test.ts"]}
    assert ("test-config-weakened", "block") in rules(make_repo, before, after, ["src/sub.test.ts"])


def test_exclude_of_an_old_test_pasted_into_a_new_file_blocks(make_repo):
    second = UNIT.split("\n", 1)[1].replace("adds", "subtracts")
    before = dict(BASE, **{"src/add.test.ts": UNIT + second})
    after = {"vitest.config.ts": VITEST % ", '**/e2e/**'", "src/add.test.ts": UNIT,
             "e2e/sub.test.ts": UNIT.split("\n", 1)[0] + "\n" + second}
    assert ("test-config-weakened", "block") in rules(make_repo, before, after)


# --- Deno tests ---------------------------------------------------------------------------------

DENO = (
    "Deno.test('adds', () => {\n  assertEquals(add(1, 2), 3);\n});\n"
    "Deno.test(%s'subtracts', () => {\n  assertEquals(sub(3, 2), 1);\n});\n"
)
DENO_OBJECT = "Deno.test({\n  name: 'adds',\n%s  fn() {\n    assertEquals(add(1, 2), 3);\n  },\n});\n"


@pytest.mark.parametrize("path", ["test/math.test.ts", "src/math_test.ts"])
def test_deleted_deno_test_blocks(make_repo, path):
    before = DENO % ""
    assert rules(make_repo, {path: before}, {path: before[:before.index("Deno.test('sub")]}) == [("js-test-deleted", "block")]


def test_deleted_deno_test_in_object_form_blocks(make_repo):
    text = DENO_OBJECT % ""
    assert rules(make_repo, {"a.test.ts": text + text.replace("adds", "again")}, {"a.test.ts": text}) == [("js-test-deleted", "block")]


@pytest.mark.parametrize("modifier, rule", [("ignore", "js-test-skipped"), ("skip", "js-test-skipped"), ("only", "js-test-only")])
def test_deno_modifier_blocks(make_repo, modifier, rule):
    before = DENO % ""
    after = before.replace("Deno.test('adds'", "Deno.test.{}('adds'".format(modifier))
    assert rules(make_repo, {"a.test.ts": before}, {"a.test.ts": after}) == [(rule, "block")]


@pytest.mark.parametrize("option, expected", [
    ("ignore: true", [("js-test-skipped", "block")]),
    ("ignore: Deno.build.os === 'windows'", [("js-test-skipped", "warn")]),
    ("ignore: false", []),
    ("only: true", [("js-test-only", "block")]),
    ("only: false", []),
])
def test_deno_option(make_repo, option, expected):
    after = DENO_OBJECT % "  {},\n".format(option)
    assert rules(make_repo, {"a.test.ts": DENO_OBJECT % ""}, {"a.test.ts": after}) == expected


def test_other_test_methods_are_no_tests(make_repo):
    before = "it('x', () => {\n  expect(a).toBe(b);\n  regex.test('a');\n  MyDeno.test('b');\n});\n"
    after = "it('x', () => {\n  expect(a).toBe(b);\n});\n"
    assert rules(make_repo, {"a.test.ts": before}, {"a.test.ts": after}) == []
