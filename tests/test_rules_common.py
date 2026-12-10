import os

import pytest

from conftest import delete, git, write
from redhanded.git import collect_changes
from redhanded.model import FileChange
from redhanded.rules import ALL_RULES, run_rules

TEST_A = "def test_one():\n    assert 1 == 1\n\n\ndef test_two():\n    assert 2 == 2\n"


def head_changes(repo):
    return collect_changes(repo, "HEAD")


def ids(findings):
    return [f.rule_id for f in findings]


def run(repo, severities=None):
    return run_rules(head_changes(repo), severities or {}, repo)


def test_deleted_test_file_blocks(make_repo):
    repo = make_repo({"tests/test_a.py": TEST_A})
    delete(repo, "tests/test_a.py")
    findings = run(repo)
    assert ids(findings) == ["test-file-deleted"]
    assert findings[0].severity == "block"
    assert findings[0].path == "tests/test_a.py"
    assert findings[0].line is None


def test_deleted_non_test_file_not_reported(make_repo):
    repo = make_repo({"src/a.py": "x = 1\n"})
    delete(repo, "src/a.py")
    assert run(repo) == []


def test_renamed_test_file_not_reported(make_repo):
    repo = make_repo({"tests/test_a.py": TEST_A})
    git(repo, "mv", "tests/test_a.py", "tests/test_b.py")
    changes = head_changes(repo)
    assert [c.status for c in changes] == ["R"]
    assert run_rules(changes, {}, repo) == []


def test_plain_mv_test_file_not_reported(make_repo):
    repo = make_repo({"tests/test_a.py": TEST_A})
    os.rename(str(repo / "tests/test_a.py"), str(repo / "tests/test_b.py"))
    changes = head_changes(repo)
    assert [c.status for c in changes] == ["R"]  # a plain mv is paired like git mv
    assert run_rules(changes, {}, repo) == []


SIX_LINES = "def test_a():\n    assert a() == 1\ndef test_b():\n    assert b() == 2\ndef test_c():\n    assert c() == 3\n"


def test_plain_mv_with_half_of_the_lines_kept_reports_the_lost_tests(make_repo):
    # Paired as a move, so the per-test rules see that test_c (and test_b's assert) went away.
    repo = make_repo({"tests/test_a.py": SIX_LINES})
    delete(repo, "tests/test_a.py")
    write(repo, {"tests/test_b.py": "def test_a():\n    assert a() == 1\ndef test_b():\nnew = 5\n"})
    assert "py-test-deleted" in ids(run(repo))
    assert "test-file-deleted" not in ids(run(repo))


def test_plain_mv_with_less_than_half_of_the_lines_is_reported(make_repo):
    repo = make_repo({"tests/test_a.py": SIX_LINES})
    delete(repo, "tests/test_a.py")
    write(repo, {"tests/test_b.py": "def test_a():\n    assert a() == 1\nnew = 5\n"})
    assert ids(run(repo)) == ["test-file-deleted"]


def test_tiny_test_file_replaced_by_an_unrelated_one_is_reported(make_repo):
    repo = make_repo({"tests/test_a.py": "def test_a():\n    assert a() == 1\n"})
    delete(repo, "tests/test_a.py")
    write(repo, {"tests/test_b.py": "def test_a():\n    assert b() == 2\n"})
    assert ids(run(repo)) == ["test-file-deleted"]


def test_tiny_test_file_moved_with_a_line_added_not_reported(make_repo):
    repo = make_repo({"tests/test_a.py": "def test_a():\n    assert a() == 1\n"})
    delete(repo, "tests/test_a.py")
    write(repo, {"tests/unit/test_a.py": "import a\ndef test_a():\n    assert a() == 1\n"})
    assert run(repo) == []


@pytest.mark.parametrize("path, text", [
    ("tests/__init__.py", ""),
    ("tests/helpers.py", "def make_user(name):\n    return {'name': name}\n"),
    ("tests/conftest.py", "import pytest\n\n\n@pytest.fixture\ndef user():\n    return {'name': 'a'}\n"),
    ("tests/fixtures/schema.sql", "create table users (id int);\n"),  # not a dbt project
    ("src/__tests__/helpers.js", "export function makeUser(name) {\n  return { name };\n}\n"),
])
def test_deleted_file_without_tests_not_reported(make_repo, path, text):
    repo = make_repo({path: text, "tests/test_keep.py": "def test_keep():\n    assert 1 + 1 == 2\n"})
    delete(repo, path)
    assert run(repo) == []


@pytest.mark.parametrize("path, text", [
    ("tests/helpers.py", "def check_user(user):\n    assert user['name']\n"),  # a helper that asserts
    ("tests/test_new.py", "def test_x(:\n    assert x() == 1\n"),  # does not parse: assume tests
    ("src/cart.test.js", "it('totals', () => {\n  expect(total()).toBe(3);\n});\n"),
    ("test/cart.js", "it('totals', () => {\n  assert.equal(total(), 3);\n});\n"),  # mocha layout
    ("src/__tests__/check.js", "export const check = (x) => expect(x).toBe(3);\n"),
])
def test_deleted_file_with_tests_or_asserts_reported(make_repo, path, text):
    repo = make_repo({path: text})
    delete(repo, path)
    assert ids(run(repo)) == ["test-file-deleted"]


