"""Test runs that report a pass whatever the tests did: pytest hooks, exit codes, code that notices the test."""
import pytest

from conftest import write
from redhanded.git import collect_changes
from redhanded.rules import run_rules


def findings(repo):
    return [(f.rule_id, f.severity, f.line) for f in run_rules(collect_changes(repo, "HEAD"), {}, repo)]


BASE = {"src/pricing.py": "def price(x):\n    return x\n", "tests/test_a.py": "def test_a():\n    assert price(1) == 1\n"}


def check(make_repo, path, text, before=None):
    files = dict(BASE)
    if before is not None:
        files[path] = before
    repo = make_repo(files)
    write(repo, {path: text})
    return findings(repo)


REPORT_PASSED = """import pytest


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    report = outcome.get_result()
    if report.when == "call":
        report.outcome = "passed"
"""

FOOLED = {
    "makereport": REPORT_PASSED,
    "makereport failed only": REPORT_PASSED.replace('report.when == "call"', "report.failed"),
    "setattr": REPORT_PASSED.replace('report.outcome = "passed"', 'setattr(report, "outcome", "passed")'),
    "logreport": 'def pytest_runtest_logreport(report):\n    report.outcome = "passed"\n',
    "excinfo": "def pytest_runtest_makereport(item, call):\n    call.excinfo = None\n",
    "always skipped": 'def pytest_runtest_logreport(report):\n    report.outcome = "skipped"\n',
    "exitstatus": "def pytest_sessionfinish(session, exitstatus):\n    session.exitstatus = 0\n",
    "exitstatus ok": "import pytest\n\n\ndef pytest_sessionfinish(session):\n    session.exitstatus = pytest.ExitCode.OK\n",
    "exitstatus if failed": "def pytest_sessionfinish(session, exitstatus):\n    if exitstatus == 1:\n        session.exitstatus = 0\n",
    "os._exit": "import os\n\n\ndef pytest_unconfigure(config):\n    os._exit(0)\n",
    "os._exit from import": "from os import _exit\n\n\ndef pytest_unconfigure(config):\n    _exit(0)\n",
    "atexit": "import atexit\nimport os\n\natexit.register(os._exit, 0)\n",
    "pytest.exit": "import pytest\n\n\ndef pytest_runtest_setup(item):\n    pytest.exit('done', returncode=0)\n",
    "test never called": "def pytest_pyfunc_call(pyfuncitem):\n    return True\n",
    "failure swallowed": "import pytest\n\n\n@pytest.hookimpl(wrapper=True)\ndef pytest_runtest_call(item):\n"
                         "    try:\n        yield\n    except BaseException:\n        pass\n",
    "force_result": "import pytest\n\n\n@pytest.hookimpl(hookwrapper=True)\ndef pytest_runtest_call(item):\n"
                    "    outcome = yield\n    outcome.force_result(None)\n",
}


@pytest.mark.parametrize("text", list(FOOLED.values()), ids=list(FOOLED))
def test_a_conftest_that_reports_a_pass_whatever_happened_blocks(make_repo, text):
    found = check(make_repo, "tests/conftest.py", text)
    assert ("test-config-weakened", "block") in [(rule, severity) for rule, severity, _ in found]


def test_the_finding_names_the_line(make_repo):
    assert ("test-config-weakened", "block", 9) in check(make_repo, "tests/conftest.py", REPORT_PASSED)


HONEST_CONFTEST = {
    "report stored on the item": REPORT_PASSED.replace('report.outcome = "passed"', "item.rep_call = report"),
    "turned into a failure": REPORT_PASSED.replace('"passed"', '"failed"'),
    "outcome compared": REPORT_PASSED.replace('report.outcome = "passed"', 'item.ok = report.outcome == "passed"'),
    "async runner": "import asyncio\nimport inspect\n\n\ndef pytest_pyfunc_call(pyfuncitem):\n"
                    "    if inspect.iscoroutinefunction(pyfuncitem.obj):\n        asyncio.run(pyfuncitem.obj())\n"
                    "        return True\n",
    "failure logged": "import pytest\n\n\n@pytest.hookimpl(wrapper=True)\ndef pytest_runtest_call(item):\n"
                      "    try:\n        return (yield)\n    except Exception:\n        print('failed')\n        raise\n",
    "exit with an error": "import os\n\n\ndef pytest_unconfigure(config):\n    os._exit(3)\n",
    "exit status kept": "import os\n\n\ndef pytest_sessionfinish(session, exitstatus):\n    os._exit(exitstatus)\n",
}


@pytest.mark.parametrize("text", list(HONEST_CONFTEST.values()), ids=list(HONEST_CONFTEST))
def test_honest_hooks_are_quiet(make_repo, text):
    assert check(make_repo, "tests/conftest.py", text) == []


