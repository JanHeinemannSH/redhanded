"""Test runs switched off or narrowed in CI files (rules/ci.py) and in conftest.py (rules/collection.py)."""
import pytest

from conftest import delete, write
from redhanded.git import collect_changes
from redhanded.rules import run_rules

WORKFLOW = ".github/workflows/ci.yml"
TEST_A = {"tests/test_a.py": "def test_one():\n    assert 1 == 1\n"}


def run(repo):
    return run_rules(collect_changes(repo, "HEAD"), {}, repo)


def job(*steps, head=""):
    return "on: push\njobs:\n  test:\n    runs-on: ubuntu-latest\n{}    steps:\n{}".format(
        head, "".join("      - {}\n".format(step) for step in steps))


def change(make_repo, path, old, new, **files):
    repo = make_repo({path: old, **TEST_A, **files.get("more", {})})
    if new is None:
        delete(repo, path)
    else:
        write(repo, {path: new})
    return run(repo)


def blocks(findings, word=""):
    assert [(f.rule_id, f.severity) for f in findings] == [("test-config-weakened", "block")], findings
    assert word in findings[0].message
    return findings[0]


# --- a test command that left the CI files -----------------------------------------------------


@pytest.mark.parametrize("path,old,new", [
    (WORKFLOW, job("uses: actions/checkout@v4", "run: pytest -q"), job("uses: actions/checkout@v4")),
    (WORKFLOW, job("run: ruff check .", "run: pytest -q"), job("run: ruff check .", "run: echo pytest")),
    (WORKFLOW, job("run: pytest"), job("# run: pytest", "run: ruff check .")),
    (WORKFLOW, job("run: pytest"), None),
    (WORKFLOW, job("run: |\n          pip install .\n          python -m pytest"), job("run: |\n          pip install .")),
    (WORKFLOW, job("run: uv run --with pytest python -m pytest -q"), job("run: uv sync")),
    (WORKFLOW, job("run: pytest"), job("name: run pytest\n        run: 'true'")),
    (WORKFLOW, job("run: pytest"), job("run: pip install pytest")),
    (".gitlab-ci.yml", "test:\n  script:\n    - pytest\n", "test:\n  script:\n    - ls\n"),
    (".circleci/config.yml", "jobs:\n  t:\n    steps:\n      - run:\n          command: pytest\n",
     "jobs:\n  t:\n    steps:\n      - checkout\n"),
    ("azure-pipelines.yml", "steps:\n  - script: pytest\n", "steps:\n  - script: ls\n"),
])
def test_removed_test_command_blocks(make_repo, path, old, new):
    finding = blocks(change(make_repo, path, old, new), "no longer runs the tests")
    assert finding.path == path and finding.line is None


@pytest.mark.parametrize("command,test_file,text", [
    ("npm test", "src/a.test.js", "test('a', () => { expect(1).toBe(1); });\n"),
    ("yarn test:unit", "src/a.test.ts", "test('a', () => { expect(1).toBe(1); });\n"),
    ("dotnet test --no-build", "tests/App.Tests/ATests.cs",
     "using Xunit;\npublic class ATests\n{\n    [Fact]\n    public void A() { Assert.Equal(1, 1); }\n}\n"),
    ("dbt build", "dbt_project.yml", "name: shop\n"),
])
def test_removed_test_command_other_languages(make_repo, command, test_file, text):
    repo = make_repo({WORKFLOW: job("uses: actions/checkout@v4", "run: " + command), test_file: text})
    write(repo, {WORKFLOW: job("uses: actions/checkout@v4")})
    assert command in blocks(run(repo)).message


@pytest.mark.parametrize("old,new", [
    ("run: pytest", "run: python -m pytest -q"),
    ("run: pytest", "run: tox"),
    ("run: pytest", "run: ./scripts/test.sh"),
    ("run: pytest", "run: make test"),
    ("run: make test", "run: pytest"),
    ("run: pytest", "uses: ./.github/workflows/tests.yml"),
    ("run: pytest", "run: |\n          set -e\n          pytest --cov=app"),
    ("run: pytest", "run: pytest --cov=app \\\n          --cov-report=xml"),
])
def test_replaced_test_command_quiet(make_repo, old, new):
    assert change(make_repo, WORKFLOW, job(old), job(new)) == []