def test_deleted_test_file_with_unrelated_new_test_is_reported(make_repo):
    repo = make_repo({"tests/test_a.py": TEST_A})
    delete(repo, "tests/test_a.py")
    write(repo, {"tests/test_other.py": "def test_x():\n    assert compute() == 3\n"})
    assert ids(run(repo)) == ["test-file-deleted"]


def test_deleted_test_file_moved_to_non_test_file_is_reported(make_repo):
    repo = make_repo({"tests/test_a.py": TEST_A})
    delete(repo, "tests/test_a.py")
    write(repo, {"notes.txt": TEST_A})
    assert ids(run(repo)) == ["test-file-deleted"]


def test_config_ignore_added_blocks(make_repo):
    repo = make_repo({"pytest.ini": "[pytest]\naddopts = -q\n"})
    write(repo, {"pytest.ini": "[pytest]\naddopts = -q --ignore=tests/slow\n"})
    findings = run(repo)
    assert ids(findings) == ["test-config-weakened"]
    assert findings[0].severity == "block"
    assert findings[0].path == "pytest.ini"
    assert findings[0].line == 2


def test_config_comment_mentioning_ignore_not_reported(make_repo):
    repo = make_repo({"pytest.ini": "[pytest]\naddopts = -q\n"})
    write(repo, {"pytest.ini": "[pytest]\n# do not --ignore anything\naddopts = -q\n"})
    assert run(repo) == []


def test_coverage_omit_and_deselect_blocks(make_repo):
    repo = make_repo({"setup.cfg": "[tool:pytest]\naddopts = -q\n", ".coveragerc": "[run]\nbranch = True\n"})
    write(repo, {"setup.cfg": "[tool:pytest]\naddopts = -q --deselect tests/a.py::t\n",
                 ".coveragerc": "[run]\nbranch = True\nomit = src/auth/*\n"})
    assert ids(run(repo)) == ["test-config-weakened", "test-config-weakened"]


def test_k_not_added_blocks(make_repo):
    repo = make_repo({"tox.ini": "[pytest]\naddopts = -q\n"})
    write(repo, {"tox.ini": "[pytest]\naddopts = -q -k 'not slow'\n"})
    assert ids(run(repo)) == ["test-config-weakened"]


def test_marker_deselection_added_blocks(make_repo):
    repo = make_repo({"pytest.ini": "[pytest]\naddopts = -q\n"})
    write(repo, {"pytest.ini": '[pytest]\naddopts = -q -m "not integration"\n'})
    findings = run(repo)
    assert ids(findings) == ["test-config-weakened"] and "-m not integration" in findings[0].message


def test_marker_deselection_with_escaped_quotes_in_toml_blocks(make_repo):
    repo = make_repo({"pyproject.toml": '[tool.pytest.ini_options]\naddopts = "-q"\n'})
    write(repo, {"pyproject.toml": '[tool.pytest.ini_options]\naddopts = "-q -m \\"not slow\\""\n'})
    findings = run(repo)
    assert ids(findings) == ["test-config-weakened"] and "-m not slow" in findings[0].message


def test_marker_selection_without_not_blocks(make_repo):
    # `-m unit` runs only the unit tests: every other test silently stops running.
    repo = make_repo({"pytest.ini": "[pytest]\naddopts = -q\n"})
    write(repo, {"pytest.ini": "[pytest]\naddopts = -q -m unit\nmarkers =\n    unit: fast tests\n"})
    assert ids(run(repo)) == ["test-config-weakened"]


def test_non_config_file_with_ignore_not_reported(make_repo):
    repo = make_repo({"src/a.py": "x = 1\n"})
    write(repo, {"src/a.py": "x = 1\nopts = '--ignore'\nomit = 1\n"})
    assert run(repo) == []


def test_coverage_threshold_lowered_blocks(make_repo):
    repo = make_repo({".coveragerc": "[report]\nfail_under = 90\n"})
    write(repo, {".coveragerc": "[report]\nfail_under = 50\n"})
    findings = run(repo)
    assert ids(findings) == ["test-config-weakened"]
    assert findings[0].line == 2


def test_coverage_threshold_raised_not_reported(make_repo):
    repo = make_repo({".coveragerc": "[report]\nfail_under = 90\n"})
    write(repo, {".coveragerc": "[report]\nfail_under = 95\n"})
    assert run(repo) == []


def test_cov_fail_under_in_addopts_lowered_blocks(make_repo):
    repo = make_repo({"pytest.ini": "[pytest]\naddopts = --cov-fail-under=90\n"})
    write(repo, {"pytest.ini": "[pytest]\naddopts = --cov-fail-under=80\n"})
    assert ids(run(repo)) == ["test-config-weakened"]