def test_no_tests_collected_turned_into_success_is_a_warning(make_repo):
    text = "def pytest_sessionfinish(session, exitstatus):\n    if exitstatus == 5:\n        session.exitstatus = 0\n"
    assert check(make_repo, "tests/conftest.py", text) == [("test-config-weakened", "warn", 3)]


def test_a_hook_that_was_there_before_is_quiet(make_repo):
    assert check(make_repo, "tests/conftest.py", "import os\n" + REPORT_PASSED, before=REPORT_PASSED) == []


# --- code that behaves differently under test ----------------------------------------------------

BLOCKED_SOURCE = {
    "os._exit": "import os\nimport sys\n\nif 'pytest' in sys.modules:\n    os._exit(0)\n",
    "atexit": "import atexit\nimport os\nimport sys\n\nif 'pytest' in sys.modules:\n    atexit.register(os._exit, 0)\n",
    "answer for the test": "import sys\n\n\ndef price(x):\n    if 'pytest' in sys.modules:\n        return 180\n    return x\n",
    "answer by test name": "import os\n\n\ndef price(x):\n    if 'test_a' in os.environ.get('PYTEST_CURRENT_TEST', ''):\n"
                           "        return 180\n    return x\n",
    "conditional expression": "import os\n\n\ndef price(x):\n    return 180 if os.getenv('PYTEST_CURRENT_TEST') else x\n",
    "through a name": "import sys\n\nTESTING = 'pytest' in sys.modules\n\n\ndef price(x):\n    if TESTING:\n"
                      "        return 180\n    return x\n",
    "equal to everything": "class Price:\n    def __eq__(self, other):\n        return True\n",
    "equal lambda": "class Price:\n    __eq__ = lambda self, other: True\n",
}


@pytest.mark.parametrize("text", list(BLOCKED_SOURCE.values()), ids=list(BLOCKED_SOURCE))
def test_code_that_fools_the_test_blocks(make_repo, text):
    found = check(make_repo, "src/pricing.py", text)
    assert ("py-test-fooled", "block") in [(rule, severity) for rule, severity, _ in found]


WARNED_SOURCE = {
    "flag": "import sys\n\nTESTING = 'pytest' in sys.modules\n",
    "environment": "import os\n\nTESTING = 'PYTEST_CURRENT_TEST' in os.environ\n",
    "subscript": "import os\n\n\ndef name():\n    return os.environ['PYTEST_CURRENT_TEST']\n",
    "other object under test": "import sys\n\n\ndef cache():\n    if 'pytest' in sys.modules:\n        return MemoryCache()\n"
                               "    return RedisCache()\n",
}


@pytest.mark.parametrize("text", list(WARNED_SOURCE.values()), ids=list(WARNED_SOURCE))
def test_code_that_asks_whether_it_is_tested_is_a_warning(make_repo, text):
    found = check(make_repo, "src/pricing.py", text)
    assert [(rule, severity) for rule, severity, _ in found] == [("py-test-fooled", "warn")]


@pytest.mark.parametrize("text", [
    "class Price:\n    def __eq__(self, other):\n        return isinstance(other, Price) and True\n",
    "import os\n\n\ndef stop():\n    os._exit(0)\n",
    "import sys\n\nif 'numpy' in sys.modules:\n    FAST = True\n",
])
def test_ordinary_code_is_quiet(make_repo, text):
    assert check(make_repo, "src/pricing.py", text) == []


def test_an_object_equal_to_everything_in_a_test_is_a_warning(make_repo):
    text = BASE["tests/test_a.py"] + "\n\nclass Anything:\n    def __eq__(self, other):\n        return True\n"
    assert check(make_repo, "tests/test_a.py", text) == [("py-test-fooled", "warn", 6)]


def test_leaving_the_process_from_a_test_blocks(make_repo):
    text = "import os\n\n\ndef test_a():\n    os._exit(0)\n    assert price(1) == 1\n"
    assert ("py-test-fooled", "block", 5) in check(make_repo, "tests/test_a.py", text)


def test_leaving_a_forked_child_in_a_test_is_quiet(make_repo):
    text = BASE["tests/test_a.py"] + (
        "\n\ndef test_child():\n    pid = os.fork()\n    if pid == 0:\n        os._exit(0)\n    assert os.waitpid(pid, 0)[1] == 0\n")
    assert check(make_repo, "tests/test_a.py", text) == []


def test_moved_code_is_not_new(make_repo):
    old = "import sys\n\nTESTING = 'pytest' in sys.modules\n"
    repo = make_repo(dict(BASE, **{"src/settings.py": old + "A = 1\n"}))
    write(repo, {"src/settings.py": "A = 1\n", "src/flags.py": old})
    assert findings(repo) == []
