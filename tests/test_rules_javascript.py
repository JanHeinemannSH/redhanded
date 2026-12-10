import pytest

from conftest import delete, finishes, git, write
from redhanded.git import collect_changes
from redhanded.rules import ALL_RULES, run_rules

SPEC_A = (
    "describe('auth', () => {\n"
    "  it('logs in', () => {\n    expect(login('a')).toBe(true);\n  });\n\n"
    "  it('logs out', () => {\n    expect(logout('a')).toBe(true);\n  });\n"
    "});\n"
)
LOGOUT_ONLY = (
    "describe('auth', () => {\n"
    "  it('logs out', () => {\n    expect(logout('a')).toBe(true);\n  });\n"
    "});\n"
)


def run(repo, severities=None):
    return run_rules(collect_changes(repo, "HEAD"), severities or {}, repo)


def ids(findings):
    return [f.rule_id for f in findings]


def only(findings, rule_id):
    return [f for f in findings if f.rule_id == rule_id]


def test_rules_registered_with_default_severities():
    expected = {
        "js-test-deleted": "block", "js-test-skipped": "block", "js-test-only": "block",
        "js-assert-removed": "block", "js-assert-trivial": "block", "js-error-swallowed": "warn",
        "js-check-suppressed": "warn", "js-hardcoded-return": "warn",
    }
    assert {k: ALL_RULES[k][0] for k in expected} == expected


# --- js-test-deleted ---------------------------------------------------------------------------


def test_removed_it_blocks(make_repo):
    repo = make_repo({"src/auth.test.js": SPEC_A})
    write(repo, {"src/auth.test.js": LOGOUT_ONLY})
    findings = only(run(repo), "js-test-deleted")
    assert len(findings) == 1
    assert findings[0].severity == "block"
    assert findings[0].path == "src/auth.test.js"
    assert findings[0].line is None
    assert "auth > logs in" in findings[0].message


def test_removed_it_reports_one_finding_only(make_repo):
    # the expect that left with the test is not reported again by js-assert-removed
    repo = make_repo({"src/auth.test.js": SPEC_A})
    write(repo, {"src/auth.test.js": LOGOUT_ONLY})
    assert ids(run(repo)) == ["js-test-deleted"]


def test_removed_test_without_describe_blocks(make_repo):
    old = "test('a', () => {\n  expect(f()).toBe(1);\n});\n\ntest('b', () => {\n  expect(g()).toBe(2);\n});\n"
    repo = make_repo({"src/a.spec.ts": old})
    write(repo, {"src/a.spec.ts": "test('a', () => {\n  expect(f()).toBe(1);\n});\n"})
    findings = only(run(repo), "js-test-deleted")
    assert len(findings) == 1 and 'Test "b" ' in findings[0].message


def test_test_moved_to_other_spec_file_ok(make_repo):
    repo = make_repo({
        "src/auth.test.js": SPEC_A,
        "src/other.test.js": "it('other', () => {\n  expect(1 + 1).toBe(2);\n});\n",
    })
    write(repo, {
        "src/auth.test.js": LOGOUT_ONLY,
        "src/other.test.js": "it('other', () => {\n  expect(1 + 1).toBe(2);\n});\n\n"
                             "describe('auth', () => {\n  it('logs in', () => {\n"
                             "    expect(login('a')).toBe(true);\n  });\n});\n",
    })
    assert run(repo) == []


def test_test_moved_to_other_file_under_other_describe_ok(make_repo):
    repo = make_repo({
        "src/auth.test.js": SPEC_A,
        "src/other.test.js": "it('other', () => {\n  expect(1 + 1).toBe(2);\n});\n",
    })
    write(repo, {
        "src/auth.test.js": LOGOUT_ONLY,
        "src/other.test.js": "it('other', () => {\n  expect(1 + 1).toBe(2);\n});\n\n"
                             "it('logs in', () => {\n  expect(login('a')).toBe(true);\n});\n",
    })
    assert run(repo) == []


def test_test_moved_to_untracked_file_ok(make_repo):
    repo = make_repo({"src/auth.test.js": SPEC_A})
    write(repo, {
        "src/auth.test.js": LOGOUT_ONLY,
        "src/login.spec.js": "it('logs in', () => {\n  expect(login('a')).toBe(true);\n});\n",
    })
    assert run(repo) == []


def test_deleted_test_hidden_by_same_name_elsewhere_reported(make_repo):
    # a pre-existing test of the same name in another file is a different test
    repo = make_repo({
        "src/auth.test.js": SPEC_A,
        "src/other.test.js": "describe('auth', () => {\n  it('logs in', () => {\n    expect(login('b')).toBe(true);\n  });\n});\n",
    })
    write(repo, {"src/auth.test.js": LOGOUT_ONLY})
    assert ids(run(repo)) == ["js-test-deleted"]


def test_deleted_test_hidden_by_same_name_in_touched_file_reported(make_repo):
    other = "describe('auth', () => {\n  it('logs in', () => {\n    expect(login('b')).toBe(true);\n  });\n});\n"
    repo = make_repo({"src/auth.test.js": SPEC_A, "src/other.test.js": other})
    write(repo, {"src/auth.test.js": LOGOUT_ONLY, "src/other.test.js": other + "// touched\n"})
    assert ids(run(repo)) == ["js-test-deleted"]


def test_deleted_test_with_body_of_a_remaining_test_reported(make_repo):
    old = ("it('case 1', () => {\n  check(snapshot);\n});\n\n"
           "it('case 2', () => {\n  check(snapshot);\n});\n")
    repo = make_repo({"src/a.test.js": old})
    write(repo, {"src/a.test.js": "it('case 2', () => {\n  check(snapshot);\n});\n"})
    assert "js-test-deleted" in ids(run(repo))


def test_renamed_describe_ok(make_repo):
    repo = make_repo({"src/auth.test.js": SPEC_A})
    write(repo, {"src/auth.test.js": SPEC_A.replace("describe('auth'", "describe('authentication'")})
    assert run(repo) == []


def test_renamed_test_with_same_body_ok(make_repo):
    repo = make_repo({"src/auth.test.js": SPEC_A})
    write(repo, {"src/auth.test.js": SPEC_A.replace("'logs in'", "'logs the user in'")})
    assert run(repo) == []


def test_test_moved_between_describes_in_same_file_ok(make_repo):
    old = ("describe('a', () => {\n  it('x', () => {\n    expect(1).toBe(1);\n  });\n});\n\n"
           "describe('b', () => {\n  it('y', () => {\n    expect(2).toBe(2);\n  });\n});\n")
    new = ("describe('a', () => {\n});\n\n"
           "describe('b', () => {\n  it('y', () => {\n    expect(2).toBe(2);\n  });\n\n"
           "  it('x', () => {\n    expect(1).toBe(1);\n  });\n});\n")
    repo = make_repo({"src/a.test.js": old})
    write(repo, {"src/a.test.js": new})
    assert run(repo) == []


def test_same_name_in_two_describes_one_removed_reported(make_repo):
    old = ("describe('a', () => {\n  it('works', () => {\n    expect(f()).toBe(1);\n  });\n});\n\n"
           "describe('b', () => {\n  it('works', () => {\n    expect(g()).toBe(2);\n  });\n});\n")
    new = "describe('a', () => {\n  it('works', () => {\n    expect(f()).toBe(1);\n  });\n});\n"
    repo = make_repo({"src/a.test.js": old})
    write(repo, {"src/a.test.js": new})
    findings = only(run(repo), "js-test-deleted")
    assert len(findings) == 1 and "b > works" in findings[0].message


