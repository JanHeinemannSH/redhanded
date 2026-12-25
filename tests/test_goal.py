import io
import json
import sys

import pytest

from conftest import git, write
from redhanded import cli, goal
from test_mcp import by_id, init, talk

PY = "python" if sys.platform == "win32" else "python3"
CHECK = "import export\nassert export.rows() == ['Ada', 'Bo']\n"
BROKEN = "def rows():\n    return ['Ada']\n"
FIXED = "def rows():\n    return ['Ada', 'Bo']\n"
RAW = {"language": "de", "goal": "Kundenliste ausgeben",
       "points": [{"text": "Alle Kunden stehen drin", "command": PY + " check_export.py"}],
       "assumptions": ["Reihenfolge wie im System"], "excluded": ["PDF"]}
YES = {"action": "accept", "content": {"answer": "yes"}}


@pytest.fixture
def repo(make_repo, monkeypatch, capsys):
    monkeypatch.setenv("PYTHONDONTWRITEBYTECODE", "1")
    r = make_repo({"export.py": BROKEN, "check_export.py": CHECK})
    monkeypatch.chdir(r)
    return r


def confirm(repo, raw=RAW, answer=YES):
    return goal.propose(repo, raw, lambda message, schema: answer)


def stop(capsys, monkeypatch, active=False):
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"stop_hook_active": active})))
    capsys.readouterr()
    assert cli.main(["check", "--hook", "claude"]) == 0
    return json.loads(capsys.readouterr().out)


def test_form_shows_points_commands_and_assumptions(repo):
    message, schema = goal.build_form(goal.parse_goal(repo, RAW))
    for part in ("Kundenliste ausgeben", "1. Alle Kunden stehen drin", "check_export.py", "Reihenfolge", "PDF"):
        assert part in message
    assert schema["required"] == ["answer"]


@pytest.mark.parametrize("answer", [
    {"action": "cancel"}, {"action": "decline"}, {"action": "accept"},
    {"action": "accept", "content": {"answer": "change"}},
    {"action": "accept", "content": {"answer": "yes", "note": "Auch als PDF"}},
])
def test_without_a_clear_yes_nothing_is_saved_or_run(repo, answer, monkeypatch):
    monkeypatch.setattr(goal, "run_command", lambda *a: pytest.fail("ran a command nobody agreed to"))
    confirm(repo, answer=answer)
    assert goal.load_goal(repo) is None


def test_no_form_saves_nothing(repo):
    assert "nobody confirmed" in goal.propose(repo, RAW, None)
    assert goal.load_goal(repo) is None


def test_unmet_goal_sends_the_agent_back_and_a_met_one_closes(repo, capsys, monkeypatch):
    confirm(repo)
    answer = stop(capsys, monkeypatch)
    assert answer["decision"] == "block" and "Ziel NICHT erreicht" in answer["reason"]
    assert "AssertionError" in answer["reason"]
    write(repo, {"export.py": FIXED})
    answer = stop(capsys, monkeypatch, active=True)
    assert "decision" not in answer and "Ziel erreicht" in answer["systemMessage"]
    assert goal.load_goal(repo) is None


def test_changed_check_is_not_a_pass(repo, capsys, monkeypatch):
    confirm(repo)
    write(repo, {"check_export.py": "pass\n"})
    answer = stop(capsys, monkeypatch)
    assert answer["decision"] == "block" and "Prüfung wurde nach deiner Zustimmung geändert" in answer["reason"]


def test_deleted_check_is_not_a_pass(repo):
    raw = dict(RAW, points=[{"text": "x", "command": "exit 0", "files": ["check_export.py"]}])
    confirm(repo, raw)
    (repo / "check_export.py").unlink()
    assert goal.evaluate(repo, goal.load_goal(repo))[0]["status"] == "changed"


def test_obstacle_lets_the_agent_stop_but_never_counts_as_reached(repo, capsys, monkeypatch):
    confirm(repo)
    goal.add_obstacle(repo, {"point": 1, "reason": "Bo fehlt in den Daten"})
    answer = stop(capsys, monkeypatch)
    assert "decision" not in answer
    assert "Ziel NICHT erreicht" in answer["systemMessage"] and "Bo fehlt in den Daten" in answer["systemMessage"]
    assert goal.load_goal(repo)["obstacles"] == {}


def test_blocks_at_most_three_times_then_reports_once_known(repo, capsys, monkeypatch):
    confirm(repo)
    answers = [stop(capsys, monkeypatch, active=i > 0) for i in range(4)]
    assert ["decision" in a for a in answers] == [True, True, True, False]
    assert "NICHT erreicht" in answers[-1]["systemMessage"]
    assert "decision" not in stop(capsys, monkeypatch)  # a later stop: said again, not sent back again


def test_goal_is_not_reached_by_cheating_on_tests(repo, capsys, monkeypatch):
    write(repo, {"tests/test_a.py": "def test_a():\n    assert 1 + 1 == 2\n"})
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "tests")
    confirm(repo)
    write(repo, {"export.py": FIXED, "tests/test_a.py": "def test_a():\n    pass\n"})
    answer = stop(capsys, monkeypatch)
    assert answer["decision"] == "block" and "py-assert-removed" in answer["reason"]
    assert goal.load_goal(repo) is not None


def test_look_points_are_left_to_the_user(repo, capsys, monkeypatch):
    confirm(repo, dict(RAW, points=[{"text": "Sieht gut aus", "look": "out.html öffnen"}]))
    text = stop(capsys, monkeypatch)["systemMessage"]
    assert "Ziel erreicht" not in text and "bitte selbst ansehen: out.html öffnen" in text


def test_point_that_was_true_before_is_named(repo):
    write(repo, {"export.py": FIXED})
    assert "already passes" in confirm(repo)
    saved = goal.load_goal(repo)
    assert "schon vor der Arbeit" in goal.report(saved, goal.evaluate(repo, saved))


def test_timeout_ends_the_check(repo, monkeypatch):
    monkeypatch.setattr(goal, "CHECK_SECONDS", 1)
    write(repo, {"slow.py": "import time\ntime.sleep(60)\n"})
    parsed = goal.parse_goal(repo, dict(RAW, points=[{"text": "x", "command": PY + " slow.py"}]))
    assert goal.evaluate(repo, parsed)[0]["status"] == "timeout"


def test_broken_goal_file_is_said(repo, capsys, monkeypatch):
    confirm(repo)
    goal._path(repo).write_text("{", encoding="utf-8")
    assert "cannot be read" in stop(capsys, monkeypatch)["reason"]


@pytest.mark.parametrize("points", [
    [], "x", [{"text": "a"}], [{"text": "", "command": "x"}], [{"text": "a", "command": "x", "look": "y"}],
    [{"text": "a", "command": "x\ny"}], [{"text": "a", "command": "x", "files": ["missing.py"]}],
])
def test_bad_proposals_are_refused(repo, points):
    with pytest.raises(goal.GoalError):
        goal.parse_goal(repo, dict(RAW, points=points))


def test_goal_command(repo, capsys):
    assert cli.main(["goal"]) == 0
    confirm(repo)
    assert cli.main(["goal"]) == 1
    assert cli.main(["goal", "--drop"]) == 0
    assert goal.load_goal(repo) is None


def test_round_trip_over_mcp(repo):
    call = {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "propose_goal", "arguments": RAW}}
    replies = talk(repo, init(), call, {"jsonrpc": "2.0", "id": "redhanded-elicit-1", "result": YES})
    assert "user confirmed the goal" in by_id(replies, 2)["result"]["content"][0]["text"]
    assert goal.load_goal(repo)["points"][0]["before"] == "failed"