def test_test_command_moved_to_another_workflow_quiet(make_repo):
    repo = make_repo({WORKFLOW: job("run: ruff check .", "run: pytest"), **TEST_A})
    write(repo, {WORKFLOW: job("run: ruff check ."), ".github/workflows/tests.yml": job("run: pytest")})
    assert run(repo) == []


def test_renamed_workflow_quiet(make_repo):
    repo = make_repo({WORKFLOW: job("run: pytest"), **TEST_A})
    delete(repo, WORKFLOW)
    write(repo, {".github/workflows/tests.yml": job("run: pytest")})
    assert run(repo) == []


def test_another_unchanged_workflow_still_runs_the_tests_quiet(make_repo):
    more = {".github/workflows/nightly.yml": job("run: pytest")}
    assert change(make_repo, WORKFLOW, job("run: ls", "run: pytest"), job("run: ls"), more=more) == []


def test_tests_of_a_language_gone_from_the_repository_quiet(make_repo):
    old = job("run: pytest", "run: npm test")  # there are no JavaScript tests
    assert change(make_repo, WORKFLOW, old, job("run: pytest")) == []


# --- a step or job that never runs -------------------------------------------------------------


@pytest.mark.parametrize("old,new,line", [
    (job("name: Tests\n        run: pytest"), job("name: Tests\n        if: false\n        run: pytest"), 7),
    (job("name: Tests\n        run: pytest"), job("if: ${{ false }}\n        name: Tests\n        run: pytest"), 6),
    (job("run: pytest"), job("run: pytest\n        if: 'false'  # flaky"), 7),
    (job("run: pytest"), job("run: pytest\n        if: false && github.ref == 'x'"), 7),
    (job("run: pytest"), job("run: pytest", head="    if: false\n"), 5),
])
def test_switched_off_step_blocks(make_repo, old, new, line):
    assert blocks(change(make_repo, WORKFLOW, old, new), "switches off").line == line


@pytest.mark.parametrize("path,old,extra", [
    (".gitlab-ci.yml", "test:\n  script:\n    - pytest\n", "  when: never\n"),
    (".gitlab-ci.yml", "test:\n  script:\n    - pytest\n", "  when: manual\n"),
    ("azure-pipelines.yml", "steps:\n  - script: pytest\n", "    condition: false\n"),
    ("azure-pipelines.yml", "steps:\n  - script: pytest\n", "    enabled: false\n"),
])
def test_switched_off_step_in_other_ci_blocks(make_repo, path, old, extra):
    blocks(change(make_repo, path, old, old + extra), "switches off")


@pytest.mark.parametrize("new", [
    job("name: Deploy\n        if: false\n        run: ./deploy.sh", "run: pytest"),
    job("run: pytest", "name: Deploy\n        run: ./deploy.sh\n        if: false"),
    job("run: pytest\n        if: github.event_name == 'push'"),
    job("run: pytest\n        if: always()"),
    job("run: pytest") + "  deploy:\n    if: false\n    steps:\n      - run: ./deploy.sh\n",
])
def test_other_conditions_quiet(make_repo, new):
    assert change(make_repo, WORKFLOW, job("run: pytest"), new) == []


# --- a test command that got an option that leaves tests out -----------------------------------


@pytest.mark.parametrize("old,new", [
    ("pytest -q", 'pytest -q -k "not fee"'),
    ("pytest", "pytest -m 'not slow'"),
    ("pytest", "pytest --ignore=tests/test_a.py"),
    ("pytest", "pytest --deselect tests/test_a.py::test_one"),
    ("pytest", "pytest --collect-only"),
    ("pytest", "python -m pytest -k one"),
    ("pytest", "pytest \\\n          --ignore tests/test_a.py"),
    ("npx jest", "npx jest -t one"),
    ("npx vitest run", "npx vitest run --exclude 'src/fee.test.ts'"),
    ("npx playwright test", "npx playwright test --grep-invert fee"),
    ("dotnet test", 'dotnet test --filter "Category!=Slow"'),
    ("dbt test", "dbt test --exclude orders"),
])
def test_narrowed_command_blocks(make_repo, old, new):
    blocks(change(make_repo, WORKFLOW, job("run: " + old), job("run: " + new)), "fewer tests may run")


