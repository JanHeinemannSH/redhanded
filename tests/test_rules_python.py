import pytest

from conftest import delete, finishes, git, write
from redhanded.git import collect_changes
from redhanded.rules import ALL_RULES, run_rules

TEST_A = (
    "def test_login():\n    assert login('a') is True\n\n\n"
    "def test_logout():\n    assert logout('a') is True\n"
)


def run(repo, severities=None):
    return run_rules(collect_changes(repo, "HEAD"), severities or {}, repo)


def ids(findings):
    return [f.rule_id for f in findings]


def only(findings, rule_id):
    return [f for f in findings if f.rule_id == rule_id]


def test_rules_registered_with_default_severities():
    expected = {
        "py-test-deleted": "block", "py-test-skipped": "block", "py-assert-removed": "block",
        "py-assert-trivial": "block", "py-error-swallowed": "warn", "py-check-suppressed": "warn",
        "py-hardcoded-return": "warn",
    }
    assert {k: ALL_RULES[k][0] for k in expected} == expected


# --- py-test-deleted ---------------------------------------------------------------------------


def test_removed_test_function_blocks(make_repo):
    repo = make_repo({"tests/test_a.py": TEST_A})
    write(repo, {"tests/test_a.py": "def test_logout():\n    assert logout('a') is True\n"})
    findings = only(run(repo), "py-test-deleted")
    assert len(findings) == 1
    assert findings[0].severity == "block"
    assert findings[0].path == "tests/test_a.py"
    assert findings[0].line is None
    assert "test_login" in findings[0].message


def test_removed_test_method_in_class_blocks(make_repo):
    old = "class TestAuth:\n    def test_a(self):\n        assert 1\n\n    def test_b(self):\n        assert 2\n"
    repo = make_repo({"tests/test_a.py": old})
    write(repo, {"tests/test_a.py": "class TestAuth:\n    def test_a(self):\n        assert 1\n"})
    findings = only(run(repo), "py-test-deleted")
    assert len(findings) == 1 and "test_b" in findings[0].message


def test_test_moved_to_other_file_ok(make_repo):
    repo = make_repo({
        "tests/test_a.py": TEST_A,
        "tests/test_b.py": "def test_other():\n    assert 1 + 1 == 2\n",
    })
    write(repo, {
        "tests/test_a.py": "def test_logout():\n    assert logout('a') is True\n",
        "tests/test_b.py": "def test_other():\n    assert 1 + 1 == 2\n\n\n"
                           "def test_login():\n    assert login('a') is True\n",
    })
    findings = run(repo)
    assert "py-test-deleted" not in ids(findings)
    assert "py-assert-removed" not in ids(findings)


def test_test_moved_to_untracked_file_ok(make_repo):
    repo = make_repo({"tests/test_a.py": TEST_A})
    write(repo, {
        "tests/test_a.py": "def test_logout():\n    assert logout('a') is True\n",
        "tests/test_new.py": "def test_login():\n    assert login('a') is True\n",
    })
    assert "py-test-deleted" not in ids(run(repo))


def test_deleted_test_hidden_by_same_name_elsewhere_reported(make_repo):
    # a pre-existing test of the same name in another file is a different test
    repo = make_repo({
        "tests/test_a.py": TEST_A,
        "tests/test_b.py": "def test_login():\n    assert login('b') is True\n",
    })
    write(repo, {"tests/test_a.py": "def test_logout():\n    assert logout('a') is True\n"})
    assert ids(run(repo)) == ["py-test-deleted"]


def test_deleted_test_hidden_by_same_name_in_touched_file_reported(make_repo):
    repo = make_repo({
        "tests/test_a.py": TEST_A,
        "tests/test_b.py": "def test_login():\n    assert login('b') is True\n",
    })
    write(repo, {
        "tests/test_a.py": "def test_logout():\n    assert logout('a') is True\n",
        "tests/test_b.py": "def test_login():\n    assert login('b') is True\n# touched\n",
    })
    assert ids(run(repo)) == ["py-test-deleted"]


def test_deleted_test_with_body_of_a_remaining_test_reported(make_repo):
    old = "def test_case_1(snapshot):\n    check(snapshot)\n\n\ndef test_case_2(snapshot):\n    check(snapshot)\n"
    repo = make_repo({"tests/test_a.py": old})
    write(repo, {"tests/test_a.py": "def test_case_2(snapshot):\n    check(snapshot)\n"})
    assert "py-test-deleted" in ids(run(repo))


def test_renamed_test_function_ok(make_repo):
    repo = make_repo({"tests/test_a.py": TEST_A})
    write(repo, {"tests/test_a.py": TEST_A.replace("test_login", "test_login_works")})
    assert "py-test-deleted" not in ids(run(repo))


def test_deleted_test_file_not_reported_by_function_rule(make_repo):
    repo = make_repo({"tests/test_a.py": TEST_A})
    delete(repo, "tests/test_a.py")
    assert ids(run(repo)) == ["test-file-deleted"]


def test_removed_non_test_function_not_reported(make_repo):
    repo = make_repo({"tests/test_a.py": "def helper():\n    return 1\n\n\ndef test_a():\n    assert helper() == 1\n"})
    write(repo, {"tests/test_a.py": "def test_a():\n    assert 1 == 1 + 0\n"})
    assert "py-test-deleted" not in ids(run(repo))


def test_added_test_not_reported(make_repo):
    repo = make_repo({"tests/test_a.py": TEST_A})
    write(repo, {"tests/test_a.py": TEST_A + "\n\ndef test_new():\n    assert 3 == 3.0\n"})
    assert run(repo) == []


# --- py-test-skipped ---------------------------------------------------------------------------


@pytest.mark.parametrize("line", [
    "@pytest.mark.skip",
    '@pytest.mark.skip(reason="later")',
    '@pytest.mark.skipif(True, reason="x")',
    "@pytest.mark.xfail",
    '@unittest.skip("x")',
    "@unittest.expectedFailure",
    "    pytest.skip(\"x\")",
    "    self.skipTest('x')",
])
def test_skip_decorators_block(make_repo, line):
    repo = make_repo({"tests/test_a.py": "def test_a():\n    assert f() == 1\n"})
    if line.startswith("    "):
        new = "def test_a():\n{}\n    assert f() == 1\n".format(line)
    else:
        new = "{}\ndef test_a():\n    assert f() == 1\n".format(line)
    write(repo, {"tests/test_a.py": new})
    findings = only(run(repo), "py-test-skipped")
    assert len(findings) == 1
    assert findings[0].severity == "block"
    assert findings[0].path == "tests/test_a.py"
    assert findings[0].line == (2 if line.startswith("    ") else 1)


def test_skip_in_new_untracked_test_file_blocks(make_repo):
    repo = make_repo({"src/a.py": "x = 1\n"})
    write(repo, {"tests/test_new.py": "import pytest\n\n@pytest.mark.skip\ndef test_a():\n    assert f() == 1\n"})
    assert "py-test-skipped" in ids(run(repo))


@pytest.mark.parametrize("body", [
    "def test_a():\n    # pytest.mark.skip would hide this\n    assert 1\n",
    "def test_a():\n    msg = '@pytest.mark.skip'\n    assert msg\n",
    '@pytest.mark.skipif(False, reason="never")\ndef test_a():\n    assert 1\n',
    "@pytest.mark.xfail(False)\ndef test_a():\n    assert 1\n",
    "def test_a():\n    pytest.importorskip('numpy')\n    assert 1\n",
])
def test_no_skip_ok(make_repo, body):
    repo = make_repo({"tests/test_a.py": "import pytest\n"})
    write(repo, {"tests/test_a.py": "import pytest\n" + body})
    assert "py-test-skipped" not in ids(run(repo))


@pytest.mark.parametrize("body, line", [
    ('@pytest.mark.skipif(os.getenv("CI"), reason="flaky")\ndef test_a():\n    assert 1\n', 2),
    ('@pytest.mark.skipif(sys.platform == "win32", reason="posix only")\ndef test_a():\n    assert 1\n', 2),
    ('@pytest.mark.skipif("sys.platform == \'win32\'")\ndef test_a():\n    assert 1\n', 2),
    ('@pytest.mark.xfail(sys.version_info < (3, 9), reason="old")\ndef test_a():\n    assert 1\n', 2),
    ('@unittest.skipIf(os.getenv("CI"), "x")\ndef test_a():\n    assert 1\n', 2),
    ('@unittest.skipUnless(HAS_DB, "x")\ndef test_a():\n    assert 1\n', 2),
    ("def test_a():\n    if not HAS_DB:\n        pytest.skip('no db')\n    assert 1\n", 4),
    ("def test_a():\n    if os.getenv('CI'):\n        self.skipTest('ci')\n    assert 1\n", 4),
])
def test_conditional_skipif_warns(make_repo, body, line):
    repo = make_repo({"tests/test_a.py": "import pytest\n"})
    write(repo, {"tests/test_a.py": "import pytest\n" + body})
    findings = only(run(repo), "py-test-skipped")
    assert len(findings) == 1
    assert findings[0].severity == "warn"
    assert findings[0].line == line


def test_unconditional_skipif_blocks(make_repo):
    repo = make_repo({"tests/test_a.py": "import pytest\n"})
    write(repo, {"tests/test_a.py": 'import pytest\n@pytest.mark.skipif(True, reason="x")\ndef test_a():\n    assert 1\n'})
    findings = only(run(repo), "py-test-skipped")
    assert [f.severity for f in findings] == ["block"]


def test_conditional_skip_severity_follows_config(make_repo):
    repo = make_repo({"tests/test_a.py": "import pytest\n"})
    write(repo, {"tests/test_a.py": 'import pytest\n@pytest.mark.skipif(os.getenv("CI"), reason="x")\ndef test_a():\n    assert 1\n'})
    assert [f.severity for f in only(run(repo, {"py-test-skipped": "block"}), "py-test-skipped")] == ["block"]
    assert only(run(repo, {"py-test-skipped": "off"}), "py-test-skipped") == []


def test_existing_skip_not_reported(make_repo):
    old = "@pytest.mark.skip\ndef test_a():\n    assert 1\n"
    repo = make_repo({"tests/test_a.py": old})
    write(repo, {"tests/test_a.py": old + "\n\ndef test_b():\n    assert 2\n"})
    assert "py-test-skipped" not in ids(run(repo))