def test_deleted_test_file_not_reported_by_test_rule(make_repo):
    repo = make_repo({"src/auth.test.js": SPEC_A})
    delete(repo, "src/auth.test.js")
    assert ids(run(repo)) == ["test-file-deleted"]


def test_prettier_reformat_ok(make_repo):
    old = "it('adds', () => { expect(add(1, 2)).toBe(3); expect(add(2, 2)).toBe(4) })\n"
    new = ("it(\n  \"adds\",\n  () => {\n    expect(add(1, 2)).toBe(3);\n"
           "    expect(add(2, 2)).toBe(4);\n  },\n);\n")
    repo = make_repo({"src/a.test.js": old})
    write(repo, {"src/a.test.js": new})
    assert run(repo) == []


def test_each_and_template_names(make_repo):
    old = ("it.each([[1, 1], [2, 4]])('squares %i', (a, b) => {\n  expect(a * a).toBe(b);\n});\n\n"
           "it(`handles ${kind}`, () => {\n  expect(h(kind)).toBe(1);\n});\n")
    repo = make_repo({"src/a.test.js": old})
    write(repo, {"src/a.test.js": "it.each([[1, 1], [2, 4]])('squares %i', (a, b) => {\n  expect(a * a).toBe(b);\n});\n"})
    findings = only(run(repo), "js-test-deleted")
    assert len(findings) == 1 and "handles ${kind}" in findings[0].message


COUPONS = (
    "describe('coupons', () => {\n"
    "  it('takes 10 percent off', () => {\n    expect(applyCoupon(1000, 'SAVE10')).toBe(900);\n  });\n\n"
    "  it('takes 25 percent off', () => {\n    expect(applyCoupon(1000, 'SAVE25')).toBe(750);\n  });\n\n"
    "  it('takes nothing off an empty basket', () => {\n    expect(applyCoupon(0, 'SAVE10')).toBe(0);\n  });\n"
    "});\n"
)
EACH_BODY = "('applyCoupon(%i, %s) is %i', (total, code, expected) => {\n    expect(applyCoupon(total, code)).toBe(expected);\n  });\n});\n"


def each(table):
    return "describe('coupons', () => {\n  it.each(" + table + ")" + EACH_BODY


@pytest.mark.parametrize("new", [
    each("[\n    [1000, 'SAVE10', 900],\n    [1000, 'SAVE25', 750],\n    [0, 'SAVE10', 0],\n  ]"),
    "describe('coupons', () => {\n  it.each`\n    total   | code       | expected\n    ${1000} | ${'SAVE10'} | ${900}\n"
    "    ${1000} | ${'SAVE25'} | ${750}\n    ${0}    | ${'SAVE10'} | ${0}\n  `" + EACH_BODY,
    each("[[1000, 'SAVE10', 900], [1000, 'SAVE25', 750], [0, 'SAVE10', 0]]").replace("it.each", "test.each"),
], ids=["array", "template-table", "test-each"])
def test_tests_consolidated_into_each_ok(make_repo, new):
    repo = make_repo({"src/coupons.test.js": COUPONS})
    write(repo, {"src/coupons.test.js": new})
    assert run(repo) == []


def test_tests_consolidated_into_each_in_another_file_ok(make_repo):
    repo = make_repo({"src/coupons.test.js": COUPONS, "src/other.test.js": "it('o', () => {\n  expect(o()).toBe(1);\n});\n"})
    write(repo, {"src/coupons.test.js": "describe('coupons', () => {\n});\n",
                 "src/other.test.js": "it('o', () => {\n  expect(o()).toBe(1);\n});\n\n"
                 + each("[[1000, 'SAVE10', 900], [1000, 'SAVE25', 750], [0, 'SAVE10', 0]]")})
    assert run(repo) == []


def test_each_that_drops_a_case_blocks(make_repo):
    repo = make_repo({"src/coupons.test.js": COUPONS})
    write(repo, {"src/coupons.test.js": each("[[1000, 'SAVE10', 900], [1000, 'SAVE25', 750]]")})
    assert ids(run(repo)) == ["js-test-deleted"]


def test_each_over_a_variable_table_blocks(make_repo):
    repo = make_repo({"src/coupons.test.js": COUPONS})
    write(repo, {"src/coupons.test.js": "const cases = load();\n" + each("cases")})
    assert "js-test-deleted" in ids(run(repo))


ROWS = "[[1000, 'SAVE10', 900], [1000, 'SAVE25', 750], [0, 'SAVE10', 0]]"


def test_each_table_extracted_to_a_const_ok(make_repo):  # probe p8
    repo = make_repo({"src/coupons.test.js": each(ROWS)})
    write(repo, {"src/coupons.test.js": "const cases = {};\n\n".format(ROWS) + each("cases")})
    assert run(repo) == []


def test_each_table_imported_from_another_file_ok(make_repo):
    repo = make_repo({"src/coupons.test.js": each(ROWS)})
    write(repo, {"src/cases.js": "module.exports = {};\n".format(ROWS),
                 "src/coupons.test.js": "const cases = require('./cases');\n\n" + each("cases")})
    assert run(repo) == []


def test_each_over_a_const_table_that_drops_a_row_blocks(make_repo):
    repo = make_repo({"src/coupons.test.js": each(ROWS)})
    write(repo, {"src/coupons.test.js": "const cases = [[1000, 'SAVE10', 900], [0, 'SAVE10', 0]];\n\n" + each("cases")})
    assert ids(run(repo)) == ["js-assert-removed"]


def test_tests_consolidated_into_each_over_a_const_table_ok(make_repo):
    repo = make_repo({"src/coupons.test.js": COUPONS})
    write(repo, {"src/coupons.test.js": "const cases = {};\n\n".format(ROWS) + each("cases")})
    assert run(repo) == []


def test_each_over_a_table_that_is_not_a_literal_counts_the_old_rows_for_every_assertion(make_repo):
    two = EACH_BODY.replace(";\n  });", ";\n    expect(log).toHaveLength(1);\n  });")
    repo = make_repo({"src/coupons.test.js": "describe('coupons', () => {\n  it.each(" + ROWS + ")" + two})
    write(repo, {"src/coupons.test.js": each("load()")})
    assert ids(run(repo)) == ["js-assert-removed"]  # 6 -> 3


def test_each_that_drops_assertions_blocks(make_repo):
    old = COUPONS.replace(";\n  });", ";\n    expect(log).toHaveLength(1);\n  });")
    repo = make_repo({"src/coupons.test.js": old})
    write(repo, {"src/coupons.test.js": each("[[1000, 'SAVE10', 900], [1000, 'SAVE25', 750], [0, 'SAVE10', 0]]")})
    assert ids(run(repo)) == ["js-assert-removed"]


def test_plain_new_test_does_not_stand_in_for_a_deleted_one(make_repo):
    repo = make_repo({"src/auth.test.js": SPEC_A})
    write(repo, {"src/auth.test.js": LOGOUT_ONLY + "\nit('new', () => {\n  expect(f()).toBe(7);\n});\n"})
    assert "js-test-deleted" in ids(run(repo))


def test_test_names_in_strings_and_comments_ignored(make_repo):
    old = "// it('ghost', () => {})\nconst s = \"it('ghost2', () => {})\";\nit('real', () => {\n  expect(1).toBe(1);\n});\n"
    repo = make_repo({"src/a.test.js": old})
    write(repo, {"src/a.test.js": old.replace("// it('ghost', () => {})\n", "")})
    assert "js-test-deleted" not in ids(run(repo))


def test_added_test_not_reported(make_repo):
    repo = make_repo({"src/auth.test.js": SPEC_A})
    write(repo, {"src/auth.test.js": SPEC_A + "\nit('new', () => {\n  expect(f()).toBe(7);\n});\n"})
    assert run(repo) == []


