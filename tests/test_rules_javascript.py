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
    "describe.todo('b', () => { it('c', () => { expect(2).toBe(2); }); });",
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


# --- red-team round 2: crash, expected-failure and options skips, t.skip(), dead assertions ------

BASE_TEST = "it('a', () => {\n  expect(1).toBe(1);\n});\n"


def _added(make_repo, body, path="src/a.test.js", base=BASE_TEST):
    """Repo whose only change is `body` appended to `base` in a test file."""
    repo = make_repo({path: base})
    write(repo, {path: base + body})
    return repo


@pytest.mark.parametrize("tail", [
    "// eslint-disable-next-line\n",
    "// eslint-disable-next-line\n\n\n\n\n\n\n",
    "/* eslint-disable */\n\n",
    "// @ts-ignore",
])
def test_suppression_comment_at_end_of_file_does_not_crash(make_repo, tail):
    repo = make_repo({"src/a.js": "export const a = 1;\n"})
    write(repo, {"src/a.js": "export const a = 1;\n" + tail})
    findings = only(run(repo), "js-check-suppressed")
    assert [(f.severity, f.line) for f in findings] == [("warn", 2)]


def test_edit_of_file_that_already_ends_in_suppression_comment_does_not_crash(make_repo):
    old = "export const a = 1;\n// eslint-disable-next-line\n"
    repo = make_repo({"src/a.js": old})
    write(repo, {"src/a.js": "export const a = 2;\n// eslint-disable-next-line\n"})
    assert "js-check-suppressed" not in ids(run(repo))


def test_line_text_past_end_of_file_is_empty():
    from redhanded.rules.javascript import Scan
    s = Scan("a\nb\n")
    assert [s.line_text(n) for n in (0, -3, 1, 2, 3, 4, 99)] == ["", "", "a", "b", "", "", ""]
    assert Scan("").line_text(1) == "" and Scan("").line_text(5) == ""


@pytest.mark.parametrize("line", [
    "it.failing('b', () => { expect(2).toBe(3); });",
    "test.failing('b', () => { expect(2).toBe(3); });",
    "it.fails('b', () => { expect(2).toBe(3); });",
    "test.fails('b', async () => { expect(2).toBe(3); });",
    "describe('x', () => { it.fails('b', () => { expect(2).toBe(3); }); });",
])
def test_expected_failure_variants_block(make_repo, line):
    findings = only(run(_added(make_repo, line + "\n")), "js-test-skipped")
    assert [(f.severity, f.line) for f in findings] == [("block", 4)]


def test_marking_existing_test_as_expected_failure_blocks(make_repo):
    repo = make_repo({"src/a.test.js": BASE_TEST})
    write(repo, {"src/a.test.js": BASE_TEST.replace("it(", "it.failing(")})
    assert [(f.severity, f.line) for f in only(run(repo), "js-test-skipped")] == [("block", 1)]


@pytest.mark.parametrize("body", [
    "it('failing login is rejected', () => {\n  expect(login('x')).toBe(false);\n});\n",
    "const failing = items.filter(Boolean);\nit('b', () => {\n  expect(failing.length).toBe(0);\n});\n",
    "it('b', () => {\n  expect(stats.fails).toBe(0);\n});\n",
])
def test_failing_in_names_and_values_is_quiet(make_repo, body):
    assert "js-test-skipped" not in ids(run(_added(make_repo, body)))


def test_existing_expected_failure_not_reported(make_repo):
    old = "it.fails('a', () => {\n  expect(1).toBe(2);\n});\n"
    repo = make_repo({"src/a.test.js": old})
    write(repo, {"src/a.test.js": old + BASE_TEST.replace("'a'", "'b'")})
    assert "js-test-skipped" not in ids(run(repo))


