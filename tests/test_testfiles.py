import pytest

from redhanded.testfiles import is_test_file, language_of


@pytest.mark.parametrize(
    "path",
    [
        "src/fee.test.mts",
        "src/fee.spec.cts",
        "test/helper.mts",
        "cypress/e2e/cart.cy.js",
        "src/cart.cy.ts",
        "app/app.e2e-spec.ts",
        "spec/fee_spec.js",
        "src/fee_spec.js",
        "src/fee-spec.js",
        "src/fee.e2e-spec.js",
        "spec/support/helper.js",
        "e2e/login.ts",
        "web/e2e/steps/login.js",
        "cypress/support/commands.js",
        "web/cypress/fixtures/x.js",
        "app/tests.py",  # Django, unchanged
    ],
)
def test_more_test_layouts_are_test_files(path):
    assert is_test_file(path) is True


@pytest.mark.parametrize(
    "path",
    [
        "src/testing/cart.js",
        "src/contest.js",
        "src/cy.js",
        "src/spec.js",
        "src/inspec.js",
        "src/aspec.js",
        "src/specs.js",
        "src/cart.cy.json",
        "e2e/data.json",
        "cypress/cypress.config.json",
        "src/suspect.mts",
        "src/fee.mts",
        "src/testing/x.py",
        "app/tests_data.txt",
    ],
)
def test_lookalikes_are_not_test_files(path):
    assert is_test_file(path) is False


@pytest.mark.parametrize("path", ["a.mts", "a.cts", "a.test.mts"])
def test_mts_and_cts_are_javascript(path, tmp_path):
    assert language_of(path, root=tmp_path) == "javascript"