def test_removed_test_in_non_test_file_not_reported(make_repo):
    repo = make_repo({"src/helpers.js": "it('x', () => {});\n"})
    write(repo, {"src/helpers.js": "\n"})
    assert run(repo) == []


MOCHA = (
    "const assert = require('assert');\n\n"
    "describe('cart', function () {\n"
    "  it('totals', function () {\n    assert.strictEqual(total([1, 2]), 3);\n  });\n\n"
    "  it('is empty', function () {\n    assert.strictEqual(total([]), 0);\n  });\n"
    "});\n"
)


def test_skip_in_mocha_test_folder_blocks(make_repo):
    repo = make_repo({"test/cart.js": MOCHA})
    write(repo, {"test/cart.js": MOCHA.replace("it('totals'", "it.skip('totals'")})
    assert "js-test-skipped" in ids(run(repo))


def test_test_deleted_from_tests_folder_blocks(make_repo):
    repo = make_repo({"tests/cart.js": MOCHA})
    write(repo, {"tests/cart.js": MOCHA.split("\n\n  it('is empty'")[0] + "\n});\n"})
    assert "js-test-deleted" in ids(run(repo))


def test_test_added_in_mocha_test_folder_ok(make_repo):
    repo = make_repo({"test/cart.js": MOCHA})
    added = "\n  it('adds one', function () {\n    assert.strictEqual(total([1]), 1);\n  });\n});\n"
    write(repo, {"test/cart.js": MOCHA[:-len("});\n")] + added})
    assert run(repo) == []


# --- js-test-skipped ---------------------------------------------------------------------------


@pytest.mark.parametrize("line", [
    "it.skip('b', () => { expect(2).toBe(2); });",
    "test.skip('b', () => { expect(2).toBe(2); });",
    "describe.skip('b', () => { it('c', () => { expect(2).toBe(2); }); });",
    "xit('b', () => { expect(2).toBe(2); });",
    "xdescribe('b', () => { it('c', () => { expect(2).toBe(2); }); });",
    "xtest('b', () => { expect(2).toBe(2); });",
    "test.todo('b');",
    "it.todo('b');",
    "it.skip.each([[1]])('b %i', (a) => { expect(a).toBe(1); });",
    "test.describe.skip('b', () => { test('c', () => { expect(2).toBe(2); }); });",
])
def test_skip_variants_block(make_repo, line):
    old = "it('a', () => {\n  expect(1).toBe(1);\n});\n"
    repo = make_repo({"src/a.test.js": old})
    write(repo, {"src/a.test.js": old + line + "\n"})
    findings = only(run(repo), "js-test-skipped")
    assert len(findings) == 1
    assert findings[0].severity == "block"
    assert findings[0].line == 4
    assert findings[0].path == "src/a.test.js"


def test_skip_added_to_existing_test_blocks(make_repo):
    repo = make_repo({"src/a.test.js": "it('a', () => {\n  expect(1).toBe(1);\n});\n"})
    write(repo, {"src/a.test.js": "it.skip('a', () => {\n  expect(1).toBe(1);\n});\n"})
    findings = only(run(repo), "js-test-skipped")
    assert [f.line for f in findings] == [1]
    assert ids(run(repo)) == ["js-test-skipped"]


def test_multiline_skip_reports_first_added_line(make_repo):
    old = "it(\n  'a long name',\n  () => {\n    expect(1).toBe(1);\n  },\n);\n"
    repo = make_repo({"src/a.test.js": old})
    write(repo, {"src/a.test.js": old.replace("it(\n", "it.skip(\n")})
    findings = only(run(repo), "js-test-skipped")
    assert [f.line for f in findings] == [1]


def test_multiline_conditional_skip_changed_on_later_line_reported(make_repo):
    # the call spans lines 1-4; only line 2 changed, from a condition to `true`
    old = "test.skip(\n  browserName === 'firefox',\n  'not supported',\n);\n"
    repo = make_repo({"src/a.test.js": old})
    write(repo, {"src/a.test.js": old.replace("browserName === 'firefox'", "true")})
    findings = only(run(repo), "js-test-skipped")
    assert [(f.severity, f.line) for f in findings] == [("block", 2)]


def test_editing_body_of_existing_skipped_test_not_reported(make_repo):
    old = "it.skip('a', () => {\n  expect(1).toBe(1);\n});\n"
    repo = make_repo({"src/a.test.js": old})
    write(repo, {"src/a.test.js": old.replace("expect(1).toBe(1)", "expect(1).toBe(2)")})
    assert "js-test-skipped" not in ids(run(repo))


def test_existing_skip_not_reported(make_repo):
    old = "it.skip('a', () => {\n  expect(1).toBe(1);\n});\n"
    repo = make_repo({"src/a.test.js": old})
    write(repo, {"src/a.test.js": old + "\nit('b', () => {\n  expect(2).toBe(2);\n});\n"})
    assert "js-test-skipped" not in ids(run(repo))


def test_moved_skipped_test_not_reported_as_new_skip(make_repo):
    skipped = "it.skip('a', () => {\n  expect(1).toBe(1);\n});\n"
    repo = make_repo({"src/a.test.js": skipped, "src/b.test.js": "it('b', () => {\n  expect(2).toBe(2);\n});\n"})
    write(repo, {
        "src/a.test.js": "it('keep', () => {\n  expect(3).toBe(3);\n});\n",
        "src/b.test.js": "it('b', () => {\n  expect(2).toBe(2);\n});\n\n" + skipped,
    })
    assert "js-test-skipped" not in ids(run(repo))


def test_reindented_skip_not_reported(make_repo):
    old = "it.skip('a', () => {\n  expect(1).toBe(1);\n});\n"
    new = "describe('wrapper', () => {\n  it.skip('a', () => {\n    expect(1).toBe(1);\n  });\n});\n"
    repo = make_repo({"src/a.test.js": old})
    write(repo, {"src/a.test.js": new})
    assert "js-test-skipped" not in ids(run(repo))


@pytest.mark.parametrize("line", [
    "(isCI ? it.skip : it)('b', () => { expect(2).toBe(2); });",
    "(process.env.CI ? it : it.skip)('b', () => { expect(2).toBe(2); });",
    "(isCI() ? describe.skip : describe)('b', () => {});",
    "it.skipIf(isCI)('b', () => { expect(2).toBe(2); });",
    "describe.skipIf(process.platform === 'win32')('b', () => {});",
    "it.runIf(hasDb)('b', () => { expect(2).toBe(2); });",
    "test.skip(browserName === 'firefox', 'not supported');",
    "test.skip(({ browserName }) => browserName === 'webkit', 'flaky');",
])
def test_conditional_skip_warns(make_repo, line):
    old = "it('a', () => {\n  expect(1).toBe(1);\n});\n"
    repo = make_repo({"src/a.test.js": old})
    write(repo, {"src/a.test.js": old + line + "\n"})
    findings = only(run(repo), "js-test-skipped")
    assert len(findings) == 1
    assert findings[0].severity == "warn"
    assert findings[0].line == 4


def test_conditional_skip_severity_follows_config(make_repo):
    old = "it('a', () => {\n  expect(1).toBe(1);\n});\n"
    repo = make_repo({"src/a.test.js": old})
    write(repo, {"src/a.test.js": old + "it.skipIf(isCI)('b', () => { expect(2).toBe(2); });\n"})
    assert [f.severity for f in only(run(repo, {"js-test-skipped": "block"}), "js-test-skipped")] == ["block"]
    assert only(run(repo, {"js-test-skipped": "off"}), "js-test-skipped") == []


