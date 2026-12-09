from __future__ import annotations

import os
import re
import stat
import subprocess
from pathlib import Path
from typing import List, Optional, Tuple

from .model import FileChange

MAX_FILE_BYTES = 1_048_576  # files larger than this are skipped
_BINARY_REASON = "binary file"
_LARGE_REASON = "file larger than 1 MB"
_HUNK = re.compile(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@")


class GitError(Exception):
    pass


def _run(cwd: Path, *args: str, check: bool = True) -> "subprocess.CompletedProcess[str]":
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except FileNotFoundError:
        raise GitError("git executable not found")
    except OSError as exc:
        raise GitError("cannot run git in {}: {}".format(cwd, exc))
    if check and proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        raise GitError("git {} failed: {}".format(args[0], detail))
    return proc


def repo_root(cwd: Path) -> Path:
    try:
        proc = _run(cwd, "rev-parse", "--show-toplevel", check=False)
    except GitError as exc:
        if "executable not found" in str(exc):
            raise
        raise GitError("not a git repository")
    if proc.returncode != 0 or not proc.stdout.strip():
        raise GitError("not a git repository")
    return Path(proc.stdout.strip())


def _baseline_path(root: Path) -> Path:
    out = _run(root, "rev-parse", "--git-path", "redhanded/baseline").stdout.strip()
    path = Path(out)
    return path if path.is_absolute() else root / path


def save_baseline(root: Path) -> str:
    """Snapshot the working tree (tracked files) and remember it as the baseline."""
    head = _run(root, "rev-parse", "--verify", "--quiet", "HEAD", check=False)
    if head.returncode != 0:
        raise GitError("repository has no commits yet")
    sha = _run(root, "stash", "create").stdout.strip() or head.stdout.strip()
    path = _baseline_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(sha + "\n", encoding="utf-8")
    return sha


def load_baseline(root: Path) -> Optional[str]:
    try:
        text = _baseline_path(root).read_text(encoding="utf-8").strip()
    except (OSError, GitError):
        return None
    return text or None


def resolve_base(root: Path, base: Optional[str]) -> str:
    """Explicit `base` wins over the saved baseline, which wins over HEAD."""
    return base or load_baseline(root) or "HEAD"


def _parse_hunks(lines: List[str]) -> Tuple[List[Tuple[int, str]], List[Tuple[int, str]], bool]:
    """Parse one file's diff section into (added, removed, is_binary)."""
    added: List[Tuple[int, str]] = []
    removed: List[Tuple[int, str]] = []
    in_hunk = False
    old_no = new_no = 0
    for line in lines:
        if not in_hunk:
            if line.startswith("Binary files ") or line.startswith("GIT binary patch"):
                return [], [], True
        match = _HUNK.match(line)
        if match:
            in_hunk = True
            old_no, new_no = int(match.group(1)), int(match.group(2))
            continue
        if not in_hunk:
            continue
        if line.startswith("+"):
            added.append((new_no, line[1:]))
            new_no += 1
        elif line.startswith("-"):
            removed.append((old_no, line[1:]))
            old_no += 1
    return added, removed, False


def _name_status(root: Path, base: str) -> List[Tuple[str, Optional[str], str]]:
    """Tracked changes as (status, old_path, path), in `git diff` order."""
    out = _run(root, "diff", "--name-status", "-z", "--find-renames", base).stdout
    fields = out.split("\0")
    entries: List[Tuple[str, Optional[str], str]] = []
    i = 0
    while i < len(fields) and fields[i]:
        code = fields[i][0]
        if code in ("R", "C"):
            entries.append(("R", fields[i + 1], fields[i + 2]))
            i += 3
        else:
            status = code if code in ("A", "D") else "M"
            entries.append((status, None, fields[i + 1]))
            i += 2
    return entries


def _diff_sections(root: Path, base: str) -> List[List[str]]:
    out = _run(root, "diff", "--no-color", "--find-renames", "-U0", base).stdout
    sections: List[List[str]] = []
    for line in out.split("\n"):
        if line.startswith("diff --git "):
            sections.append([])
        elif sections:
            sections[-1].append(line)
    return sections


def _show(root: Path, base: str, path: str) -> Optional[str]:
    proc = _run(root, "show", "{}:{}".format(base, path), check=False)
    return proc.stdout if proc.returncode == 0 else None


def _old_size(root: Path, base: str, path: str) -> int:
    proc = _run(root, "cat-file", "-s", "{}:{}".format(base, path), check=False)
    try:
        return int(proc.stdout.strip())
    except ValueError:
        return 0


def _skipped(path: str, old_path: Optional[str], status: str, reason: str) -> FileChange:
    return FileChange(path, old_path, status, [], [], None, None, reason)


def _read_disk(root: Path, path: str):
    """Return (text, skip_reason) for a working-tree file."""
    full = root / path
    try:
        info = os.lstat(str(full))
        if not stat.S_ISREG(info.st_mode):
            return None, "not a regular file"
        if info.st_size > MAX_FILE_BYTES:
            return None, _LARGE_REASON
        data = full.read_bytes()
    except OSError as exc:
        return None, "unreadable: {}".format(exc.strerror or exc)
    if b"\0" in data:
        return None, _BINARY_REASON
    return data.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n"), None


def _tracked_change(
    root: Path,
    base: str,
    status: str,
    old_path: Optional[str],
    path: str,
    section: List[str],
) -> FileChange:
    added, removed, binary = _parse_hunks(section)
    if binary:
        return _skipped(path, old_path, status, _BINARY_REASON)
    if status == "D":
        if _old_size(root, base, path) > MAX_FILE_BYTES:
            return _skipped(path, old_path, status, _LARGE_REASON)
        return FileChange(path, old_path, status, added, removed, _show(root, base, path), None, None)
    new_text, reason = _read_disk(root, path)
    if reason:
        return _skipped(path, old_path, status, reason)
    old_text = _show(root, base, old_path or path) if status != "A" else None
    return FileChange(path, old_path, status, added, removed, old_text, new_text, None)


def _untracked_change(root: Path, path: str) -> FileChange:
    text, reason = _read_disk(root, path)
    if reason:
        return _skipped(path, None, "A", reason)
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    added = [(n, line) for n, line in enumerate(lines, start=1)]
    return FileChange(path, None, "A", added, [], None, text, None)


def collect_changes(root: Path, base: str) -> List[FileChange]:
    """Changes of the working tree versus `base`, including untracked files."""
    entries = _name_status(root, base)
    sections = _diff_sections(root, base)
    if len(entries) != len(sections):
        raise GitError("unexpected git diff output")
    changes = [
        _tracked_change(root, base, status, old_path, path, section)
        for (status, old_path, path), section in zip(entries, sections)
    ]
    seen = {c.path for c in changes}
    others = _run(root, "ls-files", "--others", "--exclude-standard", "-z").stdout
    for path in sorted(p for p in others.split("\0") if p):
        if path not in seen:
            changes.append(_untracked_change(root, path))
    return changes