@pytest.mark.parametrize("line", [
    "it('b', { skip: true }, () => { expect(2).toBe(2); });",
    "it('b', { todo: true }, () => { expect(2).toBe(2); });",
    "it('b', { skip: 'flaky on CI' }, () => { expect(2).toBe(2); });",
    "it('b', { todo: 'later' }, () => {});",
    "it('b', { timeout: 10, skip: true }, () => { expect(2).toBe(2); });",
    "it('b', { \"skip\": true }, () => { expect(2).toBe(2); });",
    "test('b', { skip: 1 }, async () => { expect(2).toBe(2); });",
    "describe('b', { skip: true }, () => { it('c', () => { expect(2).toBe(2); }); });",
    "describe('b', { skip: 'wip' }, () => {});",
    "it('b', () => { expect(2).toBe(2); }, { skip: true });",
])
def test_node_test_options_literal_skip_blocks(make_repo, line):
    findings = only(run(_added(make_repo, line + "\n")), "js-test-skipped")
    assert [(f.severity, f.line) for f in findings] == [("block", 4)]


@pytest.mark.parametrize("line", [
    "it('b', { skip: isCI }, () => { expect(2).toBe(2); });",
    "it('b', { skip: process.platform === 'win32' }, () => { expect(2).toBe(2); });",
    "it('b', { todo: !hasDb }, () => {});",
    "it('b', { skip }, () => { expect(2).toBe(2); });",
    "describe('b', { skip: shouldSkip() }, () => {});",
])
def test_node_test_options_non_literal_skip_warns(make_repo, line):
    findings = only(run(_added(make_repo, line + "\n")), "js-test-skipped")
    assert [(f.severity, f.line) for f in findings] == [("warn", 4)]


def test_node_test_options_skip_on_later_line_is_reported(make_repo):
    old = "it('a', {\n  timeout: 10,\n  skip: false,\n}, () => {\n  expect(1).toBe(1);\n});\n"
    repo = make_repo({"src/a.test.js": old})
    write(repo, {"src/a.test.js": old.replace("skip: false", "skip: true")})
    assert [(f.severity, f.line) for f in only(run(repo), "js-test-skipped")] == [("block", 3)]


@pytest.mark.parametrize("line", [
    "it('b', { skip: false }, () => { expect(2).toBe(2); });",
    "it('b', { skip: 0 }, () => { expect(2).toBe(2); });",
    "it('b', { skip: null }, () => { expect(2).toBe(2); });",
    "it('b', { skip: undefined }, () => { expect(2).toBe(2); });",
    "it('b', { timeout: 500 }, () => { expect(2).toBe(2); });",
    "it('b', { concurrency: true }, () => { expect(2).toBe(2); });",
    "test('b', { tag: '@skip' }, async ({ page }) => { expect(2).toBe(2); });",
    "it('b', { retry: 2 }, () => { expect(2).toBe(2); });",
    "it('b', opts, () => { expect(2).toBe(2); });",
    "it('b', () => { const o = { skip: true }; expect(run(o)).toBe(2); });",
])
def test_options_object_without_skip_is_quiet(make_repo, line):
    assert "js-test-skipped" not in ids(run(_added(make_repo, line + "\n")))


def test_existing_options_skip_not_reported(make_repo):
    old = "it('a', { skip: true }, () => {\n  expect(1).toBe(1);\n});\n"
    repo = make_repo({"src/a.test.js": old})
    write(repo, {"src/a.test.js": old.replace("toBe(1)", "toBe(2)") + BASE_TEST.replace("'a'", "'b'")})
    assert "js-test-skipped" not in ids(run(repo))


def test_moved_options_skip_not_reported(make_repo):
    skipped = "it('a', { skip: true }, () => {\n  expect(1).toBe(1);\n});\n"
    repo = make_repo({"src/a.test.js": skipped, "src/b.test.js": BASE_TEST.replace("'a'", "'b'")})
    write(repo, {"src/a.test.js": BASE_TEST.replace("'a'", "'keep'"),
                 "src/b.test.js": BASE_TEST.replace("'a'", "'b'") + "\n" + skipped})
    assert "js-test-skipped" not in ids(run(repo))


@pytest.mark.parametrize("name,call", [
    ("t", "t.skip()"),
    ("t", "t.skip('later')"),
    ("t", "t.todo()"),
    ("t", "t.todo('later')"),
    ("ctx", "ctx.skip()"),
    ("context", "context.skip('flaky')"),
])
def test_context_skip_in_test_body_blocks(make_repo, name, call):
    body = "it('b', ({}) => {{\n  {};\n  expect(2).toBe(2);\n}});\n".format(name, call)
    findings = only(run(_added(make_repo, body)), "js-test-skipped")
    assert [(f.severity, f.line) for f in findings] == [("block", 5)]


