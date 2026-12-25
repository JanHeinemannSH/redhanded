"""A goal agreed before the work: what has to be true at the end, in the user's words.

The agent proposes it through the MCP tool `propose_goal`, the user confirms it in a form, and
redhanded keeps it in `.git/redhanded/goal.json`. The Stop hook then runs the checks itself; the
agent's word does not count. An agent that cannot reach a point says so with `report_obstacle`. It
may then stop, and the report calls the point "not reached". That honest way out is deliberate:
without one, bending the check is the only way to finish.
"""
from __future__ import annotations

import hashlib
import json
import os
import shlex
import signal
import subprocess
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from .git import read_regular_file, repo_root, state_dir, _remove_state, _write_state

MAX_POINTS = 8
MAX_BLOCKS = 3  # stops in a row that send the agent back
CHECK_SECONDS = 120
TOTAL_SECONDS = 300  # all checks of one stop; Claude Code ends a hook after 600
OUTPUT_TAIL = 800
Elicit = Callable[[str, Dict[str, Any]], Dict[str, Any]]

TEXT: Dict[str, Dict[str, str]] = {
    "en": {
        "ask": "Is this the goal? Work starts when you agree.",
        "goal": "Goal", "points": "Done means", "assumed": "Assumed (please correct)",
        "excluded": "Not part of it", "checked_by": "redhanded runs", "look_by": "you look",
        "yes": "Yes, that is the goal", "change": "No, something is missing or wrong",
        "answer": "Your answer", "note": "What is missing or wrong? (optional)",
        "reached": "Goal reached", "partly": "All automatic checks passed. Please look at the rest yourself",
        "missed": "Goal NOT reached", "ok": "works", "failed": "does not work yet",
        "changed": "not proven: the check was changed after you agreed to it",
        "timeout": "not proven: the check took too long", "look": "please look yourself",
        "obstacle": "The agent says", "already": "was already true before the work",
    },
    "de": {
        "ask": "Ist das das Ziel? Die Arbeit beginnt, wenn du zustimmst.",
        "goal": "Ziel", "points": "Fertig heißt", "assumed": "Angenommen (bitte korrigieren)",
        "excluded": "Gehört nicht dazu", "checked_by": "redhanded prüft mit", "look_by": "du schaust selbst",
        "yes": "Ja, das ist das Ziel", "change": "Nein, etwas fehlt oder stimmt nicht",
        "answer": "Deine Antwort", "note": "Was fehlt oder stimmt nicht? (freiwillig)",
        "reached": "Ziel erreicht", "partly": "Alle automatischen Prüfungen bestanden. Den Rest schau dir bitte selbst an",
        "missed": "Ziel NICHT erreicht", "ok": "funktioniert", "failed": "funktioniert noch nicht",
        "changed": "nicht belegt: Die Prüfung wurde nach deiner Zustimmung geändert",
        "timeout": "nicht belegt: Die Prüfung hat zu lange gedauert", "look": "bitte selbst ansehen",
        "obstacle": "Die KI sagt", "already": "war schon vor der Arbeit so",
    },
}
MARKS = {"ok": "✓", "look": "?"}


class GoalError(Exception):
    pass


def _path(root: Path) -> Path:
    return state_dir(root) / "goal.json"


def load_goal(root: Path) -> Optional[Dict[str, Any]]:
    """The confirmed goal, or None. A file that cannot be read is an error, not "no goal"."""
    try:
        text = _path(root).read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    try:
        goal = json.loads(text)
        if goal["language"] not in TEXT or not all(isinstance(p["text"], str) for p in goal["points"]):
            raise ValueError("unknown content")
    except (ValueError, KeyError, TypeError) as exc:
        raise GoalError("the saved goal cannot be read ({}), so it was not checked".format(exc))
    return goal


def save_goal(root: Path, goal: Dict[str, Any]) -> None:
    _write_state(_path(root), json.dumps(goal, indent=2, ensure_ascii=False) + "\n")


def drop_goal(root: Path) -> None:
    _remove_state(_path(root))