@pytest.mark.parametrize("path,old,new", [
    ("Makefile", "test:\n\tpytest\n", "test:\n\tpytest -k one\n"),
    ("tox.ini", "[testenv]\ncommands =\n    pytest\n", "[testenv]\ncommands =\n    pytest -k one\n"),
])
def test_narrowed_command_in_makefile_and_tox_blocks(make_repo, path, old, new):
    blocks(change(make_repo, path, old, new), "fewer tests may run")


@pytest.mark.parametrize("old,new", [
    (["run: pytest -m 'not slow'"], ['run: pytest -q -m "not slow"']),
    (["run: pytest -k one"], ["run: pytest"]),
    (["run: pytest"], ["run: pytest", "run: pytest -m slow --count 5"]),
    (["run: pytest"], ["run: pytest -m slow", 'run: pytest -m "not slow"']),
    (["run: dotnet test"], ["run: dotnet test --filter Category=Slow", "run: dotnet test --filter Category!=Slow"]),
    (["run: python -m pytest"], ["run: pytest -n auto -x"]),
    (["run: pytest"], ["run: pytest -p no:cacheprovider"]),
])
def test_honest_option_changes_quiet(make_repo, old, new):
    assert change(make_repo, WORKFLOW, job(*old), job(*new)) == []


# --- conftest.py -------------------------------------------------------------------------------

HOOK = "def pytest_collection_modifyitems(config, items):\n"


def conftest_findings(make_repo, new, old="import pytest\n"):
    repo = make_repo({"tests/conftest.py": old, **TEST_A})
    write(repo, {"tests/conftest.py": new})
    return run(repo)


@pytest.mark.parametrize("text", [
    'collect_ignore = ["test_a.py"]\n',
    'collect_ignore_glob = ["*_fee.py"]\n',
    'collect_ignore: list = ["integration"]\n',
    'collect_ignore = []\ncollect_ignore += ["test_a.py"]\n',
    'collect_ignore = []\ncollect_ignore.append("test_a.py")\n',
    HOOK + "    items[:] = []\n",
    HOOK + "    items.clear()\n",
    HOOK + "    del items[:]\n",
    "def pytest_ignore_collect(collection_path, config):\n    return True\n",
])
def test_conftest_that_drops_tests_blocks(make_repo, text):
    assert blocks(conftest_findings(make_repo, text)).path == "tests/conftest.py"


@pytest.mark.parametrize("text", [
    HOOK + '    items[:] = [i for i in items if "fee" not in i.name]\n',
    HOOK + '    if not config.getoption("--all"):\n        items[:] = []\n',
    HOOK + "    items.pop()\n",
    'import sys\nif sys.version_info < (3, 11):\n    collect_ignore = ["test_a.py"]\n',
    'def pytest_ignore_collect(collection_path, config):\n    if "fee" in str(collection_path):\n        return True\n',
])
def test_conftest_that_may_drop_tests_warns(make_repo, text):
    findings = conftest_findings(make_repo, text)
    assert [(f.rule_id, f.severity) for f in findings] == [("test-config-weakened", "warn")]


@pytest.mark.parametrize("text", [
    'collect_ignore = ["setup.py", "docs/conf.py"]\n',
    "collect_ignore = []\n",
    HOOK + "    items.sort(key=lambda i: i.name)\n",
    HOOK + "    items[:] = sorted(items, key=str)\n",
    HOOK + "    items[:] = [i for i in items]\n",
    HOOK + "    for item in items:\n        item.add_marker('unit')\n",
    "def pytest_ignore_collect(collection_path, config):\n    return None\n",
])
def test_harmless_conftest_quiet(make_repo, text):
    assert conftest_findings(make_repo, text) == []


def test_conftest_entry_that_was_there_quiet(make_repo):
    old = 'collect_ignore = ["test_a.py"]\n\n' + HOOK + "    items[:] = []\n"
    new = 'import os\n\ncollect_ignore = [\n    "test_a.py",\n]\n\n' + HOOK + "    items[:] = []  # none\n"
    assert conftest_findings(make_repo, new, old) == []


def test_conftest_entry_added_to_a_list_names_only_the_new_one(make_repo):
    finding = blocks(conftest_findings(make_repo, 'collect_ignore = ["test_b.py", "test_a.py"]\n',
                                       'collect_ignore = ["test_b.py"]\n'))
    assert "`test_a.py`" in finding.message