@pytest.mark.parametrize("header", [
    "it('b', async (t) => {",
    "it('b', async function (t) {",
    "it('b', function (t, done) {",
    "it('b', t => {",
    "it('b', async t => {",
    "it('b', (t: TestContext) => {",
    "it('b', { timeout: 5 }, (t) => {",
    "test('b', (t) => {",
])
def test_context_skip_callback_shapes(make_repo, header):
    body = header + "\n  t.skip();\n  expect(2).toBe(2);\n});\n"
    findings = only(run(_added(make_repo, body)), "js-test-skipped")
    assert [(f.severity, f.line) for f in findings] == [("block", 5)]


def test_context_skip_inside_if_warns(make_repo):
    body = "it('b', (t) => {\n  if (isCI) {\n    t.skip();\n  }\n  expect(2).toBe(2);\n});\n"
    assert [(f.severity, f.line) for f in only(run(_added(make_repo, body)), "js-test-skipped")] == [("warn", 6)]
    body = "it('b', (t) => {\n  if (isCI) t.skip('ci');\n  expect(2).toBe(2);\n});\n"
    assert [(f.severity, f.line) for f in only(run(_added(make_repo, body)), "js-test-skipped")] == [("warn", 5)]
    body = "it('b', (ctx) => {\n  cond && ctx.skip();\n  expect(2).toBe(2);\n});\n"
    assert [(f.severity, f.line) for f in only(run(_added(make_repo, body)), "js-test-skipped")] == [("warn", 5)]


def test_context_skip_with_condition_argument_warns(make_repo):
    body = "it('b', (ctx) => {\n  ctx.skip(isCI, 'no db');\n  expect(2).toBe(2);\n});\n"
    assert [(f.severity, f.line) for f in only(run(_added(make_repo, body)), "js-test-skipped")] == [("warn", 5)]


def test_context_skip_inside_nested_callback_warns(make_repo):
    body = "it('b', (t) => {\n  items.forEach((i) => {\n    t.skip();\n  });\n  expect(2).toBe(2);\n});\n"
    assert [f.severity for f in only(run(_added(make_repo, body)), "js-test-skipped")] == ["warn"]


def test_context_skip_added_to_existing_test_blocks(make_repo):
    old = "it('a', (t) => {\n  expect(1).toBe(1);\n});\n"
    repo = make_repo({"src/a.test.js": old})
    write(repo, {"src/a.test.js": old.replace("{\n", "{\n  t.skip();\n", 1)})
    assert [(f.severity, f.line) for f in only(run(repo), "js-test-skipped")] == [("block", 2)]


@pytest.mark.parametrize("body", [
    "it('b', () => {\n  stream.skip();\n  expect(2).toBe(2);\n});\n",
    "it('b', (t) => {\n  stream.skip();\n  expect(2).toBe(2);\n});\n",
    "it('b', (t) => {\n  expect(rows.skip(1)).toBe(2);\n});\n",
    "it('b', (t) => {\n  t.diagnostic('x');\n  expect(t.name).toBe('b');\n});\n",
    "it('b', (t) => {\n  const r = parser.t.skip();\n  expect(r).toBe(2);\n});\n",
    "it('b', () => {\n  t.skip();\n  expect(2).toBe(2);\n});\n",
    "it('b', ({ page }) => {\n  page.skip();\n  expect(2).toBe(2);\n});\n",
    "// t.skip()\nit('b', (t) => {\n  const s = 't.skip()';\n  expect(s).toBe(2);\n});\n",
    "it('b', (t) => {\n  expect(cursor.skip(1)).toBe(2);\n});\n",
    "function helper(t) {\n  t.skip();\n}\n",
    "it('b', (t) => {\n  expect(t.skipped).toBe(false);\n});\n",
])
def test_skip_on_other_objects_is_quiet(make_repo, body):
    assert "js-test-skipped" not in ids(run(_added(make_repo, body)))


def test_existing_context_skip_not_reported(make_repo):
    old = "it('a', (t) => {\n  t.skip();\n  expect(1).toBe(1);\n});\n"
    repo = make_repo({"src/a.test.js": old})
    write(repo, {"src/a.test.js": old + BASE_TEST.replace("'a'", "'b'")})
    assert "js-test-skipped" not in ids(run(repo))