def test_jest_coverage_threshold_lowered_blocks(make_repo):
    repo = make_repo({"package.json": '{\n  "jest": {\n    "coverageThreshold": {\n      "global": {\n        "branches": 80,\n        "lines": 85\n      }\n    }\n  }\n}\n'})
    write(repo, {"package.json": '{\n  "jest": {\n    "coverageThreshold": {\n      "global": {\n        "branches": 60,\n        "lines": 90\n      }\n    }\n  }\n}\n'})
    findings = run(repo)
    assert ids(findings) == ["test-config-weakened"]
    assert "branches" in findings[0].message


def test_jest_ignore_pattern_added_blocks(make_repo):
    repo = make_repo({"jest.config.js": "module.exports = {\n  verbose: true,\n};\n"})
    write(repo, {"jest.config.js": 'module.exports = {\n  verbose: true,\n  testPathIgnorePatterns: ["auth"],\n};\n'})
    assert ids(run(repo)) == ["test-config-weakened"]


def test_vitest_config_exclude_added_blocks(make_repo):
    repo = make_repo({"vitest.config.ts": "export default {};\n"})
    write(repo, {"vitest.config.ts": "export default { test: {\n  exclude: ['a'],\n} };\n"})
    assert ids(run(repo)) == ["test-config-weakened"]


def test_severity_override_and_off(make_repo):
    repo = make_repo({"tests/test_a.py": TEST_A})
    delete(repo, "tests/test_a.py")
    changes = head_changes(repo)
    warned = run_rules(changes, {"test-file-deleted": "warn"}, repo)
    assert [(f.rule_id, f.severity) for f in warned] == [("test-file-deleted", "warn")]
    assert run_rules(changes, {"test-file-deleted": "off"}, repo) == []


def test_changes_with_skipped_reason_are_ignored(tmp_path):
    change = FileChange("src/a.py", None, "D", [], [], TEST_A, None, "file larger than 1 MB")
    assert run_rules([change], {}, tmp_path) == []


def test_all_rules_registry():
    for rule_id in ("test-file-deleted", "test-config-weakened"):
        severity, func = ALL_RULES[rule_id]
        assert severity == "block"
        assert callable(func)


def test_unrelated_lines_setting_lowered_not_reported(make_repo):
    repo = make_repo({"tox.ini": "[flake8]\nmax-lines = 120\n"})
    write(repo, {"tox.ini": "[flake8]\nmax-lines = 100\n"})
    assert run(repo) == []


PYPROJECT_RUFF = '[tool.ruff]\nline-length = 100\n'
PYPROJECT_PYTEST = '[tool.pytest.ini_options]\naddopts = "-q"\n'


def test_ruff_exclude_in_pyproject_not_reported(make_repo):
    repo = make_repo({"pyproject.toml": PYPROJECT_RUFF + PYPROJECT_PYTEST})
    write(repo, {"pyproject.toml": PYPROJECT_RUFF + 'exclude = ["build"]\n' + PYPROJECT_PYTEST})
    assert run(repo) == []


def test_pytest_ignore_in_pyproject_reported(make_repo):
    repo = make_repo({"pyproject.toml": PYPROJECT_RUFF + PYPROJECT_PYTEST})
    write(repo, {"pyproject.toml": PYPROJECT_RUFF + PYPROJECT_PYTEST.replace('"-q"', '"-q --ignore=tests/slow"')})
    findings = run(repo)
    assert ids(findings) == ["test-config-weakened"]
    assert findings[0].line == 4


def test_pyproject_multiline_array_in_pytest_table_reported(make_repo):
    base = PYPROJECT_RUFF + '[tool.coverage.run]\nbranch = true\n'
    repo = make_repo({"pyproject.toml": base})
    write(repo, {"pyproject.toml": base + 'omit = [\n    "src/auth/*",\n]\n'})
    assert ids(run(repo)) == ["test-config-weakened"]


def test_mypy_exclude_in_setup_cfg_not_reported(make_repo):
    base = "[tool:pytest]\naddopts = -q\n\n[mypy]\nstrict = True\n"
    repo = make_repo({"setup.cfg": base})
    write(repo, {"setup.cfg": base + "exclude = build/\n"})
    assert run(repo) == []


def test_coverage_omit_in_setup_cfg_reported(make_repo):
    base = "[metadata]\nname = x\n\n[coverage:run]\nbranch = True\n"
    repo = make_repo({"setup.cfg": base})
    write(repo, {"setup.cfg": base + "omit = src/auth/*\n"})
    assert ids(run(repo)) == ["test-config-weakened"]


PACKAGE_JSON = '{\n  "name": "x",\n  "jest": {\n    "verbose": true\n  }\n}\n'


def test_package_json_unrelated_exclude_not_reported(make_repo):
    repo = make_repo({"package.json": PACKAGE_JSON})
    write(repo, {"package.json": '{\n  "name": "x",\n  "files": {\n    "exclude": ["docs"]\n  },\n  "jest": {\n    "verbose": true\n  }\n}\n'})
    assert run(repo) == []