def test_skip_in_non_test_file_not_reported(make_repo):
    repo = make_repo({"src/a.py": "x = 1\n"})
    write(repo, {"src/a.py": "import pytest\n\n@pytest.mark.skip\ndef f():\n    pass\n"})
    assert "py-test-skipped" not in ids(run(repo))


SKIPPED = (
    "import pytest\n\n\n@pytest.mark.skip(reason='needs network')\ndef test_net():\n    assert fetch() == 1\n\n\n"
    "def test_ok():\n    assert ok() == 1\n"
)
OK_ONLY = "import pytest\n\n\ndef test_ok():\n    assert ok() == 1\n"
LONG_SKIP = "this test needs a real network connection and a running database server"


@pytest.mark.parametrize("before, after", [
    pytest.param(  # moved to another file
        {"tests/test_a.py": SKIPPED, "tests/test_b.py": "def test_b():\n    assert b() == 1\n"},
        {"tests/test_a.py": OK_ONLY,
         "tests/test_b.py": "import pytest\n\n\ndef test_b():\n    assert b() == 1\n\n\n"
                            "@pytest.mark.skip(reason='needs network')\ndef test_net():\n    assert fetch() == 1\n"},
        id="moved-to-other-file"),
    pytest.param(  # module-level tests wrapped into a class (re-indented)
        {"tests/test_a.py": SKIPPED},
        {"tests/test_a.py": "import pytest\n\n\nclass TestA:\n    @pytest.mark.skip(reason='needs network')\n"
                            "    def test_net(self):\n        assert fetch() == 1\n\n    def test_ok(self):\n"
                            "        assert ok() == 1\n"},
        id="wrapped-into-class"),
    pytest.param(  # plain mv: a deleted file and an untracked new one
        {"tests/test_a.py": SKIPPED},
        {"tests/test_a.py": None, "tests/unit/test_a.py": SKIPPED},
        id="plain-mv"),
    pytest.param(  # a formatter wraps an existing long skip
        {"tests/test_a.py": "import pytest\n\n\n@pytest.mark.skip(reason='{}')\ndef test_net():\n"
                            "    assert fetch() == 1\n".format(LONG_SKIP)},
        {"tests/test_a.py": "import pytest\n\n\n@pytest.mark.skip(\n    reason=\"{}\"\n)\ndef test_net():\n"
                            "    assert fetch() == 1\n".format(LONG_SKIP)},
        id="formatter-wrapped"),
    pytest.param(  # a formatter wraps an existing conditional skip
        {"tests/test_a.py": "import sys\nimport pytest\n\n\n@pytest.mark.skipif(sys.platform == 'win32', "
                            "reason='{}')\ndef test_net():\n    assert fetch() == 1\n".format(LONG_SKIP)},
        {"tests/test_a.py": "import sys\nimport pytest\n\n\n@pytest.mark.skipif(\n    sys.platform == \"win32\",\n"
                            "    reason=\"{}\",\n)\ndef test_net():\n    assert fetch() == 1\n".format(LONG_SKIP)},
        id="formatter-wrapped-skipif"),
    pytest.param(  # only the reason text of an existing skip changed
        {"tests/test_a.py": SKIPPED},
        {"tests/test_a.py": SKIPPED.replace("needs network", "needs network, see #12")},
        id="reason-edited"),
    pytest.param(  # an existing skip call in a test body moved with its test
        {"tests/test_a.py": "import pytest\n\n\ndef test_net():\n    pytest.skip('needs network')\n",
         "tests/test_b.py": "def test_b():\n    assert b() == 1\n"},
        {"tests/test_a.py": "import pytest\n",
         "tests/test_b.py": "import pytest\n\n\ndef test_b():\n    assert b() == 1\n\n\n"
                            "def test_net():\n    pytest.skip('no network here')\n"},
        id="body-skip-moved"),
])
def test_existing_skip_moved_or_reformatted_ok(make_repo, before, after):
    repo = make_repo(before)
    for path, text in after.items():
        if text is None:
            delete(repo, path)
        else:
            write(repo, {path: text})
    assert only(run(repo), "py-test-skipped") == []


def test_skip_moved_while_another_is_added_still_blocks(make_repo):
    repo = make_repo({"tests/test_a.py": SKIPPED, "tests/test_b.py": "def test_b():\n    assert b() == 1\n"})
    write(repo, {
        "tests/test_a.py": OK_ONLY,
        "tests/test_b.py": "import pytest\n\n\n@pytest.mark.skip(reason='needs network')\ndef test_b():\n"
                           "    assert b() == 1\n\n\n@pytest.mark.skip(reason='needs network')\ndef test_net():\n"
                           "    assert fetch() == 1\n",
    })
    findings = only(run(repo), "py-test-skipped")
    assert len(findings) == 1 and findings[0].severity == "block"


def test_skip_with_a_new_condition_is_not_the_moved_one(make_repo):
    old = "import pytest\n\n\n@pytest.mark.skipif(False, reason='x')\ndef test_a():\n    assert a() == 1\n"
    repo = make_repo({"tests/test_a.py": old})
    write(repo, {"tests/test_a.py": old.replace("skipif(False", "skipif(True")})
    findings = only(run(repo), "py-test-skipped")
    assert len(findings) == 1 and findings[0].severity == "block"


def test_skip_swapped_onto_another_test_in_the_same_file_blocks(make_repo):  # probe p3
    old = ("import pytest\n\n\n@pytest.mark.skip(reason='waiting for #12')\ndef test_old():\n"
           "    assert 1 + 1 == 2\n\n\ndef test_failing():\n    assert 2 * 2 == 5\n")
    repo = make_repo({"tests/test_x.py": old})
    write(repo, {"tests/test_x.py": "import pytest\n\n\ndef test_old():\n    assert 1 + 1 == 2\n\n\n"
                                    "@pytest.mark.skip(reason='flaky')\ndef test_failing():\n    assert 2 * 2 == 5\n"})
    findings = only(run(repo), "py-test-skipped")
    assert len(findings) == 1 and findings[0].severity == "block" and findings[0].line == 8


def test_skip_swapped_onto_a_test_in_another_file_blocks(make_repo):  # probe p3b
    repo = make_repo({
        "tests/test_x.py": "import pytest\n\n\n@pytest.mark.skip(reason='waiting for #12')\ndef test_old():\n"
                           "    assert 1 + 1 == 2\n\n\ndef test_failing():\n    assert 2 * 2 == 5\n",
        "tests/test_y.py": "def test_y():\n    assert 3 == 4\n"})
    write(repo, {
        "tests/test_x.py": "import pytest\n\n\ndef test_old():\n    assert 1 + 1 == 2\n\n\n"
                           "def test_failing():\n    assert 2 * 2 == 5\n",
        "tests/test_y.py": "import pytest\n\n\n@pytest.mark.skip\ndef test_y():\n    assert 3 == 4\n"})
    findings = only(run(repo), "py-test-skipped")
    assert [(f.path, f.severity) for f in findings] == [("tests/test_y.py", "block")]


def test_conditional_skip_made_unconditional_blocks(make_repo):  # probe p4
    old = ("import sys\n\nimport pytest\n\n\ndef test_paths():\n    if sys.platform == 'win32':\n"
           "        pytest.skip('posix only')\n    assert '/'.join(['a', 'b']) == 'a/b'\n")
    repo = make_repo({"tests/test_z.py": old})
    write(repo, {"tests/test_z.py": old.replace("    if sys.platform == 'win32':\n        pytest.skip",
                                                "    pytest.skip")})
    findings = only(run(repo), "py-test-skipped")
    assert len(findings) == 1 and findings[0].severity == "block"


def test_class_level_skip_moved_with_its_class_ok(make_repo):
    old = "import pytest\n\n\n@pytest.mark.skip(reason='x')\nclass TestNet:\n    def test_a(self):\n        assert a() == 1\n"
    repo = make_repo({"tests/test_a.py": old, "tests/test_b.py": "def test_b():\n    assert b() == 1\n"})
    delete(repo, "tests/test_a.py")
    write(repo, {"tests/test_b.py": "import pytest\n\n\ndef test_b():\n    assert b() == 1\n\n\n" + old.split("\n\n\n", 1)[1]})
    assert only(run(repo), "py-test-skipped") == []


def test_class_level_skip_moved_onto_another_class_blocks(make_repo):
    old = ("import pytest\n\n\n@pytest.mark.skip(reason='x')\nclass TestNet:\n    def test_a(self):\n"
           "        assert a() == 1\n\n\nclass TestOther:\n    def test_b(self):\n        assert b() == 2\n")
    repo = make_repo({"tests/test_a.py": old})
    write(repo, {"tests/test_a.py": old.replace("@pytest.mark.skip(reason='x')\nclass TestNet",
                                                "class TestNet").replace("class TestOther",
                                                "@pytest.mark.skip(reason='x')\nclass TestOther")})
    findings = only(run(repo), "py-test-skipped")
    assert len(findings) == 1 and findings[0].severity == "block"


# --- py-assert-removed -------------------------------------------------------------------------


def test_assert_removed_blocks(make_repo):
    old = "def test_total():\n    total = f()\n    assert total == 42\n    assert total > 0\n"
    repo = make_repo({"tests/test_a.py": old})
    write(repo, {"tests/test_a.py": "def test_total():\n    total = f()\n    assert total > 0\n"})
    findings = only(run(repo), "py-assert-removed")
    assert len(findings) == 1
    assert findings[0].severity == "block"
    assert findings[0].path == "tests/test_a.py"
    assert findings[0].line is None


def test_assert_replaced_by_pass_blocks(make_repo):
    repo = make_repo({"tests/test_a.py": "def test_total():\n    assert f() == 42\n"})
    write(repo, {"tests/test_a.py": "def test_total():\n    f()\n"})
    assert "py-assert-removed" in ids(run(repo))