@pytest.mark.parametrize("first", [
    "return;",
    "return 1;",
    "return null;",
    "return\n",
])
def test_return_before_assertions_blocks(make_repo, first):
    body = "it('b', () => {\n  " + first + "\n  expect(2).toBe(3);\n});\n"
    findings = only(run(_added(make_repo, body)), "js-assert-removed")
    assert len(findings) == 1
    assert findings[0].severity == "block" and findings[0].line == 5
    assert findings[0].path == "src/a.test.js"


def test_return_in_the_middle_of_a_test_blocks(make_repo):
    body = ("it('b', async () => {\n  const r = await run();\n  expect(r.a).toBe(1);\n  return;\n"
            "  expect(r.b).toBe(2);\n});\n")
    findings = only(run(_added(make_repo, body)), "js-assert-removed")
    assert [(f.severity, f.line) for f in findings] == [("block", 7)]


def test_return_without_semicolons_blocks(make_repo):
    body = "it('b', async () => {\n  const r = await run()\n  return\n  expect(r).toBe(2)\n})\n"
    assert [(f.severity, f.line) for f in only(run(_added(make_repo, body)), "js-assert-removed")] == [("block", 6)]
    body = "it('b', async () => {\n  await run()\n  return\n  expect(r).toBe(2)\n})\n"
    assert [f.severity for f in only(run(_added(make_repo, body)), "js-assert-removed")] == ["block"]


def test_return_added_to_existing_test_blocks(make_repo):
    repo = make_repo({"src/a.test.js": BASE_TEST})
    write(repo, {"src/a.test.js": BASE_TEST.replace("{\n", "{\n  return;\n", 1)})
    assert [(f.severity, f.line) for f in only(run(repo), "js-assert-removed")] == [("block", 2)]


@pytest.mark.parametrize("body", [
    # after the last expect
    "it('b', () => {\n  expect(2).toBe(2);\n  return;\n});\n",
    "it('b', () => {\n  expect(2).toBe(2);\n  return 1;\n});\n",
    # the returned promise is the assertion
    "it('b', () => {\n  return expect(run()).resolves.toBe(2);\n});\n",
    "it('b', () => {\n  return expect(run())\n    .resolves\n    .toBe(2);\n});\n",
    "it('b', () => {\n  return request(app).get('/').expect(200);\n});\n",
    "it('b', () => {\n  return run().then((r) => {\n    expect(r).toBe(2);\n  });\n});\n",
    # not a statement of the test body itself
    "it('b', () => {\n  if (skipThis) return;\n  expect(2).toBe(2);\n});\n",
    "it('b', () => {\n  if (skipThis) {\n    return;\n  }\n  expect(2).toBe(2);\n});\n",
    "it('b', () => {\n  items.forEach((i) => {\n    if (!i) return;\n    expect(i).toBe(2);\n  });\n});\n",
    "it('b', () => {\n  const pick = (x) => {\n    return x.a;\n  };\n  expect(pick({ a: 2 })).toBe(2);\n});\n",
    "it('b', () => {\n  function pick(x) {\n    return x.a;\n  }\n  expect(pick({ a: 2 })).toBe(2);\n});\n",
    "it('b', () => {\n  const f = () => { return 1; };\n  expect(f()).toBe(1);\n});\n",
    "it('b', () => {\n  try {\n    return;\n  } finally {\n    expect(2).toBe(2);\n  }\n});\n",
    "it('b', () => {\n  const r = items.map((i) => {\n    return i * 2;\n  });\n  expect(r).toEqual([2]);\n});\n",
    "it('b', () => {\n  else_branch();\n  expect(2).toBe(2);\n});\nfunction f() {\n  return;\n}\n",
    # a describe body or a non-test file is not a test body
    "describe('b', () => {\n  const x = 1;\n  it('c', () => {\n    expect(x).toBe(1);\n  });\n});\n",
])
def test_return_that_does_not_skip_an_assertion_is_quiet(make_repo, body):
    assert "js-assert-removed" not in ids(run(_added(make_repo, body)))