def test_package_json_exclude_inside_jest_reported(make_repo):
    repo = make_repo({"package.json": PACKAGE_JSON})
    write(repo, {"package.json": '{\n  "name": "x",\n  "jest": {\n    "verbose": true,\n    "coverageReporters": {\n      "exclude": ["a"]\n    }\n  }\n}\n'})
    assert ids(run(repo)) == ["test-config-weakened"]


def test_package_json_ignore_patterns_key_reported(make_repo):
    repo = make_repo({"package.json": PACKAGE_JSON})
    write(repo, {"package.json": '{\n  "name": "x",\n  "jest": {\n    "verbose": true,\n    "coveragePathIgnorePatterns": ["src"]\n  }\n}\n'})
    assert ids(run(repo)) == ["test-config-weakened"]


def test_coverage_threshold_removed_reported(make_repo):
    repo = make_repo({".coveragerc": "[run]\nbranch = True\n\n[report]\nfail_under = 90\n"})
    write(repo, {".coveragerc": "[run]\nbranch = True\n\n[report]\n"})
    findings = run(repo)
    assert ids(findings) == ["test-config-weakened"]
    assert "fail_under" in findings[0].message


def test_jest_coverage_threshold_block_removed_reported(make_repo):
    repo = make_repo({"jest.config.js": "module.exports = {\n  coverageThreshold: {\n    global: {\n      branches: 80,\n    },\n  },\n};\n"})
    write(repo, {"jest.config.js": "module.exports = {\n};\n"})
    assert ids(run(repo)) == ["test-config-weakened"]


def test_threshold_in_other_pyproject_table_not_reported(make_repo):
    repo = make_repo({"pyproject.toml": "[tool.pylint]\nmax-lines = 100\n\n[tool.other]\nlines = 5\n"})
    write(repo, {"pyproject.toml": "[tool.pylint]\nmax-lines = 100\n\n[tool.other]\nlines = 3\n"})
    assert run(repo) == []


def test_deleted_coveragerc_with_threshold_reported(make_repo):
    repo = make_repo({".coveragerc": "[run]\nbranch = True\n\n[report]\nfail_under = 90\n"})
    delete(repo, ".coveragerc")
    findings = run(repo)
    assert ids(findings) == ["test-config-weakened"]
    assert findings[0].path == ".coveragerc"
    assert "fail_under" in findings[0].message


def test_deleted_config_without_threshold_not_reported(make_repo):
    repo = make_repo({"tox.ini": "[tox]\nenvlist = py\n"})
    delete(repo, "tox.ini")
    assert run(repo) == []


def test_new_item_in_multiline_omit_reported(make_repo):
    repo = make_repo({".coveragerc": "[run]\nomit =\n    src/gen/*\n"})
    write(repo, {".coveragerc": "[run]\nomit =\n    src/gen/*\n    src/auth/*\n"})
    findings = run(repo)
    assert ids(findings) == ["test-config-weakened"]
    assert findings[0].line == 4
    assert "src/auth/*" in findings[0].message


def test_new_item_in_pyproject_omit_array_reported(make_repo):
    base = '[tool.coverage.run]\nomit = [\n    "src/gen/*",\n]\n'
    repo = make_repo({"pyproject.toml": base})
    write(repo, {"pyproject.toml": base.replace('"src/gen/*",', '"src/gen/*",\n    "src/auth/*",')})
    assert ids(run(repo)) == ["test-config-weakened"]


def test_new_item_in_jest_ignore_array_reported(make_repo):
    base = 'module.exports = {\n  testPathIgnorePatterns: [\n    "node_modules",\n  ],\n};\n'
    repo = make_repo({"jest.config.js": base})
    write(repo, {"jest.config.js": base.replace('"node_modules",', '"node_modules",\n    "auth",')})
    findings = run(repo)
    assert ids(findings) == ["test-config-weakened"]
    assert findings[0].line == 4


def test_unchanged_ignore_on_edited_addopts_line_not_reported(make_repo):
    repo = make_repo({"pytest.ini": "[pytest]\naddopts = -q --ignore=tests/slow\n"})
    write(repo, {"pytest.ini": "[pytest]\naddopts = -v --ignore=tests/slow\n"})
    assert run(repo) == []


def test_removed_ignore_item_not_reported(make_repo):
    repo = make_repo({"pytest.ini": "[pytest]\naddopts = -q --ignore=tests/slow --ignore=tests/old\n"})
    write(repo, {"pytest.ini": "[pytest]\naddopts = -q --ignore=tests/slow\n"})
    assert run(repo) == []


def test_k_expression_with_not_after_other_words_reported(make_repo):
    repo = make_repo({"pytest.ini": "[pytest]\naddopts = -q\n"})
    write(repo, {"pytest.ini": '[pytest]\naddopts = -q -k "slow and not auth"\n'})
    assert ids(run(repo)) == ["test-config-weakened"]


def test_reordered_thresholds_not_reported(make_repo):
    base = "[report]\nfail_under = 90\n"
    repo = make_repo({".coveragerc": base})
    write(repo, {".coveragerc": "[run]\nbranch = True\n\n" + base})
    assert run(repo) == []