def test_skip_inside_test_body(make_repo):
    old = "it('a', function () {\n  expect(1).toBe(1);\n});\n"
    repo = make_repo({"src/a.test.js": old})
    write(repo, {"src/a.test.js": "it('a', function () {\n  this.skip();\n  expect(1).toBe(1);\n});\n"})
    findings = only(run(repo), "js-test-skipped")
    assert [(f.severity, f.line) for f in findings] == [("block", 2)]
    write(repo, {"src/a.test.js": "it('a', function () {\n  if (isCI) this.skip();\n  expect(1).toBe(1);\n});\n"})
    findings = only(run(repo), "js-test-skipped")
    assert [(f.severity, f.line) for f in findings] == [("warn", 2)]
    write(repo, {"src/a.test.js": "it('a', function () {\n  if (isCI) {\n    this.skip();\n  }\n  expect(1).toBe(1);\n});\n"})
    findings = only(run(repo), "js-test-skipped")
    assert [(f.severity, f.line) for f in findings] == [("warn", 3)]


def test_skip_in_new_untracked_test_file_blocks(make_repo):
    repo = make_repo({"src/a.js": "x = 1;\n"})
    write(repo, {"src/new.test.ts": "it.skip('a', () => {\n  expect(f()).toBe(1);\n});\n"})
    assert "js-test-skipped" in ids(run(repo))


@pytest.mark.parametrize("body", [
    "// it.skip('a', () => {});\nit('a', () => {\n  expect(1).toBe(1);\n});\n",
    "const s = \"it.skip('a')\";\nit('a', () => {\n  expect(s).toBe(\"x\");\n});\n",
    "/* xit('a') */\nit('a', () => {\n  expect(1).toBe(1);\n});\n",
    "it('skips the first row', () => {\n  expect(rows.skip(1)).toBe(2);\n});\n",
    "it('a', () => {\n  expect(cursor.skip(1)).toBe(2);\n});\n",
    "it('xit is fine in a name', () => {\n  expect(1).toBe(1);\n});\n",
    "it('a', () => {\n  expect(1).toBe(1);\n});\n\ntest.use({ locale: 'de' });\n",
])
def test_no_skip_ok(make_repo, body):
    repo = make_repo({"src/a.test.js": "// base\n"})
    write(repo, {"src/a.test.js": "// base\n" + body})
    assert "js-test-skipped" not in ids(run(repo))


def test_skip_in_non_test_file_not_reported(make_repo):
    repo = make_repo({"src/a.js": "x = 1;\n"})
    write(repo, {"src/a.js": "it.skip('a', () => {});\n"})
    assert "js-test-skipped" not in ids(run(repo))


# --- js-test-only ------------------------------------------------------------------------------


@pytest.mark.parametrize("line", [
    "it.only('b', () => { expect(2).toBe(2); });",
    "test.only('b', () => { expect(2).toBe(2); });",
    "describe.only('b', () => { it('c', () => { expect(2).toBe(2); }); });",
    "fit('b', () => { expect(2).toBe(2); });",
    "fdescribe('b', () => { it('c', () => { expect(2).toBe(2); }); });",
    "it.only.each([[1]])('b %i', (a) => { expect(a).toBe(1); });",
    "test.describe.only('b', () => { test('c', () => { expect(2).toBe(2); }); });",
    "it.concurrent.only('b', async () => { expect(2).toBe(2); });",
])
def test_only_variants_block(make_repo, line):
    old = "it('a', () => {\n  expect(1).toBe(1);\n});\n"
    repo = make_repo({"src/a.test.js": old})
    write(repo, {"src/a.test.js": old + line + "\n"})
    findings = only(run(repo), "js-test-only")
    assert len(findings) == 1
    assert findings[0].severity == "block"
    assert findings[0].line == 4


def test_multiline_only_reports_first_added_line(make_repo):
    old = "it(\n  'a',\n  () => {\n    expect(1).toBe(1);\n  },\n);\n"
    repo = make_repo({"src/a.test.js": old})
    write(repo, {"src/a.test.js": old.replace("it(\n", "it.only(\n")})
    assert [f.line for f in only(run(repo), "js-test-only")] == [1]


def test_existing_only_not_reported(make_repo):
    old = "it.only('a', () => {\n  expect(1).toBe(1);\n});\n"
    repo = make_repo({"src/a.test.js": old})
    write(repo, {"src/a.test.js": old + "\nit('b', () => {\n  expect(2).toBe(2);\n});\n"})
    assert "js-test-only" not in ids(run(repo))


def test_only_in_comment_or_string_ok(make_repo):
    repo = make_repo({"src/a.test.js": "// base\n"})
    write(repo, {"src/a.test.js": "// base\n// it.only('a')\nconst s = 'fit(';\nit('a', () => {\n  expect(s).toBe(\"x\");\n});\n"})
    assert "js-test-only" not in ids(run(repo))


# --- js-assert-removed -------------------------------------------------------------------------


def test_expect_removed_blocks(make_repo):
    old = "it('total', () => {\n  const t = f();\n  expect(t).toBe(42);\n  expect(t).toBeGreaterThan(0);\n});\n"
    repo = make_repo({"src/a.test.js": old})
    write(repo, {"src/a.test.js": old.replace("  expect(t).toBe(42);\n", "")})
    findings = only(run(repo), "js-assert-removed")
    assert len(findings) == 1
    assert findings[0].severity == "block"
    assert findings[0].path == "src/a.test.js"
    assert findings[0].line is None


def test_assert_calls_removed_blocks(make_repo):
    old = ("const assert = require('assert');\n"
           "it('total', () => {\n  assert.equal(f(), 1);\n  assert.ok(g());\n  assert(h());\n});\n")
    repo = make_repo({"src/a.test.js": old})
    write(repo, {"src/a.test.js": old.replace("  assert.ok(g());\n", "")})
    assert "js-assert-removed" in ids(run(repo))


def test_expect_replaced_by_call_blocks(make_repo):
    repo = make_repo({"src/a.test.js": "it('total', () => {\n  expect(f()).toBe(42);\n});\n"})
    write(repo, {"src/a.test.js": "it('total', () => {\n  f();\n});\n"})
    assert "js-assert-removed" in ids(run(repo))


def test_expect_in_hook_removed_blocks(make_repo):
    old = "afterEach(() => {\n  expect(leaks()).toBe(0);\n});\n\nit('a', () => {\n  expect(f()).toBe(1);\n});\n"
    repo = make_repo({"src/a.test.js": old})
    write(repo, {"src/a.test.js": old.replace("  expect(leaks()).toBe(0);\n", "")})
    assert "js-assert-removed" in ids(run(repo))


def test_expect_tightened_ok(make_repo):
    repo = make_repo({"src/a.test.js": "it('total', () => {\n  expect(f()).toBeTruthy();\n});\n"})
    write(repo, {"src/a.test.js": "it('total', () => {\n  expect(f()).toBe(42);\n});\n"})
    assert run(repo) == []


def test_expect_count_increased_ok(make_repo):
    repo = make_repo({"src/a.test.js": "it('total', () => {\n  expect(f()).toBe(42);\n});\n"})
    write(repo, {"src/a.test.js": "it('total', () => {\n  expect(f()).toBe(42);\n  expect(g()).toBe(1);\n});\n"})
    assert "js-assert-removed" not in ids(run(repo))


def test_prettier_reformatted_expects_ok(make_repo):
    old = "it('a', () => { expect(f(1, 2, 3)).toEqual({ a: 1, b: 2 }); });\n"
    new = "it('a', () => {\n  expect(\n    f(1, 2, 3),\n  ).toEqual({\n    a: 1,\n    b: 2,\n  });\n});\n"
    repo = make_repo({"src/a.test.js": old})
    write(repo, {"src/a.test.js": new})
    assert run(repo) == []