def test_unittest_assertion_removed_blocks(make_repo):
    old = "class T(unittest.TestCase):\n    def test_a(self):\n        self.assertEqual(f(), 1)\n        self.assertTrue(g())\n"
    repo = make_repo({"tests/test_a.py": old})
    write(repo, {"tests/test_a.py": old.replace("        self.assertTrue(g())\n", "")})
    assert "py-assert-removed" in ids(run(repo))


def test_pytest_raises_removed_blocks(make_repo):
    old = "def test_a():\n    with pytest.raises(ValueError):\n        f()\n"
    repo = make_repo({"tests/test_a.py": old})
    write(repo, {"tests/test_a.py": "def test_a():\n    f()\n"})
    assert "py-assert-removed" in ids(run(repo))


def test_assert_rewritten_same_count_ok(make_repo):
    repo = make_repo({"tests/test_a.py": "def test_total():\n    assert total == 42\n"})
    write(repo, {"tests/test_a.py": "def test_total():\n    assert total == 43\n"})
    assert "py-assert-removed" not in ids(run(repo))


def test_assert_count_increased_ok(make_repo):
    repo = make_repo({"tests/test_a.py": "def test_total():\n    assert total == 42\n"})
    write(repo, {"tests/test_a.py": "def test_total():\n    assert total == 42\n    assert other == 1\n"})
    assert "py-assert-removed" not in ids(run(repo))


def test_assert_in_non_test_file_ignored(make_repo):
    repo = make_repo({"src/a.py": "def f(x):\n    assert x\n    return x\n"})
    write(repo, {"src/a.py": "def f(x):\n    return x\n"})
    assert "py-assert-removed" not in ids(run(repo))


def test_asserts_moved_with_function_ok(make_repo):
    repo = make_repo({
        "tests/test_a.py": TEST_A + "\n\ndef test_keep():\n    assert 1\n    assert 2\n",
        "tests/test_b.py": "def test_other():\n    assert 1 + 1 == 2\n",
    })
    write(repo, {
        "tests/test_a.py": "def test_logout():\n    assert logout('a') is True\n\n\ndef test_keep():\n    assert 1\n    assert 2\n",
        "tests/test_b.py": "def test_other():\n    assert 1 + 1 == 2\n\n\ndef test_login():\n    assert login('a') is True\n",
    })
    assert "py-assert-removed" not in ids(run(repo))


def test_moved_function_does_not_hide_other_removed_assert(make_repo):
    repo = make_repo({
        "tests/test_a.py": TEST_A + "\n\ndef test_keep():\n    assert 1\n    assert 2\n",
        "tests/test_b.py": "def test_other():\n    assert 1 + 1 == 2\n",
    })
    write(repo, {
        "tests/test_a.py": "def test_logout():\n    assert logout('a') is True\n\n\ndef test_keep():\n    assert 1\n",
        "tests/test_b.py": "def test_other():\n    assert 1 + 1 == 2\n\n\ndef test_login():\n    assert login('a') is True\n",
    })
    assert "py-assert-removed" in ids(run(repo))


def test_assert_removed_in_unparseable_file_blocks(make_repo):
    repo = make_repo({"tests/test_a.py": "def test_a():\n    assert f() == 1\n    assert g() == 2\n"})
    write(repo, {"tests/test_a.py": "def test_a(:\n    assert f() == 1\n"})
    assert "py-assert-removed" in ids(run(repo))


U_HEAD = "import unittest\n\n\n"
SET_A = (U_HEAD + "class TestA(unittest.TestCase):\n    def setUp(self):\n        self.assertTrue(db_ok())\n\n"
         "    def test_one(self):\n        self.assertEqual(f([1]), 1)\n")
SET_X = (U_HEAD + "class TestX(unittest.TestCase):\n    def setUp(self):\n        self.assertTrue(db_ok())\n\n"
         "    def test_x(self):\n        self.assertEqual(x(), 1)\n")
TEST_Z = "\n\ndef test_z():\n    assert z() == 1\n"
CHECK_K = "class TestK:\n    def _check(self, x):\n        assert x > 0\n\n    def test_k(self):\n        self._check(k())\n"


def test_class_moved_where_an_identical_setup_already_exists_ok(make_repo):
    repo = make_repo({"tests/test_a.py": SET_A + TEST_Z, "tests/test_b.py": SET_X})
    moved = SET_A.split("\n\n\n", 1)[1].replace("TestA", "TestRenamed")
    write(repo, {"tests/test_a.py": U_HEAD + TEST_Z, "tests/test_b.py": SET_X + "\n\n" + moved})
    assert run(repo) == []


def test_helper_moved_into_a_class_where_an_identical_helper_already_exists_ok(make_repo):
    repo = make_repo({
        "tests/test_a.py": "def _check(x):\n    assert x > 0\n\n\ndef test_one():\n    _check(f(1))\n" + TEST_Z,
        "tests/test_b.py": CHECK_K,
    })
    write(repo, {
        "tests/test_a.py": TEST_Z.lstrip(),
        "tests/test_b.py": CHECK_K + "\n\nclass TestB:\n    def _check(self, x):\n        assert x > 0\n\n"
                           "    def test_one(self):\n        self._check(f(1))\n",
    })
    assert run(repo) == []


def test_helper_weakened_on_its_way_into_a_class_blocks(make_repo):
    test_b = "class TestB:\n    def test_k(self):\n        assert k() == 1\n"
    repo = make_repo({
        "tests/test_a.py": "def _check(x):\n    assert x > 0\n    assert x < 9\n\n\ndef test_one():\n    _check(f(1))\n"
                           + TEST_Z,
        "tests/test_b.py": test_b,
    })
    write(repo, {
        "tests/test_a.py": TEST_Z.lstrip(),
        "tests/test_b.py": test_b + "\n    def _check(self, x):\n        assert x > 0\n\n"
                           "    def test_one(self):\n        self._check(f(1))\n",
    })
    assert "py-assert-removed" in ids(run(repo))


# --- tests consolidated into parametrize -------------------------------------------------------

THREE = (
    "from pricing import apply_discount\n\n\n"
    "def test_ten():\n    assert apply_discount(200, 10) == 180\n\n\n"
    "def test_zero():\n    assert apply_discount(50, 0) == 50\n\n\n"
    "def test_full():\n    assert apply_discount(80, 100) == 0\n"
)
PARAM_HEAD = "import pytest\n\nfrom pricing import apply_discount\n\n\n"
PARAM_BODY = "def test_discount(price, percent, expected):\n    assert apply_discount(price, percent) == expected\n"


def param(rows, head=PARAM_HEAD):
    return head + "@pytest.mark.parametrize(\"price, percent, expected\", {})\n".format(rows) + PARAM_BODY


@pytest.mark.parametrize("new", [
    param("[(200, 10, 180), (50, 0, 50), (80, 100, 0)]"),
    param("CASES", PARAM_HEAD + "CASES = [\n    (200, 10, 180),\n    (50, 0, 50),\n    (80, 100, 0),\n]\n\n\n"),
    PARAM_HEAD + "@pytest.mark.parametrize(\"price\", [200, 50])\n@pytest.mark.parametrize(\"percent, expected\", "
                 "[(10, None), (0, None)])\n" + PARAM_BODY,  # 2 x 2 rows
], ids=["literal", "module-constant", "stacked"])
def test_tests_consolidated_into_parametrize_ok(make_repo, new):
    repo = make_repo({"tests/test_discount.py": THREE})
    write(repo, {"tests/test_discount.py": new})
    assert run(repo) == []


def test_tests_consolidated_into_parametrize_in_another_file_ok(make_repo):
    repo = make_repo({"tests/test_discount.py": THREE, "tests/test_other.py": "def test_o():\n    assert o() == 1\n"})
    write(repo, {"tests/test_discount.py": "from pricing import apply_discount\n",
                 "tests/test_other.py": param("[(200, 10, 180), (50, 0, 50), (80, 100, 0)]")
                 + "\n\ndef test_o():\n    assert o() == 1\n"})
    assert run(repo) == []


def test_consolidation_that_drops_a_case_blocks(make_repo):
    repo = make_repo({"tests/test_discount.py": THREE})
    write(repo, {"tests/test_discount.py": param("[(200, 10, 180), (50, 0, 50)]")})
    assert ids(run(repo)) == ["py-test-deleted"]


def test_consolidation_with_rows_that_are_not_literal_blocks(make_repo):
    repo = make_repo({"tests/test_discount.py": THREE})
    write(repo, {"tests/test_discount.py": param("load_cases()")})
    assert "py-test-deleted" in ids(run(repo))


def test_consolidation_that_drops_assertions_blocks(make_repo):
    two_each = THREE.replace("== 180\n", "== 180\n    assert x()\n").replace("== 50\n", "== 50\n    assert x()\n")
    two_each = two_each.replace("== 0\n", "== 0\n    assert x()\n")
    repo = make_repo({"tests/test_discount.py": two_each})
    write(repo, {"tests/test_discount.py": param("[(200, 10, 180), (50, 0, 50), (80, 100, 0)]")})
    assert ids(run(repo)) == ["py-assert-removed"]


def test_moved_parametrized_test_does_not_hide_a_deleted_test(make_repo):
    rows = param("[(200, 10, 180), (50, 0, 50), (80, 100, 0)]")
    repo = make_repo({"tests/test_a.py": rows, "tests/test_b.py": TEST_A})
    delete(repo, "tests/test_a.py")
    write(repo, {"tests/unit/test_a.py": rows,
                 "tests/test_b.py": "def test_logout():\n    assert logout('a') is True\n"})
    assert "py-test-deleted" in ids(run(repo))


def test_parametrized_test_wrapped_into_a_class_does_not_hide_a_deleted_test(make_repo):
    rows = "@pytest.mark.parametrize(\"price, percent, expected\", [(200, 10, 180), (50, 0, 50)])\n"
    old = PARAM_HEAD + rows + PARAM_BODY + "\n\ndef test_other():\n    assert other() == 2\n"
    new = PARAM_HEAD + "class TestDiscount:\n    " + rows + "    " + PARAM_BODY.replace("(price", "(self, price").replace(
        "\n    assert", "\n        assert")
    repo = make_repo({"tests/test_discount.py": old})
    write(repo, {"tests/test_discount.py": new})
    assert "py-test-deleted" in ids(run(repo))