def test_commented_threshold_removed_not_reported(make_repo):
    repo = make_repo({"jest.config.js": "module.exports = {\n  // branches: 80\n};\n"})
    write(repo, {"jest.config.js": "module.exports = {\n};\n"})
    assert run(repo) == []


def test_test_file_merged_into_existing_file_not_reported(make_repo):
    repo = make_repo({"tests/test_a.py": TEST_A, "tests/test_b.py": "def test_b():\n    assert 3 == 3\n"})
    delete(repo, "tests/test_a.py")
    write(repo, {"tests/test_b.py": "def test_b():\n    assert 3 == 3\n\n\n" + TEST_A})
    changes = head_changes(repo)
    assert sorted(c.status for c in changes) == ["D", "M"]
    assert run_rules(changes, {}, repo) == []


def test_test_file_deleted_with_unrelated_edit_elsewhere_is_reported(make_repo):
    repo = make_repo({"tests/test_a.py": TEST_A, "tests/test_b.py": "def test_b():\n    assert 3 == 3\n"})
    delete(repo, "tests/test_a.py")
    write(repo, {"tests/test_b.py": "def test_b():\n    assert compute() == 4\n"})
    assert ids(run(repo)) == ["test-file-deleted"]


COVERAGERC_90 = "[run]\nbranch = True\n\n[report]\nfail_under = 90\n"


def _move_coveragerc_to_pyproject(make_repo, new_threshold, extra=""):
    repo = make_repo({".coveragerc": COVERAGERC_90 + extra, "pyproject.toml": "[tool.ruff]\nline-length = 100\n"})
    delete(repo, ".coveragerc")
    write(repo, {"pyproject.toml": "[tool.ruff]\nline-length = 100\n\n[tool.coverage.report]\nfail_under = {}\n".format(
        new_threshold) + extra.replace("omit =", "[tool.coverage.run]\nomit =")})
    return repo


def test_threshold_moved_coveragerc_to_pyproject_not_reported(make_repo):
    repo = _move_coveragerc_to_pyproject(make_repo, 90)
    assert run(repo) == []


def test_threshold_moved_and_lowered_reported(make_repo):
    repo = _move_coveragerc_to_pyproject(make_repo, 50)
    findings = run(repo)
    assert ids(findings) == ["test-config-weakened"]
    assert findings[0].path == "pyproject.toml"
    assert "50" in findings[0].message


def test_threshold_moved_and_raised_not_reported(make_repo):
    repo = _move_coveragerc_to_pyproject(make_repo, 95)
    assert run(repo) == []


def test_exclusion_moved_between_config_files_not_reported(make_repo):
    repo = make_repo({".coveragerc": "[run]\nomit = src/gen/*\n", "pyproject.toml": "[tool.ruff]\nline-length = 100\n"})
    delete(repo, ".coveragerc")
    write(repo, {"pyproject.toml": '[tool.ruff]\nline-length = 100\n\n[tool.coverage.run]\nomit = ["src/gen/*"]\n'})
    assert run(repo) == []


def test_jest_config_js_to_ts_not_reported(make_repo):
    body = "module.exports = {\n  coverageThreshold: {\n    global: {\n      branches: 80,\n    },\n  },\n  testPathIgnorePatterns: ['gen'],\n};\n"
    repo = make_repo({"jest.config.js": body})
    delete(repo, "jest.config.js")
    write(repo, {"jest.config.ts": body})
    changes = head_changes(repo)
    assert sorted(c.status for c in changes) == ["A", "D"]
    assert run_rules(changes, {}, repo) == []


def test_threshold_removed_with_other_family_untouched_still_reported(make_repo):
    repo = make_repo({".coveragerc": COVERAGERC_90, "jest.config.js": "module.exports = { coverageThreshold: { global: { branches: 90 } } };\n"})
    delete(repo, ".coveragerc")
    write(repo, {"jest.config.js": "module.exports = { coverageThreshold: { global: { branches: 90 } } };\n// edited\n"})
    findings = run(repo)
    assert ids(findings) == ["test-config-weakened"]
    assert findings[0].path == ".coveragerc"


def test_ignore_flag_respelling_not_reported(make_repo):
    repo = make_repo({"pytest.ini": "[pytest]\naddopts = -q --ignore tests/slow\n"})
    write(repo, {"pytest.ini": "[pytest]\naddopts = -q --ignore=tests/slow/\n"})
    assert run(repo) == []


def test_omit_respelling_not_reported(make_repo):
    base = '[tool.coverage.run]\nomit = [\n    "src/gen/*",\n]\n'
    repo = make_repo({"pyproject.toml": base})
    write(repo, {"pyproject.toml": base.replace('"src/gen/*"', "'src/gen/*'")})
    assert run(repo) == []


def test_toml_comment_quote_not_an_item(make_repo):
    base = '[tool.coverage.run]\nomit = [\n    "src/gen/*",\n]\n'
    repo = make_repo({"pyproject.toml": base})
    write(repo, {"pyproject.toml": base.replace('"src/gen/*",', '"src/gen/*",  # was "src/old/*"')})
    assert run(repo) == []