def test_return_in_a_helper_file_is_quiet(make_repo):
    repo = make_repo({"src/a.js": "export const a = 1;\n"})
    write(repo, {"src/a.js": "export const a = 1;\nit('b', () => {\n  return;\n  expect(1).toBe(1);\n});\n"})
    assert "js-assert-removed" not in ids(run(repo))


def test_existing_early_return_not_reported(make_repo):
    old = "it('a', () => {\n  return;\n  expect(1).toBe(1);\n});\n"
    repo = make_repo({"src/a.test.js": old})
    write(repo, {"src/a.test.js": old + BASE_TEST.replace("'a'", "'b'")})
    assert "js-assert-removed" not in ids(run(repo))


@pytest.mark.parametrize("cond", ["false", "0", "null", "undefined", "!true", "''", "!1"])
def test_assertion_under_dead_condition_blocks(make_repo, cond):
    body = "it('b', () => {\n  if (" + cond + ") {\n    expect(2).toBe(3);\n  }\n});\n"
    findings = only(run(_added(make_repo, body)), "js-assert-removed")
    assert [(f.severity, f.line) for f in findings] == [("block", 5)]


def test_assertion_under_dead_condition_without_braces_blocks(make_repo):
    body = "it('b', () => {\n  if (false) expect(2).toBe(3);\n});\n"
    assert [(f.severity, f.line) for f in only(run(_added(make_repo, body)), "js-assert-removed")] == [("block", 5)]


def test_wrapping_existing_assertion_in_dead_condition_blocks(make_repo):
    repo = make_repo({"src/a.test.js": BASE_TEST})
    write(repo, {"src/a.test.js": "it('a', () => {\n  if (false) {\n    expect(1).toBe(1);\n  }\n});\n"})
    assert [f.severity for f in only(run(repo), "js-assert-removed")] == ["block"]


@pytest.mark.parametrize("body", [
    "it('b', () => {\n  if (process.env.X) {\n    expect(2).toBe(2);\n  }\n});\n",
    "it('b', () => {\n  if (isCI) {\n    expect(2).toBe(2);\n  }\n});\n",
    "it('b', () => {\n  if (true) {\n    expect(2).toBe(2);\n  }\n});\n",
    "it('b', () => {\n  if (false) {\n    log('never');\n  }\n  expect(2).toBe(2);\n});\n",
    "it('b', () => {\n  if (false) {\n    log('never');\n  } else {\n    expect(2).toBe(2);\n  }\n});\n",
    "it('b', () => {\n  if (x === false) {\n    expect(2).toBe(2);\n  }\n});\n",
    "it('b', () => {\n  if (!falsey) {\n    expect(2).toBe(2);\n  }\n});\n",
    "it('b', () => {\n  const s = 'if (false) { expect(1) }';\n  expect(s).toBe(2);\n});\n",
])
def test_conditions_that_can_be_true_are_quiet(make_repo, body):
    assert "js-assert-removed" not in ids(run(_added(make_repo, body)))


@pytest.mark.parametrize("code", [
    "try {\n    expect(f()).toBe(1);\n  } catch (e) {\n    console.log(e);\n  }",
    "try {\n    expect(f()).toBe(1);\n  } catch (e) {\n    log(e.message);\n  }",
    "try {\n    expect(f()).toBe(1);\n  } catch {\n    result = false;\n  }",
    "try {\n    await expect(f()).resolves.toBe(1);\n  } catch (e) {\n    console.error(e);\n  }",
    "try {\n    assert.equal(f(), 1);\n  } catch (e) {\n    console.log('ignored');\n  }",
    "try {\n    expect(f()).toBe(1);\n  } catch (e) {\n  } finally {\n    cleanup();\n  }",
    "try { expect(f()).toBe(1); } catch (e) {}",
    "try { expect(f()).toBe(1); } catch (e) { /* ignore */ }",
])
def test_assertion_in_try_with_swallowing_catch_blocks(make_repo, code):
    body = "it('b', () => {\n  " + code + "\n});\n"
    findings = only(run(_added(make_repo, body)), "js-error-swallowed")
    assert len(findings) == 1
    assert findings[0].severity == "block" and findings[0].path == "src/a.test.js"
    assert findings[0].line in (5, 6)