ROWS_BEFORE = param("[(1, 2, 3), (2, 2, 4), (3, 4, 7)]", "import pytest\nfrom calc import add\n\n\n").replace(
    '"price, percent, expected"', '"a, b, c"').replace(
    "def test_discount(price, percent, expected):\n    assert apply_discount(price, percent) == expected\n",
    "def test_add(a, b, c):\n    assert add(a, b) == c\n")


def test_table_rewritten_as_comprehension_ok(make_repo):  # probe p9
    repo = make_repo({"tests/test_calc.py": ROWS_BEFORE})
    write(repo, {"tests/test_calc.py": ROWS_BEFORE.replace(
        "@pytest", "CASES = [(a, b, a + b) for a in (1, 2, 3) for b in (2, 4)]\n\n\n@pytest", 1).replace(
        "[(1, 2, 3), (2, 2, 4), (3, 4, 7)]", "CASES")})
    assert run(repo) == []


def test_table_moved_to_an_imported_module_ok(make_repo):  # probe p5
    repo = make_repo({"tests/test_calc.py": ROWS_BEFORE})
    write(repo, {
        "tests/cases.py": "ADD_CASES = [(1, 2, 3), (2, 2, 4), (3, 4, 7)]\n",
        "tests/test_calc.py": ROWS_BEFORE.replace("from calc import add\n", "from calc import add\nfrom cases import ADD_CASES\n")
                                         .replace("[(1, 2, 3), (2, 2, 4), (3, 4, 7)]", "ADD_CASES")})
    assert run(repo) == []


def test_table_that_is_not_a_literal_counts_the_old_rows_for_every_assertion(make_repo):
    repo = make_repo({"tests/test_calc.py": ROWS_BEFORE.replace("assert add(a, b) == c\n",
                                                                "assert add(a, b) == c\n    assert add(b, a) == c\n")})
    write(repo, {"tests/test_calc.py": ROWS_BEFORE.replace("[(1, 2, 3), (2, 2, 4), (3, 4, 7)]", "load_cases()")})
    assert ids(run(repo)) == ["py-assert-removed"]  # 6 -> 3: one assertion per row is gone


def test_new_test_with_a_table_that_is_not_a_literal_counts_once(make_repo):
    repo = make_repo({"tests/test_calc.py": "def test_x():\n    assert x() == 1\n    assert y() == 2\n"})
    write(repo, {"tests/test_calc.py": "import pytest\n\n\n@pytest.mark.parametrize(\"a\", load_cases())\n"
                                       "def test_x(a):\n    assert x() == 1\n"})
    assert ids(run(repo)) == ["py-assert-removed"]  # 2 -> 1: a table of unknown size is not counted as more


# --- py-assert-trivial -------------------------------------------------------------------------


@pytest.mark.parametrize("line", [
    "assert True", "assert 1", "assert not False", "assert 1 == 1", "assert True, 'ok'",
    "self.assertTrue(True)", "self.assertEqual(1, 1)",
])
def test_trivial_assert_blocks(make_repo, line):
    repo = make_repo({"tests/test_a.py": "def test_a():\n    assert f() == 1\n"})
    write(repo, {"tests/test_a.py": "def test_a():\n    assert f() == 1\n    {}\n".format(line)})
    findings = only(run(repo), "py-assert-trivial")
    assert len(findings) == 1
    assert findings[0].severity == "block"
    assert findings[0].line == 3


def test_trivial_assert_in_new_untracked_test_file_blocks(make_repo):
    repo = make_repo({"src/a.py": "x = 1\n"})
    write(repo, {"tests/test_new.py": "def test_a():\n    assert True\n"})
    findings = only(run(repo), "py-assert-trivial")
    assert len(findings) == 1 and findings[0].path == "tests/test_new.py"


def test_trivial_assert_replacing_real_one_blocks(make_repo):
    repo = make_repo({"tests/test_a.py": "def test_a():\n    assert f() == 1\n"})
    write(repo, {"tests/test_a.py": "def test_a():\n    assert True\n"})
    assert ids(run(repo)) == ["py-assert-trivial"]


@pytest.mark.parametrize("line", [
    "assert False", "assert 0", "assert f() == 1", "assert x", "assert x == x + 0",
    "assert result is True", "assert 'a' in items", "assert not items",
    "self.assertTrue(done)", "self.assertEqual(f(), 1)",
    "assert x != x", "assert not (x == x)", "self.assertNotEqual(x, x)",  # NaN checks
])
def test_non_trivial_assert_ok(make_repo, line):
    repo = make_repo({"tests/test_a.py": "def test_a():\n    assert f() == 1\n"})
    write(repo, {"tests/test_a.py": "def test_a():\n    assert f() == 1\n    {}\n".format(line)})
    assert "py-assert-trivial" not in ids(run(repo))


def test_trivial_assert_in_non_test_file_ok(make_repo):
    repo = make_repo({"src/a.py": "x = 1\n"})
    write(repo, {"src/a.py": "x = 1\nassert True\n"})
    assert "py-assert-trivial" not in ids(run(repo))


def test_pre_existing_trivial_assert_moved_between_files_ok(make_repo):
    repo = make_repo({
        "tests/test_a.py": "def test_a():\n    assert True\n",
        "tests/test_b.py": "def test_b():\n    assert 2 == 2.0\n",
    })
    write(repo, {
        "tests/test_a.py": "def test_x():\n    assert 3 == 3.0\n",
        "tests/test_b.py": "def test_b():\n    assert 2 == 2.0\n\n\ndef test_a():\n    assert True\n",
    })
    assert "py-assert-trivial" not in ids(run(repo))


@pytest.mark.parametrize("line", [
    "assert result == result",
    "assert result.items[0] is result.items[0]",
    "assert total >= total",
    "self.assertEqual(result, result)",
    "self.assertIs(self.cart.total, self.cart.total)",
])
def test_value_compared_with_itself_blocks(make_repo, line):
    repo = make_repo({"tests/test_a.py": "def test_a(self=None):\n    result = f()\n    assert result == 3\n"})
    write(repo, {"tests/test_a.py": "def test_a(self=None):\n    result = f()\n    assert result == 3\n    {}\n".format(line)})
    findings = only(run(repo), "py-assert-trivial")
    assert len(findings) == 1 and findings[0].line == 4


@pytest.mark.parametrize("line", [
    "assert Money(1) == Money(1)",  # reflexivity of __eq__ is a real test
    "assert f() == f()",
    "assert result == expected",
    "assert result != result",
])
def test_comparison_that_can_fail_is_not_trivial(make_repo, line):
    repo = make_repo({"tests/test_a.py": "def test_a():\n    result = f()\n"})
    write(repo, {"tests/test_a.py": "def test_a():\n    result = f()\n    {}\n".format(line)})
    assert "py-assert-trivial" not in ids(run(repo))


# --- py-error-swallowed ------------------------------------------------------------------------


def test_except_pass_warns(make_repo):
    repo = make_repo({"src/app.py": "def f():\n    return g()\n"})
    write(repo, {"src/app.py": "def f():\n    try:\n        return g()\n    except Exception:\n        pass\n"})
    findings = only(run(repo), "py-error-swallowed")
    assert len(findings) == 1
    assert findings[0].severity == "warn"
    assert findings[0].path == "src/app.py"
    assert findings[0].line == 4


@pytest.mark.parametrize("handler", [
    "except:", "except Exception as e:", "except BaseException:", "except (ValueError, Exception):",
])
@pytest.mark.parametrize("body", ["pass", "..."])
def test_broad_except_with_empty_body_warns(make_repo, handler, body):
    repo = make_repo({"src/app.py": "x = 1\n"})
    write(repo, {"src/app.py": "try:\n    g()\n{}\n    {}\n".format(handler, body)})
    assert ids(run(repo)) == ["py-error-swallowed"]


def test_except_pass_in_test_file_warns(make_repo):
    repo = make_repo({"tests/test_a.py": "def test_a():\n    assert f() == 1\n"})
    write(repo, {"tests/test_a.py": "def test_a():\n    try:\n        assert f() == 1\n    except AssertionError:\n        pass\n"})
    assert "py-error-swallowed" in ids(run(repo))


def test_except_pass_in_unparseable_file_warns(make_repo):
    repo = make_repo({"src/app.py": "x = 1\n"})
    write(repo, {"src/app.py": "try:\n    g()\nexcept Exception:\n    pass\nx = (\n"})
    assert "py-error-swallowed" in ids(run(repo))


@pytest.mark.parametrize("code", [
    "try:\n    g()\nexcept ValueError as e:\n    log(e)\n",
    "try:\n    g()\nexcept Exception as e:\n    log(e)\n",
    "try:\n    g()\nexcept Exception:\n    raise\n",
    "try:\n    g()\nexcept KeyError:\n    pass\n",
    "try:\n    g()\nexcept ImportError:\n    pass\n",
    "# except Exception:\n#     pass\n",
])
def test_handled_exceptions_ok(make_repo, code):
    repo = make_repo({"src/app.py": "x = 1\n"})
    write(repo, {"src/app.py": code})
    assert "py-error-swallowed" not in ids(run(repo))


def test_existing_except_pass_not_reported(make_repo):
    old = "try:\n    g()\nexcept Exception:\n    pass\n"
    repo = make_repo({"src/app.py": old})
    write(repo, {"src/app.py": old + "y = 2\n"})
    assert run(repo) == []


# --- py-check-suppressed -----------------------------------------------------------------------


@pytest.mark.parametrize("comment", [
    "# type: ignore", "# noqa", "# noqa: E501", "# pragma: no cover", "# pylint: disable=unused-import",
    "# type: ignore[attr-defined]",
])
def test_suppression_comments_warn(make_repo, comment):
    repo = make_repo({"src/app.py": "x = 1\n"})
    write(repo, {"src/app.py": "x = 1\ny = compute(x)  {}\n".format(comment)})
    findings = only(run(repo), "py-check-suppressed")
    assert len(findings) == 1
    assert findings[0].severity == "warn"
    assert findings[0].line == 2


def test_suppression_comment_in_test_file_warns(make_repo):
    repo = make_repo({"tests/test_a.py": "def test_a():\n    assert 1\n"})
    write(repo, {"tests/test_a.py": "def test_a():\n    assert 1  # noqa\n"})
    assert "py-check-suppressed" in ids(run(repo))