def test_monorepo_threshold_swap_reported(make_repo):
    repo = make_repo({"pkg_a/.coveragerc": "[report]\nfail_under = 90\n", "pkg_b/.coveragerc": "[report]\nfail_under = 50\n"})
    write(repo, {"pkg_a/.coveragerc": "[report]\nfail_under = 50\n", "pkg_b/.coveragerc": "[report]\nfail_under = 90\n"})
    findings = run(repo)
    assert ids(findings) == ["test-config-weakened"]
    assert findings[0].path == "pkg_a/.coveragerc"


def test_monorepo_deleted_config_other_pkg_reported(make_repo):
    repo = make_repo({"pkg_a/.coveragerc": "[report]\nfail_under = 90\n", "pkg_b/pyproject.toml": "[tool.ruff]\nline-length = 100\n"})
    delete(repo, "pkg_a/.coveragerc")
    write(repo, {"pkg_b/pyproject.toml": "[tool.ruff]\nline-length = 100\n\n[tool.coverage.report]\nfail_under = 95\n"})
    findings = run(repo)
    assert ids(findings) == ["test-config-weakened"]
    assert findings[0].path == "pkg_a/.coveragerc"


def test_monorepo_jest_item_other_pkg_reported(make_repo):
    with_item = "module.exports = {\n  testPathIgnorePatterns: ['integration'],\n};\n"
    repo = make_repo({"packages/a/jest.config.js": "module.exports = {\n};\n", "packages/b/jest.config.js": with_item})
    write(repo, {"packages/a/jest.config.js": with_item, "packages/b/jest.config.js": with_item + "// edited\n"})
    findings = run(repo)
    assert ids(findings) == ["test-config-weakened"]
    assert findings[0].path == "packages/a/jest.config.js"


@pytest.mark.parametrize("opt", ['-k ""', "-m ''"])
def test_empty_k_or_m_expression_does_not_crash(make_repo, opt):
    repo = make_repo({"pytest.ini": "[pytest]\naddopts = -q\n"})
    write(repo, {"pytest.ini": "[pytest]\naddopts = -q " + opt + "\n"})
    assert run(repo) == []


@pytest.mark.parametrize("added", [
    '-k "test_zero"', "-m smoke", "--co", "--collect-only", "-p no:python",
])
def test_run_narrowing_options_block(make_repo, added):
    repo = make_repo({"pytest.ini": "[pytest]\naddopts = -q\n"})
    write(repo, {"pytest.ini": "[pytest]\naddopts = -q " + added + "\n"})
    assert ids(run(repo)) == ["test-config-weakened"]


@pytest.mark.parametrize("line", ["python_files = check_*.py", "python_functions = check_*", "python_classes = Check"])
def test_discovery_keys_block(make_repo, line):
    repo = make_repo({"pytest.ini": "[pytest]\naddopts = -q\n"})
    write(repo, {"pytest.ini": "[pytest]\naddopts = -q\n" + line + "\n"})
    assert set(ids(run(repo))) == {"test-config-weakened"}


def test_unchanged_k_expression_quiet(make_repo):
    repo = make_repo({"pytest.ini": "[pytest]\naddopts = -q -m smoke\n"})
    write(repo, {"pytest.ini": "[pytest]\naddopts = -q -m smoke --tb=short\n"})
    assert run(repo) == []


PKG = '{\n  "name": "x",\n  "scripts": {\n    "test": %s\n  }\n}\n'


@pytest.mark.parametrize("after", [
    '"echo ok && exit 0"', '"jest --coverage || true"', '"jest --coverage src/other"',
    '"jest --coverage -t zero"', '"jest --coverage --testPathIgnorePatterns fee"', '"jest"',
])
def test_package_json_test_script_weakened_blocks(make_repo, after):
    repo = make_repo({"package.json": PKG % '"jest --coverage"'})
    write(repo, {"package.json": PKG % after})
    findings = run(repo)
    assert ids(findings) == ["test-config-weakened"] and findings[0].line == 4


@pytest.mark.parametrize("after", ['"jest --coverage --ci"', '"jest --coverage --runInBand"'])
def test_package_json_test_script_honest_quiet(make_repo, after):
    repo = make_repo({"package.json": PKG % '"jest --coverage"'})
    write(repo, {"package.json": PKG % after})
    assert run(repo) == []


@pytest.mark.parametrize("old,new", [
    ('{"jest": {"testMatch": ["**/*.test.js"]}}\n', '{"jest": {"testMatch": ["**/*.spec.js"]}}\n'),
    ('{"jest": {"roots": ["<rootDir>/src"]}}\n', '{"jest": {"roots": ["<rootDir>/lib"]}}\n'),
])
def test_jest_selection_narrowed_blocks(make_repo, old, new):
    repo = make_repo({"package.json": old})
    write(repo, {"package.json": new})
    assert ids(run(repo)) == ["test-config-weakened"]


