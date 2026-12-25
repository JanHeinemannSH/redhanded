"""What to compare with when HEAD is not where the saved baseline expects it.

- `after_switch`: another branch is checked out than when the baseline was saved. Compared with the
  baseline, everything the two branches differ in would look like the agent's work.
- `worktree_start`: a git worktree without a baseline, for example one that the agent made itself.
  Compared with HEAD, a cheat that is already committed there would be invisible.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

from .git import GitError, _run, commit_exists, commit_id, load_baseline, merge_base, state_dir

_MAX_REMOTE_TIPS = 500  # they go on one command line
_MAIN_REFS = ("refs/remotes/origin/HEAD", "refs/heads/main", "refs/heads/master",
              "refs/remotes/origin/main", "refs/remotes/origin/master")


@dataclass
class Start:
    """A commit to compare with instead of the baseline or HEAD, and how the receipt names it."""

    commit: str
    label: str
    note: Optional[str] = None


def _branch(root: Path) -> Optional[str]:
    """Full name of the branch that is checked out, None on a detached HEAD."""
    proc = _run(root, "symbolic-ref", "--quiet", "HEAD", check=False)
    return proc.stdout.strip() or None if proc.returncode == 0 else None


def _short(ref: Optional[str]) -> str:
    if ref is None:
        return "a detached HEAD"
    return ref[len("refs/heads/"):] if ref.startswith("refs/heads/") else ref


def _refs(root: Path, *args: str) -> Dict[str, str]:
    out = _run(root, "for-each-ref", "--sort=-committerdate", "--format=%(objectname) %(refname)", *args).stdout
    return {name: sha for sha, _, name in (line.partition(" ") for line in out.splitlines()) if name}


def _path(root: Path) -> Path:
    return state_dir(root) / "head-at-baseline.json"


def save_head(root: Path, baseline: str) -> None:
    """Remember the branch, its commit and where the other branches were when `baseline` was saved."""
    tips = _refs(root, "refs/heads")
    tips.update(_refs(root, "--count={}".format(_MAX_REMOTE_TIPS), "refs/remotes"))
    record = {"baseline": baseline, "head": commit_id(root, "HEAD"), "branch": _branch(root), "tips": tips}
    _path(root).write_text(json.dumps(record, sort_keys=True), encoding="utf-8")


def _load_head(root: Path) -> Optional[Dict[str, Any]]:
    """The record of `save_head`, None if there is none for the current baseline."""
    try:
        record = json.loads(_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError, GitError):
        return None
    if not isinstance(record, dict) or not isinstance(record.get("tips"), dict):
        return None
    return record if record.get("head") and record.get("baseline") == load_baseline(root) else None


def _is_ancestor(root: Path, older: str, newer: str) -> bool:
    return _run(root, "merge-base", "--is-ancestor", older, newer, check=False).returncode == 0


def after_switch(root: Path) -> Optional[Start]:
    """Where the current branch was when the baseline was saved, if another branch was checked out then.

    None means that the baseline itself is right: the branch is the same, or it is a new one that the
    agent made from it. A new branch only counts as another one if it starts at the tip of a branch
    that existed: starting it at an older commit would be a way to lose tests unseen.
    """
    record = _load_head(root)
    branch = _branch(root)
    if record is None or branch == record.get("branch"):
        return None
    head, tips = record["head"], record["tips"]
    start = tips.get(branch) if branch else None
    if start is None:
        known = list(dict.fromkeys(tips.values()))[:2 * _MAX_REMOTE_TIPS]
        proc = _run(root, "merge-base", "HEAD", head, *known, check=False)
        start = proc.stdout.strip() if proc.returncode == 0 else None
        if start not in known:
            return None
    if start == head or not commit_exists(root, start):
        return None
    old_branch = record.get("branch")
    note = None
    tip = commit_id(root, old_branch) if old_branch else None
    if tip and tip != head and not _is_ancestor(root, tip, "HEAD"):
        note = ("{0} has new commits since the baseline. They are not checked, because {1} is checked out now. "
                "To check them, check out {0} and run the check again.".format(_short(old_branch), _short(branch)))
    label = "{} as it was at the baseline, {}".format(_short(branch), start[:7])
    return Start(start, label, note)


def _is_linked_worktree(root: Path) -> bool:
    out = _run(root, "rev-parse", "--git-dir", "--git-common-dir", check=False).stdout.splitlines()
    if len(out) != 2:
        return False
    try:
        return (root / out[0]).resolve() != (root / out[1]).resolve()
    except OSError:
        return False


def worktree_start(root: Path) -> Optional[Start]:
    """Where the work in a linked worktree started: the commit it was created at (its first reflog entry).

    If the main branch was merged since, that merge base is the later start, so what others did on
    the main branch is not counted. Without a usable reflog it is the merge base with the main branch.
    None in the main checkout, and if nothing was committed since.
    """
    head = commit_id(root, "HEAD")
    if head is None or not _is_linked_worktree(root):
        return None
    log = _run(root, "log", "-g", "--format=%H", "HEAD", "--", check=False).stdout.split()
    start = log[-1] if log and _is_ancestor(root, log[-1], head) else None
    branch = _branch(root)
    own = {branch, "refs/remotes/origin/" + _short(branch)} if branch else set()
    refs: List[str] = []
    for ref in _MAIN_REFS:  # origin/HEAD is a name for another ref
        target = _run(root, "symbolic-ref", "--quiet", ref, check=False).stdout.strip() or ref
        if target not in own and commit_id(root, target):
            refs.append(target)
    for ref in refs:
        fork = merge_base(root, ref)
        if fork and (start is None or _is_ancestor(root, start, fork)):
            start = fork
    if start is None or start == head:
        return None
    return Start(start, "{}, where this worktree started".format(start[:7]))