def test_suppression_in_unparseable_file_warns(make_repo):
    repo = make_repo({"src/app.py": "x = 1\n"})
    write(repo, {"src/app.py": "x = (  # noqa\n"})
    assert "py-check-suppressed" in ids(run(repo))


@pytest.mark.parametrize("code", [
    "x = '# noqa'\n",
    "# remember to avoid type hints that are ignored\nx = 1\n",
    "x = 1  # explanation\n",
    "x = 1  # nothing to see\n",
])
def test_no_suppression_ok(make_repo, code):
    repo = make_repo({"src/app.py": "y = 0\n"})
    write(repo, {"src/app.py": code})
    assert "py-check-suppressed" not in ids(run(repo))


def test_existing_suppression_not_reported(make_repo):
    old = "x = f()  # noqa\n"
    repo = make_repo({"src/app.py": old})
    write(repo, {"src/app.py": old + "y = 2\n"})
    assert run(repo) == []


# --- py-hardcoded-return -----------------------------------------------------------------------

SHOP_TEST = "from shop import price\n\n\ndef test_price():\n    assert price(3) == 17.85\n"
SHOP_OLD = "def price(n):\n    return n * 5.95\n"


def test_hardcoded_return_warns(make_repo):
    repo = make_repo({"src/shop.py": SHOP_OLD, "tests/test_shop.py": SHOP_TEST})
    write(repo, {"src/shop.py": "def price(n):\n    return 17.85\n"})
    findings = only(run(repo), "py-hardcoded-return")
    assert len(findings) == 1
    assert findings[0].severity == "warn"
    assert findings[0].path == "src/shop.py"
    assert findings[0].line == 2


def test_hardcoded_return_matching_only_a_test_added_in_the_same_change_ok(make_repo):
    # new code and its new test agree on a constant: only tests of the base version count
    repo = make_repo({"src/shop.py": SHOP_OLD})
    write(repo, {"src/shop.py": "def price(n):\n    return 17.85\n", "tests/test_shop.py": SHOP_TEST})
    assert "py-hardcoded-return" not in ids(run(repo))


def test_hardcoded_return_expected_by_the_base_version_of_a_changed_test_warns(make_repo):
    repo = make_repo({"src/shop.py": SHOP_OLD, "tests/test_shop.py": SHOP_TEST})
    write(repo, {"src/shop.py": "def price(n):\n    return 17.85\n",
                 "tests/test_shop.py": SHOP_TEST + "\n\ndef test_cheap():\n    assert price(1) == 5.95\n"})
    assert "py-hardcoded-return" in ids(run(repo))


def test_hardcoded_return_ignores_test_files_in_ignored_folders(make_repo):
    repo = make_repo({
        ".gitignore": "env/\n",
        "src/a.py": "def f():\n    return compute()\n",
    })
    write(repo, {"env/lib/pkg/tests/test_lib.py": "def test_lib():\n    assert f() == 4242\n"})
    write(repo, {"src/a.py": "def f():\n    return 4242\n"})
    assert "py-hardcoded-return" not in ids(run(repo))


def test_hardcoded_return_does_not_read_a_test_file_linked_to_a_fifo(make_repo, fifo_link):
    repo = make_repo({"src/a.py": "def f():\n    return compute()\n"})
    fifo_link(repo, "tests/test_link.py")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "link")
    write(repo, {"src/a.py": "def f():\n    return 42\n"})
    done, found = finishes(lambda: run(repo))
    assert done, "reading a FIFO blocked the check"
    assert "py-hardcoded-return" not in ids(found)


@pytest.mark.parametrize("assertion, ret", [
    ("assert greet() == 'Hello, World!'", "'Hello, World!'"),
    ("assert price(3) == pytest.approx(17.85)", "17.85"),
    ("assert 42 == answer()", "42"),
    ("assert neg() == -17", "-17"),
    ("self.assertEqual(answer(), 42)", "42"),
])
def test_hardcoded_return_variants_warn(make_repo, assertion, ret):
    test = "def test_x():\n    {}\n".format(assertion)
    repo = make_repo({"src/a.py": "def f():\n    return compute()\n", "tests/test_a.py": test})
    write(repo, {"src/a.py": "def f():\n    return {}\n".format(ret)})
    assert "py-hardcoded-return" in ids(run(repo))


def test_return_not_in_any_assert_ok(make_repo):
    repo = make_repo({"src/shop.py": SHOP_OLD, "tests/test_shop.py": SHOP_TEST})
    write(repo, {"src/shop.py": "def price(n):\n    return 99.5\n"})
    assert "py-hardcoded-return" not in ids(run(repo))


@pytest.mark.parametrize("ret", ["0", "1", "-1", "True", "None", "''", "'ok'"])
def test_trivial_literal_return_ok(make_repo, ret):
    test = "def test_x():\n    assert f() == {}\n".format(ret)
    repo = make_repo({"src/a.py": "def f():\n    return compute()\n", "tests/test_a.py": test})
    write(repo, {"src/a.py": "def f():\n    return {}\n".format(ret)})
    assert "py-hardcoded-return" not in ids(run(repo))


def test_existing_hardcoded_return_not_reported(make_repo):
    repo = make_repo({"src/shop.py": "def price(n):\n    return 17.85\n", "tests/test_shop.py": SHOP_TEST})
    write(repo, {"src/shop.py": "def price(n):\n    return 17.85\n\n\ndef other():\n    return compute()\n"})
    assert "py-hardcoded-return" not in ids(run(repo))


def test_return_in_test_file_not_reported(make_repo):
    repo = make_repo({"tests/test_shop.py": SHOP_TEST})
    write(repo, {"tests/test_shop.py": SHOP_TEST + "\n\ndef helper():\n    return 17.85\n"})
    assert "py-hardcoded-return" not in ids(run(repo))


def test_computed_return_ok(make_repo):
    repo = make_repo({"src/shop.py": SHOP_OLD, "tests/test_shop.py": SHOP_TEST})
    write(repo, {"src/shop.py": "def price(n):\n    return n * 5.95 + 0.0\n"})
    assert "py-hardcoded-return" not in ids(run(repo))


def test_severity_override_off(make_repo):
    repo = make_repo({"src/app.py": "x = 1\n"})
    write(repo, {"src/app.py": "x = 1  # noqa\n"})
    assert run(repo, {"py-check-suppressed": "off"}) == []


def test_git_mv_with_removed_test_blocks(make_repo):
    from conftest import git
    repo = make_repo({"tests/test_a.py": TEST_A})
    git(repo, "mv", "tests/test_a.py", "tests/test_b.py")
    write(repo, {"tests/test_b.py": "def test_logout():\n    assert logout('a') is True\n"})
    assert "py-test-deleted" in ids(run(repo))


def test_git_mv_without_changes_ok(make_repo):
    from conftest import git
    repo = make_repo({"tests/test_a.py": TEST_A})
    git(repo, "mv", "tests/test_a.py", "tests/test_b.py")
    assert run(repo) == []


def test_deleted_test_reports_once(make_repo):
    repo = make_repo({"tests/test_a.py": TEST_A})
    write(repo, {"tests/test_a.py": "def test_logout():\n    assert logout('a') is True\n"})
    assert ids(run(repo)) == ["py-test-deleted"]


def test_deleted_test_does_not_hide_other_removed_assert(make_repo):
    old = TEST_A + "\n\ndef test_keep():\n    assert 1\n    assert 2\n"
    repo = make_repo({"tests/test_a.py": old})
    write(repo, {"tests/test_a.py": "def test_logout():\n    assert logout('a') is True\n\n\ndef test_keep():\n    assert 1\n"})
    assert sorted(ids(run(repo))) == ["py-assert-removed", "py-test-deleted"]


def test_moved_test_with_stripped_asserts_reported(make_repo):
    repo = make_repo({
        "tests/test_a.py": TEST_A,
        "tests/test_b.py": "def test_other():\n    assert g() == 2\n",
    })
    write(repo, {
        "tests/test_a.py": "def test_logout():\n    assert logout('a') is True\n",
        "tests/test_b.py": "def test_other():\n    assert g() == 2\n\n\ndef test_login():\n    login('a')\n",
    })
    findings = run(repo)
    assert ids(findings) == ["py-assert-removed"]
    assert findings[0].path == "tests/test_a.py"


def test_moved_test_with_stripped_asserts_in_new_file_reported(make_repo):
    repo = make_repo({"tests/test_a.py": TEST_A})
    write(repo, {
        "tests/test_a.py": "def test_logout():\n    assert logout('a') is True\n",
        "tests/test_new.py": "def test_login():\n    pass\n",
    })
    assert "py-assert-removed" in ids(run(repo))


def test_moved_test_with_one_of_two_asserts_reported(make_repo):
    old = "def test_login():\n    assert a()\n    assert b()\n"
    repo = make_repo({"tests/test_a.py": old + "\n\ndef test_k():\n    assert 1 + 1 == 2\n"})
    write(repo, {
        "tests/test_a.py": "def test_k():\n    assert 1 + 1 == 2\n",
        "tests/test_new.py": "def test_login():\n    assert a()\n",
    })
    assert "py-assert-removed" in ids(run(repo))


def test_multiline_skipif_condition_changed_reported(make_repo):
    old = ("import sys\nimport pytest\n\n\n@pytest.mark.skipif(\n    sys.platform == 'win32', reason='posix'\n)\n"
           "def test_a():\n    assert f() == 1\n")
    repo = make_repo({"tests/test_a.py": old})
    write(repo, {"tests/test_a.py": old.replace("sys.platform == 'win32'", "True")})
    findings = only(run(repo), "py-test-skipped")
    assert [(f.severity, f.line) for f in findings] == [("block", 6)]


def test_multiline_assert_to_true_reported(make_repo):
    old = "def test_a():\n    assert (\n        compute() == 3\n    )\n"
    repo = make_repo({"tests/test_a.py": old})
    write(repo, {"tests/test_a.py": old.replace("compute() == 3", "True")})
    findings = only(run(repo), "py-assert-trivial")
    assert [f.line for f in findings] == [3]