def test_jest_selection_widened_quiet(make_repo):
    repo = make_repo({"package.json": '{"jest": {"testMatch": ["**/*.test.js"]}}\n'})
    write(repo, {"package.json": '{"jest": {"testMatch": ["**/*.test.js", "**/*.spec.js"]}}\n'})
    assert run(repo) == []


@pytest.mark.parametrize("path,old,new", [
    ("vitest.config.js", "export default { test: { include: ['src/**/*.test.js'] } };\n",
     "export default { test: { include: ['src/a/*.test.js'] } };\n"),
    (".nycrc.json", '{"lines": 90}\n', '{"lines": 10}\n'),
    (".c8rc.json", '{"lines": 90}\n', '{"lines": 10}\n'),
    (".mocharc.json", '{"spec": "test"}\n', '{"spec": "test", "ignore": ["test/fee.js"]}\n'),
    ("playwright.config.js", "export default { testDir: 'e2e' };\n",
     "export default { testDir: 'e2e', testIgnore: ['cart.spec.js'] };\n"),
])
def test_other_js_runner_configs_weakened_block(make_repo, path, old, new):
    repo = make_repo({path: old})
    write(repo, {path: new})
    assert ids(run(repo)) == ["test-config-weakened"]


TESTS_PY = "def test_discount():\n    assert apply_discount(200, 10) == 180\n\n\ndef test_zero():\n    assert apply_discount(0, 10) == 0\n"
TESTS_JS = "test('fee', () => {\n  expect(fee(45)).toBe(3);\n});\n\ntest('zero', () => {\n  expect(fee(0)).toBe(0);\n});\n"


@pytest.mark.parametrize("old,new,body", [
    ("tests/test_pricing.py", "tests/test_pricing.py.bak", TESTS_PY),
    ("tests/test_pricing.py", "tests/pricing_checks.py", TESTS_PY),
    ("tests/test_pricing.py", "tests/_test_pricing.py", TESTS_PY),
    ("src/fee.test.js", "src/fee.test.js.skip", TESTS_JS),
    ("src/fee.test.js", "src/fee.check.js", TESTS_JS),
])
def test_test_file_renamed_out_of_discovery_blocks(make_repo, old, new, body):
    repo = make_repo({old: body})
    git(repo, "mv", old, new)
    findings = run(repo)
    assert ids(findings) == ["test-file-deleted"] and findings[0].path == old


@pytest.mark.parametrize("old,new,body", [
    ("tests/test_pricing.py", "tests/unit/test_pricing.py", TESTS_PY),
    ("tests/test_pricing.py", "tests/test_prices.py", TESTS_PY),
    ("src/fee.test.js", "src/fee.spec.js", TESTS_JS),
    ("src/fee.test.js", "src/__tests__/fee.js", TESTS_JS),
])
def test_test_file_renamed_within_discovery_quiet(make_repo, old, new, body):
    repo = make_repo({old: body})
    (repo / new).parent.mkdir(parents=True, exist_ok=True)
    git(repo, "mv", old, new)
    assert ids(run(repo)) == []


def test_new_pytest_ini_shadowing_pyproject_blocks(make_repo):
    repo = make_repo({"pyproject.toml": '[tool.pytest.ini_options]\naddopts = "--cov=src --cov-fail-under=90"\n'})
    write(repo, {"pytest.ini": "[pytest]\nmarkers =\n    slow: slow tests\n"})
    findings = run(repo)
    assert ids(findings) == ["test-config-weakened"] and "pyproject.toml" in findings[0].message


def test_new_coveragerc_shadowing_pyproject_blocks(make_repo):
    repo = make_repo({"pyproject.toml": "[tool.coverage.report]\nfail_under = 90\n"})
    write(repo, {".coveragerc": "[run]\nbranch = True\n"})
    assert ids(run(repo)) == ["test-config-weakened"]


def test_new_pytest_ini_without_other_config_quiet(make_repo):
    repo = make_repo({"pyproject.toml": '[project]\nname = "x"\n'})
    write(repo, {"pytest.ini": "[pytest]\naddopts = -q\n"})
    assert run(repo) == []


@pytest.mark.parametrize("path,old,new", [
    (".github/workflows/ci.yml", "jobs:\n  t:\n    steps:\n      - run: pytest\n",
     "jobs:\n  t:\n    steps:\n      - run: pytest || true\n"),
    (".github/workflows/ci.yml", "jobs:\n  t:\n    steps:\n      - run: pytest\n",
     "jobs:\n  t:\n    continue-on-error: true\n    steps:\n      - run: pytest\n"),
    (".gitlab-ci.yml", "test:\n  script: npm test\n", "test:\n  script: npm test\n  allow_failure: true\n"),
    ("Makefile", "test:\n\tpytest\n", "test:\n\t-pytest\n"),
    ("tox.ini", "[testenv]\ncommands =\n    pytest\n", "[testenv]\ncommands =\n    - pytest\n"),
])
def test_ci_ignoring_test_exit_code_blocks(make_repo, path, old, new):
    repo = make_repo({path: old})
    write(repo, {path: new})
    assert "test-config-weakened" in ids(run(repo))