def _line(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise GoalError("{} must be a non-empty text".format(name))
    return " ".join(value.split())


def _lines(value: Any, name: str) -> List[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise GoalError("{} must be a list of texts".format(name))
    return [_line(entry, name) for entry in value]


def _fingerprint(root: Path, relative: str) -> Optional[str]:
    text = read_regular_file(root / relative)
    return None if text is None else hashlib.sha256(text.encode("utf-8")).hexdigest()


def _check_files(root: Path, command: str, named: List[str]) -> Dict[str, Optional[str]]:
    """The files a check depends on: the named ones and every file the command itself mentions."""
    for relative in named:
        if _fingerprint(root, relative) is None:
            raise GoalError("check file {} does not exist; write the check before you propose the goal".format(relative))
    try:
        words = shlex.split(command)
    except ValueError:
        words = command.split()
    mentioned = [word.split("::")[0] for word in words]
    return {f: _fingerprint(root, f) for f in named + mentioned if f and _fingerprint(root, f) is not None}


def parse_goal(root: Path, raw: Dict[str, Any]) -> Dict[str, Any]:
    """The agent's proposal, checked. Raises GoalError with a message the agent can act on."""
    points = raw.get("points")
    if not isinstance(points, list) or not 1 <= len(points) <= MAX_POINTS:
        raise GoalError("points must be a list of 1 to {} entries".format(MAX_POINTS))
    parsed = []
    for number, point in enumerate(points, 1):
        name = "point {}".format(number)
        if not isinstance(point, dict) or bool(point.get("command")) == bool(point.get("look")):
            raise GoalError("{} needs a text and either a command or a look".format(name))
        entry: Dict[str, Any] = {"text": _line(point.get("text"), name + " text")}
        if point.get("command"):
            command = point["command"]
            if not isinstance(command, str) or not command.strip() or "\n" in command:
                raise GoalError("{} command must be one line".format(name))
            entry["command"] = command.strip()  # word for word: the user agrees to exactly this
            entry["files"] = _check_files(root, command, _lines(point.get("files"), name + " files"))
        else:
            entry["look"] = _line(point["look"], name + " look")
        parsed.append(entry)
    return {"language": "de" if raw.get("language") == "de" else "en", "goal": _line(raw.get("goal"), "goal"),
            "points": parsed, "assumptions": _lines(raw.get("assumptions"), "assumptions"),
            "excluded": _lines(raw.get("excluded"), "excluded"), "blocks": 0, "obstacles": {}, "reported": []}


def build_form(goal: Dict[str, Any]) -> Tuple[str, Dict[str, Any]]:
    """(message, requestedSchema). Every command is shown, because redhanded will run it."""
    say = TEXT[goal["language"]]
    lines = ["{}: {}".format(say["goal"], goal["goal"]), "", say["points"] + ":"]
    for number, point in enumerate(goal["points"], 1):
        lines.append("{}. {}".format(number, point["text"]))
        how = (say["checked_by"], point["command"]) if "command" in point else (say["look_by"], point["look"])
        lines.append("   ({}: {})".format(*how))
    for title, entries in (("assumed", goal["assumptions"]), ("excluded", goal["excluded"])):
        if entries:
            lines += ["", say[title] + ":"] + ["- " + entry for entry in entries]
    lines += ["", say["ask"]]
    schema = {"type": "object", "required": ["answer"], "properties": {
        "answer": {"type": "string", "title": say["answer"],
                   "oneOf": [{"const": "yes", "title": say["yes"]}, {"const": "change", "title": say["change"]}]},
        "note": {"type": "string", "title": say["note"]}}}
    return "\n".join(lines), schema


def _stop_process(process: "subprocess.Popen[bytes]") -> None:
    """End the shell and what it started: a test runner would otherwise keep the pipe open."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], capture_output=True)
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    process.kill()


def run_command(root: Path, command: str, seconds: float) -> Tuple[Optional[int], str]:
    """(exit code or None after a timeout, end of the output) of a command the user agreed to."""
    process = subprocess.Popen(command, shell=True, cwd=str(root), stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=os.name != "nt")
    try:
        output, _ = process.communicate(timeout=seconds)
        code: Optional[int] = process.returncode
    except subprocess.TimeoutExpired:
        _stop_process(process)
        output, _ = process.communicate()
        code = None
    return code, output.decode("utf-8", "replace").strip()[-OUTPUT_TAIL:]


def evaluate(root: Path, goal: Dict[str, Any]) -> List[Dict[str, str]]:
    """One {"status", "output"} per point: ok, failed, changed, timeout or look."""
    deadline = time.monotonic() + TOTAL_SECONDS
    results = []
    for point in goal["points"]:
        if "look" in point:
            results.append({"status": "look", "output": ""})
            continue
        left = min(CHECK_SECONDS, deadline - time.monotonic())
        code, output = run_command(root, point["command"], left) if left > 0 else (None, "")
        status = "timeout" if code is None else "ok" if code == 0 else "failed"
        # Compared after the run: the check must not have been swapped before or during it.
        changed = [f for f, old in point["files"].items() if _fingerprint(root, f) != old]
        if changed:
            status, output = "changed", "changed since the user agreed: " + ", ".join(changed)
        results.append({"status": status, "output": output})
    return results


def unmet(results: List[Dict[str, str]]) -> List[int]:
    return [i for i, r in enumerate(results) if r["status"] not in ("ok", "look")]


def report(goal: Dict[str, Any], results: List[Dict[str, str]]) -> str:
    """What the user reads: their own points, without commands or test output."""
    say = TEXT[goal["language"]]
    statuses = [r["status"] for r in results]
    title = "missed" if unmet(results) else "partly" if "look" in statuses else "reached"
    lines = ["**{}**: {}".format(say[title], goal["goal"])]
    for index, (point, status) in enumerate(zip(goal["points"], statuses)):
        detail = say[status]
        if status == "look":
            detail += ": " + point["look"]
        elif status == "ok" and point.get("before") == "ok":
            detail += " ({})".format(say["already"])
        lines.append("{} {} ({})".format(MARKS.get(status, "✗"), point["text"], detail))
        reason = goal["obstacles"].get(str(index))
        if reason and status not in ("ok", "look"):
            lines.append("  {}: {}".format(say["obstacle"], reason))
    return "\n".join(lines)


def propose(cwd: Path, raw: Dict[str, Any], elicit: Optional[Elicit]) -> str:
    """Show the proposal to the user and keep it only if they agree. Returns the answer for the agent."""
    root = repo_root(cwd)
    goal = parse_goal(root, raw)
    if elicit is None:
        return ("redhanded: no form available here, so nobody confirmed the goal and it was not saved. Show the "
                "goal to the user in your message. Do not claim that redhanded checks it.")
    message, schema = build_form(goal)
    answer = elicit(message, schema)
    content = answer.get("content") if isinstance(answer.get("content"), dict) else {}
    note = content.get("note")
    note = note.strip() if isinstance(note, str) else ""
    if answer.get("action") != "accept" or content.get("answer") not in ("yes", "change"):
        return "redhanded: the user did not confirm the goal; it was not saved. Ask the user how to go on."
    if content["answer"] == "change" or note:
        return ("redhanded: the user wants the goal changed; it was not saved. Their words: {}\nRevise the goal and "
                "propose it again.".format(note or "(none: ask what is missing)"))
    results = evaluate(root, goal)
    for point, result in zip(goal["points"], results):
        point["before"] = result["status"]
    save_goal(root, goal)
    lines = ["redhanded: the user confirmed the goal. redhanded runs these checks itself when you stop. Do not "
             "change the check files. If a point cannot be reached, or you need the user, call report_obstacle: "
             "you may then stop, and no check has to be bent."]
    for number, (point, result) in enumerate(zip(goal["points"], results), 1):
        if result["status"] == "ok":
            lines.append("Point {} already passes before the work, so its check proves little. If the point is new "
                         "work, write a stricter check and propose the goal again.".format(number))
    return "\n".join(lines)


def add_obstacle(cwd: Path, raw: Dict[str, Any]) -> str:
    root = repo_root(cwd)
    goal = load_goal(root)
    if goal is None:
        return "redhanded: there is no confirmed goal."
    number = raw.get("point")
    if not isinstance(number, int) or isinstance(number, bool) or not 1 <= number <= len(goal["points"]):
        raise GoalError("point must be a number from 1 to {}".format(len(goal["points"])))
    goal["obstacles"][str(number - 1)] = _line(raw.get("reason"), "reason")
    save_goal(root, goal)
    return ("redhanded: noted. You may stop. The report will say that point {} is not reached, with your reason. "
            "Tell the user the same.".format(number))


def stop_answer(root: Path, stop_hook_active: bool, may_close: bool) -> Dict[str, str]:
    """The goal's part of the Stop hook. {} without a goal.

    Blocks while a point is unmet and the agent named no obstacle, at most MAX_BLOCKS times in a
    row. A point that was already reported as not reached does not block a later stop again.
    `may_close` is False while the test check blocks: a goal is not reached by cheating on tests.
    """
    goal = load_goal(root)
    if goal is None:
        return {}
    results = evaluate(root, goal)
    text = report(goal, results)
    missing = unmet(results)
    if not missing:
        if may_close:
            drop_goal(root)
        return {"systemMessage": text}
    if not stop_hook_active:
        goal["blocks"] = 0
    open_points = [i for i in missing if str(i) not in goal["obstacles"]]
    known = not stop_hook_active and set(open_points) <= set(goal["reported"])
    if open_points and not known and goal["blocks"] < MAX_BLOCKS:
        goal["blocks"] += 1
        save_goal(root, goal)
        details = ["Point {}: {}\nCheck: {}\n{}".format(
            i + 1, goal["points"][i]["text"], goal["points"][i]["command"], results[i]["output"]) for i in open_points]
        return {"decision": "block", "reason": text + "\n\n" + "\n\n".join(details) + (
            "\n\nThe goal the user confirmed is not reached. Keep working on it. If a point cannot be reached, or "
            "you need the user, call report_obstacle and stop. Do not change the checks.")}
    goal.update(blocks=0, obstacles={}, reported=missing)  # an obstacle counts for one stop
    save_goal(root, goal)
    return {"systemMessage": text}


def merge_answers(check: Dict[str, str], goal: Dict[str, str]) -> Dict[str, str]:
    """One hook answer from both parts. A block wins, and nothing either part said is lost."""
    texts = [a.get("reason") or a.get("systemMessage") or "" for a in (goal, check)]
    text = "\n\n".join(t for t in texts if t)
    if "decision" in check or "decision" in goal:
        return {"decision": "block", "reason": text}
    return {"systemMessage": text} if text else {}