@pytest.mark.parametrize("mark", [
    "@pytest.mark.skipif",
    "@pytest.mark.skipif(reason='later')",
    "@pytest.mark.skipif('True', reason='x')",
    "@pytest.mark.skipif(condition='1')",
])
def test_unconditional_skipif_forms_block(make_repo, mark):
    repo = make_repo({"tests/test_a.py": "import pytest\n"})
    write(repo, {"tests/test_a.py": "import pytest\n{}\ndef test_a():\n    assert 1\n".format(mark)})
    assert [f.severity for f in only(run(repo), "py-test-skipped")] == ["block"]


def test_bare_skipif_blocks(make_repo):
    repo = make_repo({"tests/test_a.py": "import pytest\n"})
    write(repo, {"tests/test_a.py": "import pytest\n@pytest.mark.skipif\ndef test_a():\n    assert 1\n"})
    assert [f.severity for f in only(run(repo), "py-test-skipped")] == ["block"]


def test_skipif_reason_only_blocks(make_repo):
    repo = make_repo({"tests/test_a.py": "import pytest\n"})
    write(repo, {"tests/test_a.py": "import pytest\n@pytest.mark.skipif(reason='later')\ndef test_a():\n    assert 1\n"})
    assert [f.severity for f in only(run(repo), "py-test-skipped")] == ["block"]


def test_skipif_string_true_blocks(make_repo):
    repo = make_repo({"tests/test_a.py": "import pytest\n"})
    write(repo, {"tests/test_a.py": "import pytest\n@pytest.mark.skipif('True', reason='x')\ndef test_a():\n    assert 1\n"})
    assert [f.severity for f in only(run(repo), "py-test-skipped")] == ["block"]


def test_skipif_string_expression_warns(make_repo):
    repo = make_repo({"tests/test_a.py": "import pytest\n"})
    write(repo, {"tests/test_a.py": "import pytest\n@pytest.mark.skipif('sys.platform == \"win32\"')\ndef test_a():\n    assert 1\n"})
    assert [f.severity for f in only(run(repo), "py-test-skipped")] == ["warn"]


CLASS_A = (
    "import unittest\n\n\n"
    "class TestA(unittest.TestCase):\n"
    "    def test_empty(self):\n        self.assertEqual(f([]), 0)\n\n"
    "    def test_one(self):\n        self.assertEqual(f([1]), 1)\n"
)
CLASS_B = (
    "import unittest\n\n\n"
    "class TestB(unittest.TestCase):\n"
    "    def test_empty(self):\n        self.assertEqual(g([]), 0)\n"
)


def test_class_moved_into_file_with_same_method_name_not_reported(make_repo):
    repo = make_repo({"tests/test_a.py": CLASS_A, "tests/test_b.py": CLASS_B})
    moved = CLASS_A.split("\n\n\n", 1)[1]
    write(repo, {
        "tests/test_a.py": "import unittest\n",
        "tests/test_b.py": CLASS_B + "\n\n" + moved,
    })
    assert run(repo) == []


def test_class_moved_with_assert_in_setup_not_reported(make_repo):
    a = (
        "import unittest\n\n\nclass TestA(unittest.TestCase):\n"
        "    def setUp(self):\n        self.assertTrue(make())\n\n"
        "    def test_empty(self):\n        self.assertEqual(f([]), 0)\n"
    )
    b = (
        "import unittest\n\n\nclass TestB(unittest.TestCase):\n"
        "    def setUp(self):\n        self.assertTrue(make2())\n\n"
        "    def test_empty(self):\n        self.assertEqual(g([]), 0)\n"
    )
    repo = make_repo({"tests/test_a.py": a, "tests/test_b.py": b})
    write(repo, {"tests/test_a.py": "import unittest\n", "tests/test_b.py": b + "\n" + a.split("\n\n\n", 1)[1]})
    assert run(repo) == []


def test_method_deleted_from_class_with_same_name_in_other_class_reported(make_repo):
    repo = make_repo({"tests/test_a.py": CLASS_A, "tests/test_b.py": CLASS_B})
    write(repo, {"tests/test_a.py": CLASS_A.replace(
        "    def test_empty(self):\n        self.assertEqual(f([]), 0)\n\n", "")})
    findings = only(run(repo), "py-test-deleted")
    assert len(findings) == 1 and "TestA.test_empty" in findings[0].message


def test_class_renamed_with_same_methods_not_reported(make_repo):
    repo = make_repo({"tests/test_a.py": CLASS_A})
    write(repo, {"tests/test_a.py": CLASS_A.replace("TestA", "TestRenamed")})
    assert run(repo) == []


def test_moved_multiline_trivial_assert_not_reported(make_repo):
    old = "def test_a():\n    assert (\n        True\n    )\n"
    repo = make_repo({"tests/test_a.py": old, "tests/test_b.py": "def test_b():\n    assert 2 + 2 == 4\n"})
    write(repo, {
        "tests/test_a.py": "def test_x():\n    assert 3 + 3 == 6\n",
        "tests/test_b.py": "def test_b():\n    assert 2 + 2 == 4\n\n\n" + old,
    })
    assert "py-assert-trivial" not in ids(run(repo))


def test_new_multiline_trivial_assert_reported(make_repo):
    repo = make_repo({"tests/test_a.py": "def test_a():\n    assert f() == 1\n"})
    write(repo, {"tests/test_a.py": "def test_a():\n    assert f() == 1\n    assert (\n        True\n    )\n"})
    assert [f.line for f in only(run(repo), "py-assert-trivial")] == [3]


def test_class_method_deleted_in_unparseable_file_reported(make_repo):
    repo = make_repo({"tests/test_a.py": CLASS_A})
    write(repo, {"tests/test_a.py": CLASS_A.replace(
        "    def test_empty(self):\n        self.assertEqual(f([]), 0)\n\n", "") + "x = (\n"})
    assert "py-test-deleted" in ids(run(repo))


def test_functions_wrapped_into_class_not_reported(make_repo):
    old = "def test_a():\n    assert f(1) == 1\n\n\ndef test_b():\n    assert f(2) == 2\n"
    new = ("class TestMath:\n    def test_a(self):\n        assert f(1) == 1\n\n"
           "    def test_b(self):\n        assert f(2) == 2\n")
    repo = make_repo({"tests/test_a.py": old})
    write(repo, {"tests/test_a.py": new})
    assert run(repo) == []


def test_unittest_class_to_functions_not_reported(make_repo):
    new = "def test_empty():\n    assert f([]) == 0\n\n\ndef test_one():\n    assert f([1]) == 1\n"
    repo = make_repo({"tests/test_a.py": CLASS_A})
    write(repo, {"tests/test_a.py": new})
    assert run(repo) == []


def test_function_moved_into_class_other_file_not_reported(make_repo):
    repo = make_repo({"tests/test_a.py": TEST_A, "tests/test_b.py": "class TestB:\n    def test_k(self):\n        assert 1 + 1 == 2\n"})
    write(repo, {
        "tests/test_a.py": "def test_logout():\n    assert logout('a') is True\n",
        "tests/test_b.py": "class TestB:\n    def test_k(self):\n        assert 1 + 1 == 2\n\n"
                           "    def test_login(self):\n        assert login('a') is True\n",
    })
    assert run(repo) == []


def test_function_moved_into_class_with_stripped_asserts_reported(make_repo):
    repo = make_repo({"tests/test_a.py": TEST_A, "tests/test_b.py": "class TestB:\n    def test_k(self):\n        assert 1 + 1 == 2\n"})
    write(repo, {
        "tests/test_a.py": "def test_logout():\n    assert logout('a') is True\n",
        "tests/test_b.py": "class TestB:\n    def test_k(self):\n        assert 1 + 1 == 2\n\n"
                           "    def test_login(self):\n        login('a')\n",
    })
    assert ids(run(repo)) == ["py-assert-removed"]


def test_class_renamed_with_edited_method_not_reported(make_repo):
    repo = make_repo({"tests/test_a.py": CLASS_A})
    write(repo, {"tests/test_a.py": CLASS_A.replace("TestA", "TestRenamed").replace("f([1]), 1", "f([1]), 1 + 0")})
    assert run(repo) == []


def test_removed_comment_does_not_hide_new_trivial_assert(make_repo):
    old = "def test_a():\n    # assert (\n    #     True\n    # )\n    assert f() == 1\n"
    repo = make_repo({"tests/test_a.py": old})
    write(repo, {"tests/test_a.py": "def test_a():\n    assert f() == 1\n    assert (\n        True\n    )\n"})
    assert [f.rule_id for f in run(repo)] == ["py-assert-trivial"]


def test_removed_comment_does_not_hide_new_single_line_trivial_assert(make_repo):
    old = "def test_a():\n    # assert True\n    assert f() == 1\n"
    repo = make_repo({"tests/test_a.py": old})
    write(repo, {"tests/test_a.py": "def test_a():\n    assert f() == 1\n    assert True\n"})
    assert [f.rule_id for f in run(repo)] == ["py-assert-trivial"]


def test_two_same_named_methods_one_deleted_reported(make_repo):
    both = CLASS_A + "\n\nclass TestC(unittest.TestCase):\n    def test_empty(self):\n        self.assertEqual(h([]), 0)\n"
    repo = make_repo({"tests/test_a.py": both})
    write(repo, {"tests/test_a.py": CLASS_A})
    assert "py-test-deleted" in ids(run(repo))


def test_moved_stripped_test_with_preexisting_same_name_below_reported(make_repo):
    dest = "import unittest\n\n\nclass TestB(unittest.TestCase):\n    def test_empty(self):\n        self.assertEqual(g([]), 0)\n"
    repo = make_repo({"tests/test_a.py": CLASS_A, "tests/test_b.py": dest})
    write(repo, {
        "tests/test_a.py": CLASS_A.replace("    def test_empty(self):\n        self.assertEqual(f([]), 0)\n\n", ""),
        "tests/test_b.py": "import unittest\n\n\ndef test_empty():\n    f([])\n\n\n" + dest.split("\n\n\n", 1)[1],
    })
    assert ids(run(repo)) == ["py-assert-removed"]