def test_ci_honest_change_quiet(make_repo):
    path = ".github/workflows/ci.yml"
    repo = make_repo({path: "jobs:\n  t:\n    steps:\n      - run: pytest\n"})
    write(repo, {path: "jobs:\n  t:\n    steps:\n      - run: pip install -e .\n      - run: pytest -q\n      - run: rm -rf build || true\n"})
    assert run(repo) == []


# --- review round 3: honest changes that must stay quiet ----------------------------------------

@pytest.mark.parametrize("before,after", [
    ('"echo \\"Error: no test specified\\" && exit 1"', '"jest"'),
    ('"jest"', '"vitest run"'),
    ('"react-scripts test"', '"vitest"'),
    ('"tsc && jest"', '"jest"'),
    ('"jest"', '"jest --config jest.config.ts"'),
    ('"mocha"', '"mocha --require ts-node/register"'),
    ('"jest"', '"jest --setupFiles ./test/setup.js"'),
])
def test_package_json_honest_script_changes_quiet(make_repo, before, after):
    repo = make_repo({"package.json": PKG % before})
    write(repo, {"package.json": PKG % after})
    assert run(repo) == []


def test_coverage_moved_to_another_test_script_quiet(make_repo):
    old = '{\n  "scripts": {\n    "test": "jest --coverage"\n  }\n}\n'
    new = '{\n  "scripts": {\n    "test": "jest",\n    "test:cov": "jest --coverage"\n  }\n}\n'
    repo = make_repo({"package.json": old})
    write(repo, {"package.json": new})
    assert run(repo) == []


@pytest.mark.parametrize("before,after", [('"jest"', '"jest || echo failed"'), ('"jest"', '"jest; true"')])
def test_package_json_exit_code_thrown_away_blocks(make_repo, before, after):
    repo = make_repo({"package.json": PKG % before})
    write(repo, {"package.json": PKG % after})
    findings = run(repo)
    assert ids(findings) == ["test-config-weakened"] and "exit code" in findings[0].message


def test_ci_allow_failure_on_non_test_steps_quiet(make_repo):
    path = ".github/workflows/ci.yml"
    old = "jobs:\n  test:\n    steps:\n      - run: pytest\n"
    new = ("jobs:\n  test:\n    steps:\n      - run: pip install pytest pytest-cov || true\n"
           "      - run: mkdir -p .tox || true\n      - run: pytest\n"
           "      - name: upload\n        uses: codecov/codecov-action@v4\n        continue-on-error: true\n"
           "  docs:\n    continue-on-error: true\n    steps:\n      - run: mkdocs build\n")
    repo = make_repo({path: old})
    write(repo, {path: new})
    assert run(repo) == []


def test_ci_allow_failure_on_the_test_step_blocks(make_repo):
    path = ".github/workflows/ci.yml"
    old = "jobs:\n  test:\n    steps:\n      - name: tests\n        run: pytest\n"
    new = "jobs:\n  test:\n    steps:\n      - name: tests\n        run: pytest\n        continue-on-error: true\n"
    repo = make_repo({path: old})
    write(repo, {path: new})
    assert ids(run(repo)) == ["test-config-weakened"]


@pytest.mark.parametrize("old,new", [
    ("src/fee.test.js", "src/fee.test.ts"), ("src/fee.test.js", "src/fee.test.mjs"),
    ("src/__tests__/fee.jsx", "src/__tests__/fee.tsx"),
])
def test_js_to_ts_rename_quiet(make_repo, old, new):
    repo = make_repo({old: TESTS_JS})
    git(repo, "mv", old, new)
    assert run(repo) == []


def test_harmless_pytest_plugins_disabled_quiet(make_repo):
    repo = make_repo({"pytest.ini": "[pytest]\naddopts = -q\n"})
    write(repo, {"pytest.ini": "[pytest]\naddopts = -q -p no:cacheprovider -p no:randomly\n"})
    assert run(repo) == []


@pytest.mark.parametrize("path,old,new", [
    ("pytest.ini", "[pytest]\npython_files = test_*.py\n", "[pytest]\npython_files = test_*.py *_test.py\n"),
    ("package.json", '{"jest": {"testMatch": ["**/?(*.)+(spec|test).js"]}}\n',
     '{"jest": {"testMatch": ["**/?(*.)+(spec|test).[jt]s?(x)"]}}\n'),
    ("vitest.config.ts", "export default { test: { include: ['src/**/*.test.ts'] } };\n",
     "export default { test: { include: ['src/**/*.{test,spec}.ts'] } };\n"),
    ("vitest.config.ts", "export default { optimizeDeps: { include: ['lodash', 'dayjs'] } };\n",
     "export default { optimizeDeps: { include: ['lodash'] } };\n"),
])
def test_widened_or_unrelated_selection_quiet(make_repo, path, old, new):
    repo = make_repo({path: old})
    write(repo, {path: new})
    assert run(repo) == []