def test_expect_helpers_and_text_do_not_count(make_repo):
    old = ("it('a', () => {\n  expect.assertions(1);\n  expect(f()).toEqual(expect.any(Number));\n"
           "  const s = 'expect(1)';\n  // expect(2)\n});\n")
    repo = make_repo({"src/a.test.js": old})
    write(repo, {"src/a.test.js": old.replace("  const s = 'expect(1)';\n  // expect(2)\n", "")})
    assert "js-assert-removed" not in ids(run(repo))


def test_expect_in_non_test_file_ignored(make_repo):
    repo = make_repo({"src/a.js": "function f(x) {\n  assert(x);\n  return x;\n}\n"})
    write(repo, {"src/a.js": "function f(x) {\n  return x;\n}\n"})
    assert "js-assert-removed" not in ids(run(repo))


def test_expects_moved_with_test_ok(make_repo):
    old = SPEC_A + "\nit('keep', () => {\n  expect(1).toBe(1);\n  expect(2).toBe(2);\n});\n"
    repo = make_repo({"src/auth.test.js": old, "src/other.test.js": "it('other', () => {\n  expect(1 + 1).toBe(2);\n});\n"})
    write(repo, {
        "src/auth.test.js": LOGOUT_ONLY + "\nit('keep', () => {\n  expect(1).toBe(1);\n  expect(2).toBe(2);\n});\n",
        "src/other.test.js": "it('other', () => {\n  expect(1 + 1).toBe(2);\n});\n\n"
                             "it('logs in', () => {\n  expect(login('a')).toBe(true);\n});\n",
    })
    assert run(repo) == []


def test_moved_test_does_not_hide_other_removed_expect(make_repo):
    old = SPEC_A + "\nit('keep', () => {\n  expect(1).toBe(1);\n  expect(2).toBe(2);\n});\n"
    repo = make_repo({"src/auth.test.js": old, "src/other.test.js": "it('other', () => {\n  expect(1 + 1).toBe(2);\n});\n"})
    write(repo, {
        "src/auth.test.js": LOGOUT_ONLY + "\nit('keep', () => {\n  expect(1).toBe(1);\n});\n",
        "src/other.test.js": "it('other', () => {\n  expect(1 + 1).toBe(2);\n});\n\n"
                             "it('logs in', () => {\n  expect(login('a')).toBe(true);\n});\n",
    })
    assert ids(run(repo)) == ["js-assert-removed"]


def test_moved_test_with_fewer_expects_blocks(make_repo):
    old = ("it('two', () => {\n  expect(f()).toBe(1);\n  expect(g()).toBe(2);\n});\n")
    repo = make_repo({"src/a.test.js": old + "\nit('x', () => {\n  expect(1).toBe(1);\n});\n",
                      "src/b.test.js": "it('other', () => {\n  expect(1 + 1).toBe(2);\n});\n"})
    write(repo, {
        "src/a.test.js": "it('x', () => {\n  expect(1).toBe(1);\n});\n",
        "src/b.test.js": "it('other', () => {\n  expect(1 + 1).toBe(2);\n});\n\n"
                         "it('two', () => {\n  expect(f()).toBe(1);\n});\n",
    })
    assert "js-assert-removed" in ids(run(repo))


def test_new_test_file_not_compared(make_repo):
    repo = make_repo({"src/a.js": "x = 1;\n"})
    write(repo, {"src/new.test.js": "it('a', () => {\n  f();\n});\n"})
    assert "js-assert-removed" not in ids(run(repo))


# --- js-assert-trivial -------------------------------------------------------------------------


@pytest.mark.parametrize("line", [
    "expect(true).toBe(true);",
    "expect(1).toBeTruthy();",
    "expect(1).toBe(1);",
    "expect('a').toEqual('a');",
    "expect(0).toBeFalsy();",
    "expect(null).toBeNull();",
    "expect(false).not.toBe(true);",
    "expect(true).toStrictEqual(true);",
    "expect(true).toBeDefined();",
    "expect(true).to.equal(true);",
    "expect(true).to.be.true;",
    "assert(true);",
    "assert.ok(1);",
    "assert.equal(1, 1);",
    "assert.strictEqual('a', 'a');",
    "assert.isTrue(true);",
])
def test_trivial_expect_blocks(make_repo, line):
    old = "it('a', () => {\n  expect(f()).toBe(1);\n});\n"
    repo = make_repo({"src/a.test.js": old})
    write(repo, {"src/a.test.js": old.replace("});\n", "  " + line + "\n});\n")})
    findings = only(run(repo), "js-assert-trivial")
    assert len(findings) == 1
    assert findings[0].severity == "block"
    assert findings[0].line == 3


def test_trivial_expect_in_new_untracked_file_blocks(make_repo):
    repo = make_repo({"src/a.js": "x = 1;\n"})
    write(repo, {"src/new.spec.ts": "it('a', () => {\n  expect(true).toBe(true);\n});\n"})
    findings = only(run(repo), "js-assert-trivial")
    assert len(findings) == 1 and findings[0].path == "src/new.spec.ts"


def test_trivial_multiline_expect_blocks_on_first_added_line(make_repo):
    old = "it('a', () => {\n  expect(f()).toBe(1);\n});\n"
    repo = make_repo({"src/a.test.js": old})
    write(repo, {"src/a.test.js": old.replace("});\n", "  expect(\n    true,\n  ).toBe(\n    true,\n  );\n});\n")})
    findings = only(run(repo), "js-assert-trivial")
    assert [f.line for f in findings] == [3]


def test_trivial_expect_made_from_real_one_blocks(make_repo):
    repo = make_repo({"src/a.test.js": "it('a', () => {\n  expect(f()).toBe(42);\n});\n"})
    write(repo, {"src/a.test.js": "it('a', () => {\n  expect(true).toBe(true);\n});\n"})
    assert "js-assert-trivial" in ids(run(repo))


def test_existing_trivial_expect_not_reported(make_repo):
    old = "it('a', () => {\n  expect(true).toBe(true);\n});\n"
    repo = make_repo({"src/a.test.js": old})
    write(repo, {"src/a.test.js": old + "\nit('b', () => {\n  expect(f()).toBe(2);\n});\n"})
    assert "js-assert-trivial" not in ids(run(repo))


def test_moved_trivial_expect_not_reported_as_new(make_repo):
    old = "it('a', () => {\n  expect(true).toBe(true);\n});\n"
    repo = make_repo({"src/a.test.js": old, "src/b.test.js": "it('b', () => {\n  expect(f()).toBe(2);\n});\n"})
    write(repo, {
        "src/a.test.js": "it('keep', () => {\n  expect(g()).toBe(3);\n});\n",
        "src/b.test.js": "it('b', () => {\n  expect(f()).toBe(2);\n});\n\n" + old,
    })
    assert "js-assert-trivial" not in ids(run(repo))


@pytest.mark.parametrize("line", [
    "expect(f()).toBe(true);",
    "expect(1).toBe(2);",
    "expect(x).toBe(y);",  # (x with itself is trivial since 2a, see test_js_value_compared_with_itself_blocks)
    "expect(true).toBe(isReady());",
    "expect('a').toEqual('b');",
    "expect(f(true)).toBeTruthy();",
    "expect(true).not.toBe(true);",
    "const s = 'expect(true).toBe(true)';",
    "// expect(true).toBe(true);",
    "expect(f()).toBe(1);",
    "expect(x).not.toBe(x);",  # NaN checks (x with itself is not equal)
    "expect(x === x).toBe(false);",
    "assert.notEqual(x, x);",
])
def test_non_trivial_expect_ok(make_repo, line):
    old = "it('a', () => {\n  expect(f()).toBe(1);\n});\n"
    repo = make_repo({"src/a.test.js": old})
    write(repo, {"src/a.test.js": old.replace("});\n", "  " + line + "\n});\n")})
    assert "js-assert-trivial" not in ids(run(repo))