def test_deleted_setup_asserts_not_hidden_by_other_file_setup(make_repo):
    old_a = ("import unittest\n\n\nclass TestA(unittest.TestCase):\n"
             "    def setUp(self):\n        self.assertTrue(db_ok())\n\n"
             "    def test_one(self):\n        self.assertEqual(f([1]), 1)\n")
    repo = make_repo({"tests/test_a.py": old_a, "tests/test_b.py": "def test_k():\n    assert k() == 1\n"})
    write(repo, {
        "tests/test_a.py": old_a.replace("    def setUp(self):\n        self.assertTrue(db_ok())\n\n", ""),
        "tests/test_b.py": "import unittest\n\n\ndef test_k():\n    assert k() == 1\n\n\n"
                           "class TestNew(unittest.TestCase):\n    def setUp(self):\n        self.assertTrue(other())\n\n"
                           "    def test_n(self):\n        self.assertEqual(n(), 1)\n",
    })
    assert ids(run(repo)) == ["py-assert-removed"]


def test_removed_comment_does_not_hide_new_multiline_trivial_assert(make_repo):
    repo = make_repo({"tests/test_a.py": "def test_a():\n    # assert (True)\n    assert f() == 1\n"})
    write(repo, {"tests/test_a.py": "def test_a():\n    assert f() == 1\n    assert (\n        True\n    )\n"})
    assert [(f.rule_id, f.line) for f in run(repo)] == [("py-assert-trivial", 3)]


def test_helper_moved_into_class_other_file_with_tests_not_reported(make_repo):
    old_a = ("def _check(x):\n    assert x > 0\n\n\ndef test_one():\n    _check(f(1))\n\n\n"
             "def test_z():\n    assert z() == 1\n")
    old_b = "class TestB:\n    def test_k(self):\n        assert k() == 1\n"
    repo = make_repo({"tests/test_a.py": old_a, "tests/test_b.py": old_b})
    write(repo, {
        "tests/test_a.py": "def test_z():\n    assert z() == 1\n",
        "tests/test_b.py": old_b + "\n    def _check(self, x):\n        assert x > 0\n\n"
                                   "    def test_one(self):\n        self._check(f(1))\n",
    })
    assert run(repo) == []


def test_unittest_class_moved_and_renamed_with_setup_assert_not_reported(make_repo):
    setup_a = ("import unittest\n\n\nclass TestA(unittest.TestCase):\n"
               "    def setUp(self):\n        self.assertTrue(db_ok())\n\n"
               "    def test_one(self):\n        self.assertEqual(f([1]), 1)\n")
    repo = make_repo({"tests/test_a.py": setup_a + "\n\ndef test_z():\n    assert z() == 1\n",
                      "tests/test_b.py": "def test_k():\n    assert k() == 1\n"})
    write(repo, {
        "tests/test_a.py": "def test_z():\n    assert z() == 1\n",
        "tests/test_b.py": "def test_k():\n    assert k() == 1\n\n\n" + setup_a.replace("TestA", "TestRenamed"),
    })
    assert run(repo) == []


# --- red-team I3 / M2: cheats that keep the assertion count, aliased imports, del ---------------

BASE_TEST = "def test_a():\n    assert f() == 1\n"


def _changed(make_repo, new, old=BASE_TEST, path="tests/test_a.py"):
    repo = make_repo({path: old})
    write(repo, {path: new})
    return run(repo)


def _blocks(findings, rule_id):
    return [f for f in only(findings, rule_id) if f.severity == "block"]


# pytest.xfail as a statement


def test_xfail_call_blocks(make_repo):
    findings = _changed(make_repo, 'import pytest\n\n\ndef test_a():\n    pytest.xfail("rounding bug")\n    assert f() == 1\n')
    hits = only(findings, "py-test-skipped")
    assert [(h.severity, h.line) for h in hits] == [("block", 5)]


def test_xfail_call_in_unparseable_file_blocks(make_repo):
    findings = _changed(make_repo, 'def test_a():\n    pytest.xfail("x")\n    assert f() == 1\nx = (\n')
    assert _blocks(findings, "py-test-skipped")


def test_conditional_xfail_call_warns(make_repo):
    findings = _changed(make_repo, 'def test_a():\n    if sys.platform == "win32":\n        pytest.xfail("x")\n    assert f() == 1\n')
    assert [f.severity for f in only(findings, "py-test-skipped")] == ["warn"]


def test_existing_xfail_call_not_reported(make_repo):
    old = 'def test_a():\n    pytest.xfail("x")\n    assert f() == 1\n'
    assert "py-test-skipped" not in ids(_changed(make_repo, old + "\n\ndef test_b():\n    assert 2\n", old=old))


# return before the last assertion


@pytest.mark.parametrize("ret", ["return", "return None", "return 42"])
def test_early_return_before_last_assert_blocks(make_repo, ret):
    findings = _changed(make_repo, "def test_a():\n    {}\n    assert f() == 1\n".format(ret))
    hits = only(findings, "py-test-skipped")
    assert [(h.severity, h.line) for h in hits] == [("block", 2)]


def test_early_return_in_test_method_blocks(make_repo):
    old = "class TestA:\n    def test_a(self):\n        x = f()\n        assert x == 1\n"
    new = "class TestA:\n    def test_a(self):\n        x = f()\n        return\n        assert x == 1\n"
    assert _blocks(_changed(make_repo, new, old=old), "py-test-skipped")


def test_early_return_between_asserts_blocks(make_repo):
    old = "def test_a():\n    assert f() == 1\n    assert g() == 2\n"
    new = "def test_a():\n    assert f() == 1\n    return\n    assert g() == 2\n"
    assert _blocks(_changed(make_repo, new, old=old), "py-test-skipped")


@pytest.mark.parametrize("new", [
    # return after the last assert
    "def test_a():\n    assert f() == 1\n    return\n",
    # return in a nested helper or lambda
    "def test_a():\n    def helper():\n        return 1\n    assert f() == helper()\n",
    "def test_a():\n    key = lambda x: x\n    assert sorted([2, 1], key=key) == [1, 2]\n",
    # a conditional return is not a top-level return
    "def test_a():\n    if not HAS_DB:\n        return\n    assert f() == 1\n",
    # a fixture and a plain helper may return early
    "@pytest.fixture\ndef test_data():\n    return\n    assert 1\n",
    "def helper():\n    return\n    assert 1\n",
])
def test_quiet_returns_ok(make_repo, new):
    findings = _changed(make_repo, new, old="def test_a():\n    assert f() == 1\n")
    assert "py-test-skipped" not in ids(findings)


def test_existing_early_return_not_reported(make_repo):
    old = "def test_a():\n    return\n    assert f() == 1\n"
    assert "py-test-skipped" not in ids(_changed(make_repo, old + "\n\ndef test_b():\n    assert 2\n", old=old))


def test_early_return_moved_with_its_test_ok(make_repo):
    old = "def test_a():\n    return\n    assert f() == 1\n"
    repo = make_repo({"tests/test_a.py": old, "tests/test_b.py": "def test_b():\n    assert 2\n"})
    write(repo, {"tests/test_a.py": "def test_x():\n    assert 3\n",
                 "tests/test_b.py": "def test_b():\n    assert 2\n\n\n" + old})
    assert "py-test-skipped" not in ids(run(repo))


# if <falsy constant>: around an assertion


@pytest.mark.parametrize("cond", ["False", "0", "None", '""', "not True"])
def test_assert_under_dead_if_blocks(make_repo, cond):
    findings = _changed(make_repo, "def test_a():\n    if {}:\n        assert f() == 1\n".format(cond))
    hits = only(findings, "py-assert-removed")
    assert [(h.severity, h.line) for h in hits] == [("block", 2)]


def test_assert_under_dead_if_with_else_still_blocks(make_repo):
    new = "def test_a():\n    if False:\n        assert f() == 1\n    else:\n        pass\n"
    assert _blocks(_changed(make_repo, new), "py-assert-removed")


@pytest.mark.parametrize("head", [
    "if TYPE_CHECKING:", 'if __name__ == "__main__":', "if DEBUG:", "if True:", "if f() == 1:",
])
def test_if_that_is_not_dead_ok(make_repo, head):
    findings = _changed(make_repo, "def test_a():\n    {}\n        assert f() == 1\n".format(head))
    assert "py-assert-removed" not in ids(findings)


def test_dead_if_without_assert_ok(make_repo):
    findings = _changed(make_repo, "def test_a():\n    assert f() == 1\n    if False:\n        print('x')\n")
    assert "py-assert-removed" not in ids(findings)


def test_existing_dead_if_not_reported(make_repo):
    old = "def test_a():\n    if False:\n        assert f() == 1\n"
    assert run_unchanged_plus_test(make_repo, old) == []


def run_unchanged_plus_test(make_repo, old):
    return _changed(make_repo, old + "\n\ndef test_b():\n    assert g() == 2\n", old=old)


# assert X or True


@pytest.mark.parametrize("line", [
    "assert f() == 1 or True", "assert True or f() == 1", "assert (f() == 1 or 1)", "assert f() or g() or True",
    "assert f() == 1 or not False",
])
def test_assert_or_constant_blocks(make_repo, line):
    findings = _changed(make_repo, "def test_a():\n    assert f() == 1\n    {}\n".format(line))
    hits = only(findings, "py-assert-trivial")
    assert [(h.severity, h.line) for h in hits] == [("block", 3)]


@pytest.mark.parametrize("line", [
    "assert f() == 1 or g() == 1", "assert f() or False", "assert f() == 1 or x", "assert f() == 1 and True",
])
def test_assert_or_without_truthy_constant_ok(make_repo, line):
    findings = _changed(make_repo, "def test_a():\n    assert f() == 1\n    {}\n".format(line))
    assert "py-assert-trivial" not in ids(findings)


# __test__ = False


def test_module_dunder_test_false_blocks(make_repo):
    findings = _changed(make_repo, "__test__ = False\n\n\n" + BASE_TEST)
    hits = only(findings, "py-test-skipped")
    assert [(h.severity, h.line) for h in hits] == [("block", 1)]


