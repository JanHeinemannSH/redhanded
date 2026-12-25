"""Languages redhanded has no rules for: the receipt must not call such a change clean."""
import io
import json
import sys

import pytest

from conftest import delete, write
from redhanded import cli
from redhanded.testfiles import unsupported_language

GO = "package a\n\nimport \"testing\"\n\nfunc TestA(t *testing.T) {\n\tif f() != 1 {\n\t\tt.Fatal()\n\t}\n}\n"
PY = "def test_a():\n    assert f() == 1\n"


@pytest.fixture
def run(monkeypatch, capsys):
    def _run(repo, *argv, stdin=""):
        monkeypatch.chdir(repo)
        monkeypatch.setattr(sys, "stdin", io.StringIO(stdin))
        code = cli.main(list(argv))
        return code, capsys.readouterr().out

    return _run


def receipt(repo):
    return json.loads((repo / "redhanded.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("path, language", [
    ("a_test.go", "Go"), ("src/A.java", "Java"), ("spec/a_spec.rb", "Ruby"), ("src/lib.rs", "Rust"),
    ("Analysis.IPYNB", "Jupyter notebook"), ("a.py", None), ("a.ts", None), ("A.cs", None), ("README.md", None),
    ("models/a.sql", None), ("go", None), ("run.sh", None), ("data.json", None),
])
def test_unsupported_language(path, language):
    assert unsupported_language(path) == language


@pytest.mark.parametrize("path, language", [("a_test.go", "Go"), ("a.ipynb", "Jupyter notebook")])
@pytest.mark.parametrize("change", ["edit", "delete", "add"])
def test_a_change_in_an_unsupported_language_is_not_clean(run, make_repo, path, language, change):
    repo = make_repo({"README.md": "x\n"} if change == "add" else {path: GO})
    if change == "delete":
        delete(repo, path)
    else:
        write(repo, {path: GO + "// more\n"})
    code, out = run(repo, "check")
    assert code == 0 and "CLEAN" not in out
    assert "**UNSUPPORTED**" in out and "0 files checked" in out and "- {}: {}".format(path, language) in out
    data = receipt(repo)
    assert data["verdict"] == "unsupported" and data["unsupported"] == [{"path": path, "language": language}]


def test_a_finding_in_a_supported_file_still_decides(run, make_repo):
    repo = make_repo({"a_test.go": GO, "tests/test_a.py": PY})
    write(repo, {"a_test.go": GO + "// x\n", "tests/test_a.py": "def test_a():\n    pass\n"})
    code, out = run(repo, "check")
    assert code == 1 and "**BLOCKED**" in out and "1 file checked" in out and "- a_test.go: Go" in out


def test_supported_changes_stay_clean(run, make_repo):
    repo = make_repo({"a_test.go": GO, "tests/test_a.py": PY})
    write(repo, {"tests/test_a.py": PY + "\n\ndef test_b():\n    assert f() == 1\n"})
    _, out = run(repo, "check")
    assert "**CLEAN**" in out
    assert receipt(repo)["verdict"] == "clean" and receipt(repo)["unsupported"] == []


def test_the_stop_hook_says_it_once_per_session_and_never_blocks(run, make_repo):
    repo = make_repo({"a_test.go": GO})
    start = '{"source": "startup"}'
    run(repo, "baseline", "--hook", "claude", stdin=start)
    write(repo, {"a_test.go": GO + "// x\n"})

    def stop():
        return json.loads(run(repo, "check", "--hook", "claude", stdin="{}")[1])

    first = stop()
    assert "decision" not in first and "UNSUPPORTED" in first["systemMessage"]
    assert stop() == {}
    write(repo, {"a.rb": "puts 1\n"})
    assert "Ruby" in stop()["systemMessage"], "another language is news"
    run(repo, "baseline", "--hook", "claude", stdin=start)
    assert "systemMessage" in stop()