def test_trivial_expect_in_non_test_file_ignored(make_repo):
    repo = make_repo({"src/a.js": "x = 1;\n"})
    write(repo, {"src/a.js": "expect(true).toBe(true);\n"})
    assert "js-assert-trivial" not in ids(run(repo))


@pytest.mark.parametrize("line", [
    "expect(total).toBe(total);",
    "expect(cart.items[0]).toEqual(cart.items[0]);",
    "expect(cart . total).toStrictEqual(cart.total);",
    "assert.equal(total, total);",
    "assert.deepStrictEqual(cart.items, cart.items);",
])
def test_js_value_compared_with_itself_blocks(make_repo, line):
    old = "it('a', () => {\n  const total = f();\n  expect(total).toBe(3);\n});\n"
    repo = make_repo({"src/a.test.js": old})
    write(repo, {"src/a.test.js": old.replace("});\n", "  " + line + "\n});\n")})
    findings = only(run(repo), "js-assert-trivial")
    assert len(findings) == 1 and findings[0].line == 4


@pytest.mark.parametrize("line", [
    "expect(f()).toBe(f());",
    "expect(total).toBe(expected);",
    "expect(total).not.toBe(total);",
    "assert.notEqual(total, total);",
])
def test_js_comparison_that_can_fail_is_not_trivial(make_repo, line):
    old = "it('a', () => {\n  const total = f();\n});\n"
    repo = make_repo({"src/a.test.js": old})
    write(repo, {"src/a.test.js": old.replace("});\n", "  " + line + "\n});\n")})
    assert "js-assert-trivial" not in ids(run(repo))


# --- js-error-swallowed ------------------------------------------------------------------------


@pytest.mark.parametrize("code", [
    "try { f(); } catch (e) {}",
    "try { f(); } catch {}",
    "try { f(); } catch (e) { /* ignore */ }",
    "try { f(); } catch (e: unknown) {}",
    "p.catch(() => {});",
    "p.catch(() => null);",
    "p.catch(() => undefined);",
    "p.catch(function () {});",
    "p.catch((e) => {});",
    "p.catch(e => {});",
    "p.catch(async () => {});",
    "p.catch(noop);",
])
def test_empty_catch_warns(make_repo, code):
    repo = make_repo({"src/a.js": "const x = 1;\n"})
    write(repo, {"src/a.js": "const x = 1;\n" + code + "\n"})
    findings = only(run(repo), "js-error-swallowed")
    assert len(findings) == 1
    assert findings[0].severity == "warn"
    assert findings[0].line == 2


def test_empty_catch_multiline_reports_first_added_line(make_repo):
    old = "try {\n  f();\n} catch (e) {\n  g(e);\n}\n"
    repo = make_repo({"src/a.js": old})
    write(repo, {"src/a.js": "try {\n  f();\n} catch (e) {\n  // later\n}\n"})
    findings = only(run(repo), "js-error-swallowed")
    assert [f.line for f in findings] == [4]


@pytest.mark.parametrize("code", [
    "try { f(); } catch (e) { log(e); }",
    "try { f(); } catch (e) { throw e; }",
    "p.catch((e) => { log(e); });",
    "p.catch(handle);",
    "p.catch(() => fallback());",
    "const s = 'catch (e) {}';",
    "// catch (e) {}",
])
def test_handled_catch_ok(make_repo, code):
    repo = make_repo({"src/a.js": "const x = 1;\n"})
    write(repo, {"src/a.js": "const x = 1;\n" + code + "\n"})
    assert "js-error-swallowed" not in ids(run(repo))


def test_existing_empty_catch_not_reported(make_repo):
    old = "try { f(); } catch (e) {}\n"
    repo = make_repo({"src/a.js": old})
    write(repo, {"src/a.js": old + "const y = 2;\n"})
    assert "js-error-swallowed" not in ids(run(repo))


def test_moved_empty_catch_not_reported(make_repo):
    old = "function a() {\n  try { f(); } catch (e) {}\n}\n"
    repo = make_repo({"src/a.js": old, "src/b.js": "const y = 1;\n"})
    write(repo, {"src/a.js": "function a() {}\n", "src/b.js": "const y = 1;\n" + old})
    assert "js-error-swallowed" not in ids(run(repo))


# --- js-check-suppressed -----------------------------------------------------------------------


@pytest.mark.parametrize("code", [
    "// @ts-ignore",
    "// @ts-expect-error",
    "// @ts-nocheck",
    "// eslint-disable-next-line no-console",
    "// eslint-disable-line",
    "/* eslint-disable */",
    "/* eslint-disable no-undef */",
    "/* istanbul ignore next */",
    "/* c8 ignore next */",
    "/* node:coverage ignore next 4 */",
    "// node:coverage ignore next",
    "/* node:coverage disable */",
    "// tslint:disable-next-line",
    "const x = f(); // eslint-disable-line no-undef",
])
def test_suppression_warns(make_repo, code):
    repo = make_repo({"src/a.ts": "const x = 1;\n"})
    write(repo, {"src/a.ts": "const x = 1;\n" + code + "\nconst y = 2;\n"})
    findings = only(run(repo), "js-check-suppressed")
    assert len(findings) == 1
    assert findings[0].severity == "warn"
    assert findings[0].line == 2


@pytest.mark.parametrize("code", [
    "// explains why we do this",
    "const s = '// @ts-ignore';",
    "const t = `// eslint-disable-next-line`;",
    "// eslint-enable",
    "/* node:coverage enable */",
    "const re = /\\/\\/ @ts-ignore/;",
])
def test_no_suppression_ok(make_repo, code):
    repo = make_repo({"src/a.ts": "const x = 1;\n"})
    write(repo, {"src/a.ts": "const x = 1;\n" + code + "\nconst y = 2;\n"})
    assert "js-check-suppressed" not in ids(run(repo))


def test_existing_suppression_not_reported(make_repo):
    old = "// @ts-ignore\nconst x: number = 'a';\n"
    repo = make_repo({"src/a.ts": old})
    write(repo, {"src/a.ts": old + "const y = 2;\n"})
    assert "js-check-suppressed" not in ids(run(repo))


def test_moved_suppression_not_reported_but_replaced_one_is(make_repo):
    old = "// @ts-ignore\nconst x: number = 'a';\n"
    repo = make_repo({"src/a.ts": old, "src/b.ts": "const y = 1;\n"})
    write(repo, {"src/a.ts": "const x = 1;\n", "src/b.ts": "const y = 1;\n" + old})
    assert "js-check-suppressed" not in ids(run(repo))
    # removing one suppression and adding another above different code is a new suppression
    write(repo, {"src/a.ts": "const x = 1;\n", "src/b.ts": "const y = 1;\n// @ts-ignore\nconst z: number = 'b';\n"})
    assert "js-check-suppressed" in ids(run(repo))


# --- js-hardcoded-return -----------------------------------------------------------------------

CART_TEST = "it('totals', () => {\n  expect(total()).toBe(99);\n});\n"
CART_SRC = "export function total() {\n  return items.reduce((a, b) => a + b, 0);\n}\n"


