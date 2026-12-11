import io
import json
import sys

import pytest

from conftest import write
from redhanded import ask, cli
from redhanded.git import load_ignored, save_mode
from redhanded.model import Finding

TEST_A = "def test_login():\n    assert login('a') is True\n"
SKIPPED = "import pytest\n\n\n@pytest.mark.skip\ndef test_login():\n    assert login('a') is True\n"


def run_cli(monkeypatch, capsys, cwd, *argv, stdin=""):
    monkeypatch.chdir(cwd)
    monkeypatch.setattr(sys, "stdin", io.StringIO(stdin))
    code = cli.main(list(argv))
    return code, capsys.readouterr().out


@pytest.fixture
def repo(monkeypatch, capsys, make_repo):
    """Baseline saved, then the agent skips a test."""
    r = make_repo({"tests/test_a.py": TEST_A})
    run_cli(monkeypatch, capsys, r, "baseline")
    write(r, {"tests/test_a.py": SKIPPED})
    return r


def answer(choice):
    calls = []

    def elicit(message, schema):
        calls.append((message, schema))
        return {"action": "accept", "content": {name: choice for name in schema["properties"]}}

    elicit.calls = calls
    return elicit


def block(rule="py-test-skipped", path="tests/test_a.py", line=4):
    return Finding(rule, "block", path, line, "a test no longer runs")


# --- the form ----------------------------------------------------------------------------------


def test_build_form_uses_oneOf_and_verbatim_texts():
    message, schema, asked = ask.build_form([block()], can_allow=True)
    assert asked and schema["type"] == "object" and schema["required"] == ["f0"]
    field = schema["properties"]["f0"]
    assert set(field) == {"type", "title", "oneOf"} and field["type"] == "string"
    assert field["title"] == "py-test-skipped in tests/test_a.py:4"
    assert field["oneOf"] == [
        {"const": "fix", "title": "Yes, a real error: fix it and run the tests again"},
        {"const": "allow", "title": "No, not an error: add an exception to redhanded.config.json"},
        {"const": "ignore", "title": "Ignore it this time"},
    ]
    assert "a test no longer runs" in message
    assert "enum" not in json.dumps(schema)


def test_build_form_caps_at_ten():
    _, schema, asked = ask.build_form([block(line=n) for n in range(12)], can_allow=True)
    assert len(asked) == 10 and list(schema["properties"]) == ["f{}".format(i) for i in range(10)]


def test_no_allow_for_config_changed_or_without_baseline():
    _, schema, _ = ask.build_form([block(rule="config-changed", path="redhanded.config.json", line=None),
                                   block(rule="allow-added"), block()], can_allow=True)
    consts = [[o["const"] for o in schema["properties"][f]["oneOf"]] for f in ("f0", "f1", "f2")]
    assert consts == [["fix", "ignore"], ["fix", "ignore"], ["fix", "allow", "ignore"]]
    assert schema["properties"]["f0"]["title"] == "config-changed in redhanded.config.json"
    _, schema, _ = ask.build_form([block()], can_allow=False)
    assert [o["const"] for o in schema["properties"]["f0"]["oneOf"]] == ["fix", "ignore"]


def test_open_blocks_skips_allowed_ignored_and_warnings():
    allowed, ignored, warn = block(), block(), block()
    allowed.allowed, ignored.ignored, warn.severity = True, True, "warn"
    keep = block(line=9)
    assert ask.open_blocks([allowed, ignored, warn, keep]) == [keep]


# --- decide ------------------------------------------------------------------------------------


def test_decide_allow_writes_config_and_clears(monkeypatch, capsys, repo):
    text = ask.decide(repo, answer("allow"))
    assert "allowed" in text.lower()
    data = json.loads((repo / "redhanded.config.json").read_text(encoding="utf-8"))
    assert data["allow"] == [{"rule": "py-test-skipped", "path": "tests/test_a.py",
                              "reason": "allowed by the user in the redhanded dialog"}]
    assert run_cli(monkeypatch, capsys, repo, "check")[0] == 0


def test_decide_ignore_lets_the_hook_stop(monkeypatch, capsys, repo):
    save_mode(repo, "ask")
    assert "ignored" in ask.decide(repo, answer("ignore")).lower()
    assert len(load_ignored(repo)) == 1
    _, out = run_cli(monkeypatch, capsys, repo, "check", "--hook", "claude", stdin='{"stop_hook_active": true}')
    assert "decision" not in json.loads(out)
    assert not (repo / "redhanded.config.json").exists()


def test_decide_fix_writes_nothing(repo):
    text = ask.decide(repo, answer("fix"))
    assert "py-test-skipped" in text and "Fix these" in text
    assert not (repo / "redhanded.config.json").exists() and load_ignored(repo) == []


@pytest.mark.parametrize("action", ["decline", "cancel"])
def test_decline_or_cancel_marks_unavailable_and_writes_nothing(repo, action):
    from redhanded.git import ask_unavailable
    text = ask.decide(repo, lambda m, s: {"action": action})
    assert "no decision" in text.lower() and "py-test-skipped" in text
    assert ask_unavailable(repo)
    assert not (repo / "redhanded.config.json").exists() and load_ignored(repo) == []


@pytest.mark.parametrize("content", [{}, {"f0": "maybe"}, {"f0": 3}, None])
def test_unknown_or_missing_choice_counts_as_fix(repo, content):
    text = ask.decide(repo, lambda m, s: {"action": "accept", "content": content})
    assert "Fix these" in text
    assert not (repo / "redhanded.config.json").exists() and load_ignored(repo) == []


def test_allow_not_offered_is_not_applied(monkeypatch, capsys, make_repo):
    r = make_repo({"tests/test_a.py": TEST_A})
    write(r, {"tests/test_a.py": SKIPPED})  # no baseline: allow is not offered
    text = ask.decide(r, answer("allow"))
    assert "Fix these" in text and not (r / "redhanded.config.json").exists()


def test_decide_allow_that_cannot_be_written_counts_as_fix(monkeypatch, repo):
    from redhanded.config import ConfigError

    def broken(root, entries):
        raise ConfigError("redhanded.config.json: cannot read config: boom")

    monkeypatch.setattr(ask, "accept_dialog_allows", broken)
    text = ask.decide(repo, answer("allow"))
    assert "cannot read config: boom" in text and "Fix these" in text


def test_decide_without_form_support(repo):
    from redhanded.git import ask_unavailable
    text = ask.decide(repo, None)
    assert "no decision" in text.lower() and ask_unavailable(repo)


def test_decide_with_nothing_to_decide(make_repo):
    r = make_repo({"tests/test_a.py": TEST_A})
    calls = answer("fix")
    assert ask.decide(r, calls) == "redhanded: nothing to decide, no open blocking findings."
    assert calls.calls == []


def test_a_decision_restarts_the_safety_cap(repo):
    from redhanded.git import bump_ask_blocks
    for _ in range(3):
        bump_ask_blocks(repo)
    ask.decide(repo, answer("fix"))
    assert bump_ask_blocks(repo) == 1