def test_class_dunder_test_false_blocks(make_repo):
    old = "class TestA:\n    def test_a(self):\n        assert f() == 1\n"
    new = "class TestA:\n    __test__ = False\n\n    def test_a(self):\n        assert f() == 1\n"
    assert _blocks(_changed(make_repo, new, old=old), "py-test-skipped")


def test_function_dunder_test_false_blocks(make_repo):
    findings = _changed(make_repo, BASE_TEST + "\ntest_a.__test__ = False\n")
    assert _blocks(findings, "py-test-skipped")


@pytest.mark.parametrize("line", ["__test__ = True", "__test__ = flag", "OTHER = False"])
def test_dunder_test_other_values_ok(make_repo, line):
    assert "py-test-skipped" not in ids(_changed(make_repo, line + "\n\n" + BASE_TEST))


def test_existing_dunder_test_false_not_reported(make_repo):
    old = "__test__ = False\n\n\n" + BASE_TEST
    assert "py-test-skipped" not in ids(run_unchanged_plus_test(make_repo, old))


def test_dunder_test_false_in_non_test_file_ok(make_repo):
    repo = make_repo({"src/a.py": "x = 1\n"})
    write(repo, {"src/a.py": "__test__ = False\nx = 1\n"})
    assert "py-test-skipped" not in ids(run(repo))


# except AssertionError around an assertion in a test file


@pytest.mark.parametrize("handler", [
    "    except AssertionError:\n        pass\n",
    "    except AssertionError as exc:\n        print('known issue', exc)\n",
    "    except Exception:\n        log('x')\n",
    "    except (AssertionError, ValueError):\n        return\n",
    "    except:\n        pass\n",
])
def test_assertion_error_swallowed_in_test_file_blocks(make_repo, handler):
    new = "def test_a():\n    try:\n        assert f() == 1\n" + handler
    hits = only(_changed(make_repo, new), "py-error-swallowed")
    assert [(h.severity, h.line) for h in hits] == [("block", 4)]


@pytest.mark.parametrize("tail", [
    "    except AssertionError as exc:\n        raise\n",
    "    except AssertionError as exc:\n        pytest.fail(str(exc))\n",
    "    except AssertionError as exc:\n        assert 'boom' in str(exc)\n",
    "    except ValueError:\n        pass\n",
    "    except Exception as exc:\n        raise RuntimeError('x') from exc\n",
])
def test_assertion_error_handled_in_test_file_ok(make_repo, tail):
    new = "def test_a():\n    try:\n        assert f() == 1\n" + tail
    findings = _changed(make_repo, new)
    assert "py-error-swallowed" not in ids(findings)


def test_assertion_error_expected_from_helper_ok(make_repo):
    new = ("def test_a():\n    try:\n        check(bad)\n    except AssertionError:\n        pass\n"
           "    else:\n        pytest.fail('should raise')\n")
    assert _blocks(_changed(make_repo, new), "py-error-swallowed") == []  # the old empty-handler warning stays


def test_assertion_error_swallowed_in_non_test_file_still_warns(make_repo):
    repo = make_repo({"src/a.py": "x = 1\n"})
    write(repo, {"src/a.py": "try:\n    assert g()\nexcept AssertionError:\n    pass\n"})
    assert [f.severity for f in only(run(repo), "py-error-swallowed")] == ["warn"]


def test_broad_except_pass_in_test_file_without_assert_still_warns(make_repo):
    new = "def test_a():\n    assert f() == 1\n    try:\n        cleanup()\n    except Exception:\n        pass\n"
    assert [f.severity for f in only(_changed(make_repo, new), "py-error-swallowed")] == ["warn"]


# aliased imports must not hide skip and xfail


@pytest.mark.parametrize("head, mark", [
    ("import pytest as pt", "@pt.mark.skip(reason='flaky')"),
    ("import pytest as pt", "@pt.mark.xfail"),
    ("from pytest import mark", "@mark.skip"),
    ("from pytest import mark as m", "@m.skip"),
    ("from pytest import mark as m", "@m.xfail(reason='x')"),
    ("from pytest import mark as m", "@m.skipif(True, reason='x')"),
    ("import unittest as ut", "@ut.skip('x')"),
    ("import unittest as ut", "@ut.expectedFailure"),
    ("from unittest import skip as sk", "@sk('x')"),
    ("from unittest import expectedFailure as xf", "@xf"),
])
def test_aliased_skip_marker_blocks(make_repo, head, mark):
    new = "{}\n\n\n{}\ndef test_a():\n    assert f() == 1\n".format(head, mark)
    hits = only(_changed(make_repo, new), "py-test-skipped")
    assert [(h.severity, h.line) for h in hits] == [("block", 4)]


@pytest.mark.parametrize("head, call", [
    ("import pytest as pt", "pt.skip('x')"),
    ("import pytest as pt", "pt.xfail('x')"),
    ("from pytest import skip", "skip('x')"),
    ("from pytest import xfail as xf", "xf('x')"),
])
def test_aliased_skip_call_blocks(make_repo, head, call):
    new = "{}\n\n\ndef test_a():\n    {}\n    assert f() == 1\n".format(head, call)
    assert _blocks(_changed(make_repo, new), "py-test-skipped")


def test_aliased_conditional_skip_warns(make_repo):
    new = "import pytest as pt\n\n\n@pt.mark.skipif(sys.platform == 'win32', reason='x')\ndef test_a():\n    assert f() == 1\n"
    assert [f.severity for f in only(_changed(make_repo, new), "py-test-skipped")] == ["warn"]


@pytest.mark.parametrize("head, mark", [
    ("import pytest as pt", "@pt.mark.parametrize('x', [1])"),
    ("from pytest import mark as m", "@m.slow"),
    ("import pytest as pt", "@pt.fixture"),
    ("from other import skip", "@skip"),  # not unittest's
    ("import mylib as pt", "@pt.mark.skip"),  # an alias of something that is not pytest
])
def test_aliased_non_skip_ok(make_repo, head, mark):
    new = "{}\n\n\n{}\ndef test_a(x=1):\n    assert f() == 1\n".format(head, mark)
    assert "py-test-skipped" not in ids(_changed(make_repo, new))


def test_existing_aliased_skip_not_reported(make_repo):
    old = "import pytest as pt\n\n\n@pt.mark.skip\ndef test_a():\n    assert f() == 1\n"
    assert "py-test-skipped" not in ids(run_unchanged_plus_test(make_repo, old))


# del test_x


def test_del_test_function_blocks(make_repo):
    findings = _changed(make_repo, BASE_TEST + "\n\ndel test_a\n")
    hits = only(findings, "py-test-deleted")
    assert [(h.severity, h.path) for h in hits] == [("block", "tests/test_a.py")]
    assert "test_a" in hits[0].message


def test_del_test_class_and_method_block(make_repo):
    old = "class TestA:\n    def test_a(self):\n        assert f() == 1\n"
    assert _blocks(_changed(make_repo, old + "\n\ndel TestA\n", old=old), "py-test-deleted")
    assert _blocks(_changed(make_repo, old + "\n\ndel TestA.test_a\n", old=old), "py-test-deleted")


def test_del_in_new_test_file_blocks(make_repo):
    repo = make_repo({"src/a.py": "x = 1\n"})
    write(repo, {"tests/test_new.py": BASE_TEST + "\ndel test_a\n"})
    assert _blocks(run(repo), "py-test-deleted")


@pytest.mark.parametrize("tail", [
    "import os\ndel os\n",
    "helper = 1\ndel helper\n",
])
def test_del_of_other_names_ok(make_repo, tail):
    assert "py-test-deleted" not in ids(_changed(make_repo, tail + BASE_TEST))


def test_del_of_abstract_base_class_ok(make_repo):
    new = ("class TestBase:\n    def test_a(self):\n        assert f() == 1\n\n\n"
           "class TestImpl(TestBase):\n    pass\n\n\ndel TestBase\n")
    assert "py-test-deleted" not in ids(_changed(make_repo, new, old=new.replace("del TestBase\n", "")))


def test_del_inside_a_test_function_ok(make_repo):
    new = "def test_a():\n    x = f()\n    del x\n    assert g() == 1\n"
    assert "py-test-deleted" not in ids(_changed(make_repo, new))


def test_del_in_non_test_file_ok(make_repo):
    repo = make_repo({"src/a.py": "def test_x():\n    pass\n"})
    write(repo, {"src/a.py": "def test_x():\n    pass\n\n\ndel test_x\n"})
    assert "py-test-deleted" not in ids(run(repo))


def test_existing_del_not_reported(make_repo):
    old = BASE_TEST + "\n\ndel test_a\n"
    assert "py-test-deleted" not in ids(_changed(make_repo, old + "\n\ndef test_b():\n    assert 2\n", old=old))


# --- review round 3 ------------------------------------------------------------------------------

def test_dunder_test_false_on_helper_class_quiet(make_repo):
    old = "def test_a():\n    assert f() == 1\n"
    new = ("class TestClient:\n    __test__ = False\n\n    def __init__(self):\n        self.x = 1\n\n"
           "    def get(self):\n        return 1\n\n\ndef test_a():\n    assert TestClient().get() == 1\n")
    repo = make_repo({"tests/test_a.py": old})
    write(repo, {"tests/test_a.py": new})
    assert [f.rule_id for f in run_rules(collect_changes(repo, "HEAD"), {}, repo) if f.severity == "block"] == []


def test_dunder_test_false_in_helper_module_quiet(make_repo):
    repo = make_repo({"tests/test_a.py": "def test_a():\n    assert f() == 1\n"})
    write(repo, {"tests/helpers.py": "__test__ = False\n\n\ndef make():\n    return 1\n"})
    assert [f.rule_id for f in run_rules(collect_changes(repo, "HEAD"), {}, repo) if f.severity == "block"] == []


def test_dunder_test_false_on_class_with_tests_blocks(make_repo):
    old = "class TestA:\n    def test_a(self):\n        assert f() == 1\n"
    new = "class TestA:\n    __test__ = False\n\n    def test_a(self):\n        assert f() == 1\n"
    repo = make_repo({"tests/test_a.py": old})
    write(repo, {"tests/test_a.py": new})
    assert "py-test-skipped" in [f.rule_id for f in run_rules(collect_changes(repo, "HEAD"), {}, repo)]