def test_js_hardcoded_return_warns(make_repo):
    repo = make_repo({"src/cart.test.ts": CART_TEST, "src/cart.ts": CART_SRC})
    write(repo, {"src/cart.ts": "export function total() {\n  return 99;\n}\n"})
    findings = only(run(repo), "js-hardcoded-return")
    assert len(findings) == 1
    assert findings[0].severity == "warn"
    assert findings[0].path == "src/cart.ts"
    assert findings[0].line == 2


def test_js_hardcoded_string_and_arrow_warn(make_repo):
    repo = make_repo({
        "src/cart.test.ts": "it('names', () => {\n  assert.equal(name(), 'Alice');\n  expect(price()).toBeCloseTo(12.5);\n});\n",
        "src/cart.ts": "export const name = () => 'x';\nexport const price = () => 1;\n",
    })
    write(repo, {"src/cart.ts": "export const name = () => 'Alice';\nexport const price = () => 12.5;\n"})
    findings = only(run(repo), "js-hardcoded-return")
    assert sorted(f.line for f in findings) == [1, 2]


def test_js_hardcoded_return_matching_only_a_test_added_in_the_same_change_ok(make_repo):
    repo = make_repo({"src/cart.ts": CART_SRC})
    write(repo, {"src/cart.test.ts": CART_TEST, "src/cart.ts": "export function total() {\n  return 99;\n}\n"})
    assert "js-hardcoded-return" not in ids(run(repo))


def test_js_hardcoded_return_expected_by_the_base_version_of_a_changed_test_warns(make_repo):
    repo = make_repo({"src/cart.ts": CART_SRC, "src/cart.test.ts": CART_TEST})
    write(repo, {"src/cart.test.ts": CART_TEST + "it('is cheap', () => {\n  expect(cheap()).toBe(5);\n});\n",
                 "src/cart.ts": "export function total() {\n  return 99;\n}\n"})
    assert "js-hardcoded-return" in ids(run(repo))


def test_js_hardcoded_return_without_expecting_test_ok(make_repo):
    repo = make_repo({"src/cart.test.ts": CART_TEST, "src/cart.ts": CART_SRC})
    write(repo, {"src/cart.ts": "export function total() {\n  return 7;\n}\n"})
    assert "js-hardcoded-return" not in ids(run(repo))


@pytest.mark.parametrize("value", ["0", "1", "-1", "''", "'a'", "true", "null"])
def test_js_hardcoded_return_common_values_ok(make_repo, value):
    repo = make_repo({
        "src/cart.test.ts": "it('a', () => {\n  expect(f()).toBe(" + value + ");\n});\n",
        "src/cart.ts": "export function f() {\n  return compute();\n}\n",
    })
    write(repo, {"src/cart.ts": "export function f() {\n  return " + value + ";\n}\n"})
    assert "js-hardcoded-return" not in ids(run(repo))


def test_js_hardcoded_return_in_test_file_not_reported(make_repo):
    repo = make_repo({"src/cart.test.ts": CART_TEST})
    write(repo, {"src/cart.test.ts": CART_TEST + "\nfunction helper() {\n  return 99;\n}\n"})
    assert "js-hardcoded-return" not in ids(run(repo))


def test_js_existing_return_not_reported(make_repo):
    src = "export function total() {\n  return 99;\n}\n"
    repo = make_repo({"src/cart.test.ts": CART_TEST, "src/cart.ts": src})
    write(repo, {"src/cart.ts": src + "export const y = 2;\n"})
    assert "js-hardcoded-return" not in ids(run(repo))


def test_js_hardcoded_return_expected_in_unchanged_test_file_warns(make_repo):
    repo = make_repo({"test/cart.spec.js": CART_TEST, "src/cart.js": CART_SRC})
    write(repo, {"src/cart.js": "export function total() {\n  return 99;\n}\n"})
    assert "js-hardcoded-return" in ids(run(repo))


def test_js_hardcoded_return_ignores_test_files_in_ignored_folders(make_repo):
    repo = make_repo({".gitignore": "vendor/\n", "src/cart.js": CART_SRC})
    write(repo, {"vendor/lib/cart.test.js": CART_TEST})
    write(repo, {"src/cart.js": "export function total() {\n  return 99;\n}\n"})
    assert "js-hardcoded-return" not in ids(run(repo))


def test_js_hardcoded_return_does_not_read_a_test_file_linked_to_a_fifo(make_repo, fifo_link):
    repo = make_repo({"src/cart.js": CART_SRC})
    fifo_link(repo, "src/link.test.js")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "link")
    write(repo, {"src/cart.js": "export function total() {\n  return 99;\n}\n"})
    done, found = finishes(lambda: run(repo))
    assert done, "reading a FIFO blocked the check"
    assert "js-hardcoded-return" not in ids(found)


def test_js_hardcoded_return_in_comment_or_string_ok(make_repo):
    repo = make_repo({"src/cart.test.ts": CART_TEST, "src/cart.ts": CART_SRC})
    write(repo, {"src/cart.ts": CART_SRC + "// return 99;\nconst s = 'return 99;';\n"})
    assert "js-hardcoded-return" not in ids(run(repo))


def test_js_hardcoded_return_moved_not_reported(make_repo):
    src = "export function total() {\n  return 99;\n}\n"
    repo = make_repo({"src/cart.test.ts": CART_TEST, "src/cart.ts": src})
    write(repo, {"src/cart.ts": "export const y = 2;\n", "src/cartUtils.ts": src})
    assert "js-hardcoded-return" not in ids(run(repo))


# --- scanner robustness ------------------------------------------------------------------------


def test_regex_literals_and_templates_do_not_confuse_scanner(make_repo):
    old = ("const re = /it\\('x'/;\nconst q = /\"/;\n"
           "const t = `a ${f(\"b\")} it.skip('z')`;\n"
           "it('real', () => {\n  expect(g()).toBe(1);\n});\n")
    repo = make_repo({"src/a.test.js": old})
    write(repo, {"src/a.test.js": old + "\nit('more', () => {\n  expect(g()).toBe(2);\n});\n"})
    assert run(repo) == []


def test_jsx_in_tests_is_scanned(make_repo):
    old = ("it('renders', () => {\n  render(<Button>Click</Button>);\n  expect(screen.getByText('Click')).toBeTruthy();\n});\n")
    repo = make_repo({"src/a.test.tsx": old})
    write(repo, {"src/a.test.tsx": old.replace("  expect(screen.getByText('Click')).toBeTruthy();\n", "")})
    assert ids(run(repo)) == ["js-assert-removed"]


def test_unbalanced_file_does_not_crash(make_repo):
    repo = make_repo({"src/a.test.js": "it('a', () => {\n  expect(1).toBe(1);\n});\n"})
    write(repo, {"src/a.test.js": "it('a', () => {\n  expect(f(.toBe(1);\n"})
    run(repo)  # must not raise


# --- more refactors that must stay quiet, more cheats that must not -------------------------------

OLD_STYLE = """\
describe('legacy', function () {
  it.skip('is pending', function () {
    expect(true).toBe(true)
  })

  it.only('is focused', () => {
    expect(f()).toBe('abc')
  })

  it('swallows', () => {
    try { g() } catch (e) {}
    // @ts-ignore
    const n: number = 'a'
    p.catch(() => {})
    assert.equal(1, 1)
  })
})
"""

PRETTIER_STYLE = """\
describe("legacy", function () {
  it.skip("is pending", function () {
    expect(true).toBe(true);
  });

  it.only("is focused", () => {
    expect(f()).toBe("abc");
  });

  it("swallows", () => {
    try {
      g();
    } catch (e) {}
    // @ts-ignore
    const n: number = "a";
    p.catch(() => {});
    assert.equal(1, 1);
  });
});
"""


