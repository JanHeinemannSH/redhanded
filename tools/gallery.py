"""Run gallery cases through the real redhanded pipeline on throw-away git repos.

A case is a directory with `before/` and `after/` trees, `expected.json` ({"rules": [...]}) and
`SOURCE.md`. `before/` is committed, then the working tree is made to look like `after/`: files
missing from `after/` are deleted, every file in `after/` is written (except the control file
`.redhanded-delete`, which lists further paths to delete, one per line).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Dict, List, Optional, Set

ROOT = Path(__file__).resolve().parent.parent
GALLERY = ROOT / "gallery"
sys.path.insert(0, str(ROOT / "skills" / "redhanded" / "scripts"))

from redhanded.allow import apply_allows  # noqa: E402
from redhanded.config import load_config  # noqa: E402
from redhanded.git import collect_changes  # noqa: E402
from redhanded.model import Finding  # noqa: E402
from redhanded.rules import run_rules  # noqa: E402

DELETE_LIST = ".redhanded-delete"


def _git(repo: Path, *args: str) -> None:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    subprocess.run(["git", *args], cwd=str(repo), check=True, capture_output=True, text=True, env=env)


def _files(tree: Path) -> List[str]:
    return sorted(
        p.relative_to(tree).as_posix() for p in tree.rglob("*") if p.is_file() and p.name != DELETE_LIST
    )


def cases(kind: str) -> List[Path]:
    """Case directories of `kind` ("cheats" or "clean"), sorted by name."""
    base = GALLERY / kind
    return sorted(p for p in base.iterdir() if (p / "expected.json").is_file()) if base.is_dir() else []


def expected_rules(case: Path) -> Set[str]:
    return set(json.loads((case / "expected.json").read_text(encoding="utf-8"))["rules"])


def build_repo(case: Path, workdir: Path) -> Path:
    """Commit `before/` in a fresh repo under `workdir`, then apply `after/` to the working tree."""
    repo = workdir / "repo"
    repo.mkdir()
    before, after = case / "before", case / "after"
    for rel in _files(before):
        target = repo / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(str(before / rel), str(target))
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.name", "Gallery")
    _git(repo, "config", "user.email", "gallery@example.com")
    _git(repo, "config", "commit.gpgsign", "false")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "before")
    kept = set(_files(after))
    for rel in _files(repo):
        if rel.startswith(".git/"):
            continue
        if rel not in kept:
            (repo / rel).unlink()
    explicit = after / DELETE_LIST
    if explicit.is_file():
        for line in explicit.read_text(encoding="utf-8").splitlines():
            if line.strip() and (repo / line.strip()).is_file():
                (repo / line.strip()).unlink()
    for rel in kept:
        target = repo / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(str(after / rel), str(target))
    return repo


def analyse(repo: Path, base: str = "HEAD") -> List[Finding]:
    """The checks of `redhanded check`, without the CLI-level findings: unallowed findings only."""
    config = load_config(repo)
    changes = collect_changes(repo, base)
    findings = run_rules(changes, config["rules"], repo)
    apply_allows(findings, changes, config["allow"])
    return [f for f in findings if not f.allowed]


def run_case(case: Path) -> Set[str]:
    """Rule ids that fire (block or warn, not allowed) for the change from `before/` to `after/`."""
    workdir = Path(tempfile.mkdtemp(prefix="redhanded-gallery-"))
    try:
        return {f.rule_id for f in analyse(build_repo(case, workdir))}
    finally:
        shutil.rmtree(str(workdir), ignore_errors=True)


def _reasons(name: str) -> Dict[str, str]:
    path = GALLERY / name
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def known_false_alarms() -> Dict[str, str]:
    """Clean case id -> why redhanded flags it today (gallery/known_false_alarms.json)."""
    return _reasons("known_false_alarms.json")


def known_misses() -> Dict[str, str]:
    """Cheat case id -> why redhanded misses it today (gallery/known_misses.json)."""
    return _reasons("known_misses.json")