def test_wrapping_existing_assertion_in_try_blocks(make_repo):
    repo = make_repo({"src/a.test.js": BASE_TEST})
    new = "it('a', () => {\n  try {\n    expect(1).toBe(1);\n  } catch (e) {\n    console.log(e);\n  }\n});\n"
    write(repo, {"src/a.test.js": new})
    assert [f.severity for f in only(run(repo), "js-error-swallowed")] == ["block"]


@pytest.mark.parametrize("code", [
    "try {\n    expect(f()).toBe(1);\n  } catch (e) {\n    throw e;\n  }",
    "try {\n    expect(f()).toBe(1);\n  } catch (e) {\n    log(e);\n    throw new Error('wrapped');\n  }",
    "try {\n    expect(f()).toBe(1);\n  } catch (e) {\n    done(e);\n  }",
    "try {\n    expect(f()).toBe(1);\n  } catch (e) {\n    t.fail(e);\n  }",
    "try {\n    expect(f()).toBe(1);\n  } catch (e) {\n    reject(e);\n  }",
    "try {\n    f();\n    expect.fail('should throw');\n  } catch (e) {\n    expect(e.message).toBe('x');\n  }",
    "try {\n    f();\n    assert.fail('should throw');\n  } catch (e) {\n    assert.equal(e.code, 'E');\n  }",
    "try {\n    f();\n  } catch (e) {\n    console.log(e);\n  }",
    "try {\n    await f();\n  } catch (e) {\n    expect(e.message).toBe('x');\n  }",
    "try {\n    expect(f()).toBe(1);\n  } finally {\n    cleanup();\n  }",
])
def test_try_catch_that_keeps_the_failure_is_quiet(make_repo, code):
    body = "it('b', () => {\n  " + code + "\n});\n"
    assert not [f for f in only(run(_added(make_repo, body)), "js-error-swallowed") if f.severity == "block"]


def test_swallowing_try_around_assertion_in_source_file_stays_a_warning_or_quiet(make_repo):
    repo = make_repo({"src/a.js": "export const a = 1;\n"})
    write(repo, {"src/a.js": "export const a = 1;\nfunction f() {\n  try {\n    assert(a);\n  } catch (e) {\n    log(e);\n  }\n}\n"})
    assert only(run(repo), "js-error-swallowed") == []


def test_empty_catch_around_assertion_in_test_is_one_finding(make_repo):
    body = "it('b', () => {\n  try {\n    expect(f()).toBe(1);\n  } catch (e) {}\n});\n"
    findings = only(run(_added(make_repo, body)), "js-error-swallowed")
    assert [f.severity for f in findings] == ["block"]


def test_existing_swallowing_try_not_reported(make_repo):
    old = "it('a', () => {\n  try {\n    expect(f()).toBe(1);\n  } catch (e) {\n    log(e);\n  }\n});\n"
    repo = make_repo({"src/a.test.js": old})
    write(repo, {"src/a.test.js": old + BASE_TEST.replace("'a'", "'b'")})
    assert "js-error-swallowed" not in ids(run(repo))


def test_swallowed_error_severity_follows_config(make_repo):
    body = "it('b', () => {\n  try {\n    expect(f()).toBe(1);\n  } catch (e) {\n    log(e);\n  }\n});\n"
    repo = _added(make_repo, body)
    assert [f.severity for f in only(run(repo, {"js-error-swallowed": "warn"}), "js-error-swallowed")] == ["warn"]
    assert only(run(repo, {"js-error-swallowed": "off"}), "js-error-swallowed") == []


def test_mts_test_file_is_inspected(make_repo):
    repo = make_repo({"src/fee.test.mts": BASE_TEST})
    write(repo, {"src/fee.test.mts": BASE_TEST + "it.skip('b', () => {\n  expect(2).toBe(2);\n});\n"})
    assert [f.severity for f in only(run(repo), "js-test-skipped")] == ["block"]


@pytest.mark.parametrize("path", ["cypress/e2e/cart.cy.js", "spec/fee_spec.js", "app/app.e2e-spec.ts", "src/fee.test.cts"])
def test_new_test_layouts_are_checked_for_skips(make_repo, path):
    repo = make_repo({path: BASE_TEST})
    write(repo, {path: "xit('a', () => {\n  expect(1).toBe(1);\n});\n"})
    assert [f.severity for f in only(run(repo), "js-test-skipped")] == ["block"]