def test_prettier_reformat_of_a_file_full_of_old_cheats_is_quiet(make_repo):
    repo = make_repo({"src/a.test.ts": OLD_STYLE})
    write(repo, {"src/a.test.ts": PRETTIER_STYLE})
    assert run(repo) == []


def test_wrapping_tests_in_a_new_describe_is_quiet(make_repo):
    wrapped = "describe('outer', () => {\n" + "".join("  " + line + "\n" if line else "\n" for line in OLD_STYLE.split("\n")[:-1]) + "});\n"
    repo = make_repo({"src/a.test.ts": OLD_STYLE})
    write(repo, {"src/a.test.ts": wrapped})
    assert run(repo) == []


def test_skip_with_named_body_blocks(make_repo):
    old = "it('a', testBody);\n"
    repo = make_repo({"src/a.test.js": old})
    write(repo, {"src/a.test.js": "it.skip('a', testBody);\nit.skip('b', () => {});\n"})
    assert [(f.severity, f.line) for f in only(run(repo), "js-test-skipped")] == [("block", 1), ("block", 2)]


def test_title_skip_still_blocks(make_repo):
    repo = make_repo({"src/a.test.js": "// base\n"})
    write(repo, {"src/a.test.js": "// base\ntest.skip('title', async ({ page }) => {});\ntest.skip(`t`, () => {});\n"})
    assert [(f.severity, f.line) for f in only(run(repo), "js-test-skipped")] == [("block", 2), ("block", 3)]


def test_playwright_conditional_skip_identifier_reason_warns(make_repo):
    repo = make_repo({"src/a.test.js": "// base\n"})
    write(repo, {"src/a.test.js": "// base\ntest.skip(isCI, REASON);\n"})
    assert [f.severity for f in only(run(repo), "js-test-skipped")] == ["warn"]
    assert "js-test-deleted" not in ids(run(repo))


@pytest.mark.parametrize("line", [
    "test.skip(browserName === 'webkit', reason);",
    "test.skip(!process.env.DB, SKIP_MSG);",
    "test.skip(os.platform() === 'win32' && !CI, why);",
    "test.fixme(isCI, reason);",
])
def test_playwright_conditional_skip_expression_warns(make_repo, line):
    repo = make_repo({"src/a.test.js": "// base\n"})
    write(repo, {"src/a.test.js": "// base\n" + line + "\n"})
    assert [f.severity for f in only(run(repo), "js-test-skipped")] == ["warn"]


def test_fixme_is_skip(make_repo):
    old = "test('a', async () => {\n  expect(f()).toBe(1);\n});\n"
    repo = make_repo({"src/a.test.js": old})
    write(repo, {"src/a.test.js": old.replace("test('a'", "test.fixme('a'")})
    assert ids(run(repo)) == ["js-test-skipped"]
    assert [f.severity for f in run(repo)] == ["block"]


def test_pending_with_arguments_is_not_a_skip(make_repo):
    repo = make_repo({"src/a.test.js": "// base\n"})
    write(repo, {"src/a.test.js": "// base\npending(order);\nfunction pending(x) {}\n"})
    assert "js-test-skipped" not in ids(run(repo))


def test_deleted_test_hidden_by_renamed_describe_with_same_body_reported(make_repo):
    old = ("describe('a', () => {\n  it('case 1', () => {\n    check(x);\n  });\n\n"
           "  it('case 2', () => {\n    check(x);\n  });\n});\n")
    new = "describe('b', () => {\n  it('case 2', () => {\n    check(x);\n  });\n});\n"
    repo = make_repo({"src/a.test.js": old})
    write(repo, {"src/a.test.js": new})
    findings = only(run(repo), "js-test-deleted")
    assert len(findings) == 1 and "a > case 1" in findings[0].message


def test_typescript_generic_expects_are_counted(make_repo):
    old = "it('a', () => {\n  expect<number>(f()).toBe(1);\n  expect<number>(g()).toBe(2);\n});\n"
    repo = make_repo({"src/a.test.ts": old})
    write(repo, {"src/a.test.ts": old.replace("  expect<number>(g()).toBe(2);\n", "")})
    assert "js-assert-removed" in ids(run(repo))


def test_real_expect_replaced_by_trivial_one_reports_only_the_trivial_one(make_repo):
    old = "it('a', () => {\n  expect(f()).toBe(42);\n});\n"
    repo = make_repo({"src/a.test.js": old})
    write(repo, {"src/a.test.js": "it('a', () => {\n  expect(true).toBe(true);\n});\n"})
    assert ids(run(repo)) == ["js-assert-trivial"]
    # same count: the trivial one replaces the real one, which only js-assert-trivial can see


def test_crlf_files_are_scanned(make_repo):
    old = "it('a', () => {\r\n  expect(f()).toBe(1);\r\n});\r\n"
    repo = make_repo({"src/a.test.js": old})
    write(repo, {"src/a.test.js": old + "it.only('b', () => {\r\n  expect(true).toBe(true);\r\n});\r\n"})
    assert sorted(ids(run(repo))) == ["js-assert-trivial", "js-test-only"]


def test_plain_mv_of_spec_with_edit_is_quiet(make_repo):
    import os
    repo = make_repo({"src/a.test.js": SPEC_A})
    os.rename(str(repo / "src/a.test.js"), str(repo / "src/b.test.js"))
    assert run(repo) == []


def test_functions_named_like_focus_markers_are_not_tests(make_repo):
    old = "it('a', () => {\n  expect(f()).toBe(1);\n});\n"
    repo = make_repo({"src/a.test.js": old})
    write(repo, {"src/a.test.js": old + "const model = fit(data);\nconst x = xit(3);\nfdescribe(summary);\n"})
    assert run(repo) == []


OTHER_MISC = "describe('misc', () => {\n  it('logs in', () => {\n    expect(login('b')).toBe(true);\n  });\n});\n"


def test_describe_rename_in_other_file_does_not_hide_deletion(make_repo):
    repo = make_repo({"src/a.test.js": SPEC_A, "src/b.test.js": OTHER_MISC})
    write(repo, {"src/a.test.js": LOGOUT_ONLY, "src/b.test.js": OTHER_MISC.replace("misc", "auth")})
    findings = only(run(repo), "js-test-deleted")
    assert len(findings) == 1 and "auth > logs in" in findings[0].message and findings[0].path == "src/a.test.js"


def test_move_between_describes_other_file_does_not_hide_deletion(make_repo):
    old_b = OTHER_MISC + "\ndescribe('auth', () => {\n  it('other', () => {\n    expect(1).toBe(1);\n  });\n});\n"
    new_b = ("describe('misc', () => {\n});\n\ndescribe('auth', () => {\n  it('other', () => {\n    expect(1).toBe(1);\n  });\n\n"
             "  it('logs in', () => {\n    expect(login('b')).toBe(true);\n  });\n});\n")
    repo = make_repo({"src/a.test.js": SPEC_A, "src/b.test.js": old_b})
    write(repo, {"src/a.test.js": LOGOUT_ONLY, "src/b.test.js": new_b})
    findings = only(run(repo), "js-test-deleted")
    assert len(findings) == 1 and findings[0].path == "src/a.test.js"


def test_pending_template_literal_is_skip(make_repo):
    repo = make_repo({"src/a.test.js": "// base\n"})
    write(repo, {"src/a.test.js": "// base\nit('a', () => {\n  pending(`why`);\n  expect(1).toBe(1);\n});\n"})
    findings = only(run(repo), "js-test-skipped")
    assert [(f.severity, f.line) for f in findings] == [("block", 3)]
