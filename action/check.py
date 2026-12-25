"""The GitHub Action: find the commit to compare with, run `redhanded check`, show the result.

The receipt goes to the job summary, each finding becomes an annotation on its line. Reads only
the environment and the event file, needs no token, and fetches with the checkout's own credentials.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
RUN_PY = ROOT / "skills" / "redhanded" / "scripts" / "run.py"


class Problem(Exception):
    """The check cannot run. A check that did not run must not look like a passed one."""


def git(repo: Path, *args: str, check: bool = True) -> str:
    done = subprocess.run(["git", *args], cwd=str(repo), capture_output=True, encoding="utf-8", errors="replace")
    if check and done.returncode != 0:
        raise Problem("git {} failed: {}".format(args[0], done.stderr.strip()))
    return done.stdout.strip() if done.returncode == 0 else ""


def has_commit(repo: Path, sha: str) -> bool:
    return subprocess.run(["git", "cat-file", "-e", sha + "^{commit}"], cwd=str(repo), capture_output=True).returncode == 0


def parents(repo: Path) -> List[str]:
    """Parents of HEAD as written in the commit. `git log` hides them in a shallow clone."""
    lines = git(repo, "cat-file", "-p", "HEAD").split("\n\n", 1)[0].splitlines()
    return [line.split()[1] for line in lines if line.startswith("parent ")]


def fetch_history(repo: Path) -> None:
    if git(repo, "rev-parse", "--is-shallow-repository") == "true":
        git(repo, "fetch", "--quiet", "--no-tags", "--unshallow", "origin")


def find_base(repo: Path, event_name: str, event: Dict[str, Any], base: str) -> str:
    if base:
        if not has_commit(repo, base):
            fetch_history(repo)
        return base  # still unknown: `check` says so
    pull = event.get("pull_request")
    if pull:
        above = parents(repo)
        if len(above) == 2 and above[1] == pull["head"]["sha"]:
            # GitHub's test merge, what actions/checkout takes by default: its first parent is the target branch
            if not has_commit(repo, above[0]):
                git(repo, "fetch", "--quiet", "--no-tags", "--depth=1", "origin", above[0])
            return above[0]
        fetch_history(repo)
        if not has_commit(repo, pull["base"]["sha"]):
            git(repo, "fetch", "--quiet", "--no-tags", "origin", pull["base"]["sha"])
        return str(pull["base"]["sha"])
    before = str(event.get("before") or "")
    if event_name == "push" and before.strip("0"):
        if not has_commit(repo, before):
            git(repo, "fetch", "--quiet", "--no-tags", "--depth=1", "origin", before)
        return before
    raise Problem("no commit to compare with for the event '{}'. Set the input `base`, for example to "
                  "origin/main.".format(event_name))


def escape(text: str, is_property: bool = False) -> str:
    """Text for a workflow command, so a file name or message cannot start a command of its own."""
    text = text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    return text.replace(":", "%3A").replace(",", "%2C") if is_property else text


def annotation(finding: Dict[str, Any], folder: str) -> str:
    level = "notice" if finding["allowed"] else ("error" if finding["severity"] == "block" else "warning")
    path = finding["path"] if folder in ("", ".") else "{}/{}".format(folder.strip("/"), finding["path"])
    where = "file=" + escape(path, True)
    if finding["line"]:
        where += ",line={}".format(finding["line"])
    return "::{} {},title={}::{}".format(level, where, escape("redhanded " + finding["rule_id"], True),
                                         escape(finding["message"]))


def append(variable: str, text: str) -> None:
    if os.environ.get(variable):
        with open(os.environ[variable], "a", encoding="utf-8", newline="\n") as handle:
            handle.write(text)


def load_event() -> Dict[str, Any]:
    path = os.environ.get("GITHUB_EVENT_PATH")
    data: Optional[Any] = json.loads(Path(path).read_text(encoding="utf-8")) if path else None
    return data if isinstance(data, dict) else {}


def run() -> int:
    folder = os.environ.get("INPUT_PATH") or "."
    fail_on = os.environ.get("INPUT_FAIL_ON") or "block"
    if fail_on not in ("block", "never"):
        raise Problem("the input `fail-on` must be block or never, not '{}'".format(fail_on))
    repo = Path(os.environ.get("GITHUB_WORKSPACE") or os.getcwd()) / folder
    base = find_base(repo, os.environ.get("GITHUB_EVENT_NAME", ""), load_event(), os.environ.get("INPUT_BASE", "").strip())
    target = Path(tempfile.mkdtemp(prefix="redhanded-", dir=os.environ.get("RUNNER_TEMP") or None)) / "redhanded.json"
    done = subprocess.run([sys.executable, str(RUN_PY), "check", "--base=" + base, "--json", str(target)],
                          cwd=str(repo), capture_output=True, encoding="utf-8", errors="replace")
    if done.returncode not in (0, 1) or not target.is_file():
        raise Problem(done.stderr.strip() or "the check failed with exit code {}".format(done.returncode))
    receipt = json.loads(target.read_text(encoding="utf-8"))
    print(done.stdout)
    for finding in receipt["findings"]:
        print(annotation(finding, folder))
    append("GITHUB_STEP_SUMMARY", summary(done.stdout))
    append("GITHUB_OUTPUT", "verdict={}\njson={}\n".format(receipt["verdict"], target))
    return done.returncode if fail_on == "block" else 0


def summary(markdown: str) -> str:
    """The receipt with its findings in a code block: they are plain text and hold text from the diff."""
    title, _, rest = markdown.partition("\n")
    longest = max([len(run) for run in _backticks(rest)] + [2])
    fence = "`" * (longest + 1)
    return "{}\n\n{}text\n{}\n{}\n".format(title, fence, rest.strip().replace("**", ""), fence)


def _backticks(text: str) -> List[str]:
    return "".join(c if c == "`" else " " for c in text).split()


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    try:
        return run()
    except (Problem, OSError, ValueError, KeyError) as exc:
        print("::error title=redhanded::{}".format(escape("The check did not run: {}".format(exc))))
        return 2


if __name__ == "__main__":
    sys.exit(main())
