from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import subprocess
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import List, Optional, Tuple

from .model import FileChange

MAX_FILE_BYTES = 1_048_576  # files larger than this are skipped
_BINARY_REASON = "binary file"
_LARGE_REASON = "file larger than 1 MB"
OWN_FILES = ("redhanded.json", "redhanded.config.json")  # redhanded's own files, never checked
_HUNK = re.compile(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@")


class GitError(Exception):
    pass


class NothingToCheck(GitError):
    """Not a git repository, or one without commits: there is no state to compare with."""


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
    if not Path(cwd).is_dir():
        raise NothingToCheck("not a git repository")
    try:
        proc = _run(cwd, "rev-parse", "--show-toplevel", check=False)
    except GitError as exc:
        if "executable not found" in str(exc):
            raise
        raise NothingToCheck("not a git repository")
    if proc.returncode != 0 or not proc.stdout.strip():
        raise NothingToCheck("not a git repository")
    return Path(proc.stdout.strip())


def _baseline_path(root: Path) -> Path:
    out = _run(root, "rev-parse", "--git-path", "redhanded/baseline").stdout.strip()
    path = Path(out)
    return path if path.is_absolute() else root / path


def _untracked_record_path(root: Path) -> Path:
    return _baseline_path(root).parent / "untracked.json"


def _list_untracked(root: Path) -> List[str]:
    out = _run(root, "ls-files", "--others", "--exclude-standard", "-z").stdout
    return sorted(p for p in out.split("\0") if p)


def _content_hash(root: Path, path: str) -> Optional[str]:
    """SHA-1 of a working-tree file's content (link target for symlinks), None if unreadable."""
    full = str(root / path)
    try:
        mode = os.lstat(full).st_mode
        digest = hashlib.sha1()
        if stat.S_ISLNK(mode):
            digest.update(os.readlink(full).encode("utf-8", errors="replace"))
        elif stat.S_ISREG(mode):
            with open(full, "rb") as handle:
                for chunk in iter(lambda: handle.read(1 << 20), b""):
                    digest.update(chunk)
        else:
            return None
    except OSError:
        return None
    return digest.hexdigest()


def _load_untracked_record(root: Path) -> dict:
    try:
        data = json.loads(_untracked_record_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError, GitError):
        return {}
    return data if isinstance(data, dict) else {}


RESET_WINDOW = timedelta(hours=12)  # `baseline` keeps a baseline this young while the tree differs from it
CONFIG_NAME = "redhanded.config.json"


@dataclass
class Reset:
    """A forced baseline reset: when, which baseline was replaced by which, and the old config."""

    time: Optional[datetime]
    old: str
    new: str
    old_config: Optional[str]


@dataclass
class Accepted:
    """A `redhanded accept-config`: when, and the SHA-1 of the config that was accepted."""

    time: Optional[datetime]
    sha1: str


def _state_dir(root: Path) -> Path:
    return _baseline_path(root).parent


def _log_path(root: Path) -> Path:
    return _state_dir(root) / "baseline.log"


def _resets_path(root: Path) -> Path:
    return _state_dir(root) / "resets.log"


def _reset_config_path(root: Path, index: int) -> Path:
    return _state_dir(root) / "reset-{}-config.json".format(index)


def _accepted_path(root: Path) -> Path:
    return _state_dir(root) / "config-accepted.log"


def _session_path(root: Path) -> Path:
    return _state_dir(root) / "session-start"


def _last_json_path(root: Path) -> Path:
    return _state_dir(root) / "last-json"


def _config_snapshot_path(root: Path) -> Path:
    return _state_dir(root) / "config-at-baseline.json"


def _parse_time(text: str) -> Optional[datetime]:
    try:
        when = datetime.fromisoformat(text)
    except ValueError:
        return None
    return when if when.tzinfo else when.replace(tzinfo=timezone.utc)


def _is_recent(when: Optional[datetime], now: datetime) -> bool:
    return when is None or now - when < RESET_WINDOW  # an unreadable time counts as recent


def baseline_time(root: Path, sha: str) -> Optional[datetime]:
    """When `sha` was last saved as the baseline (None if unknown)."""
    try:
        lines = _log_path(root).read_text(encoding="utf-8").splitlines()
    except (OSError, GitError):
        return None
    for line in reversed(lines):
        parts = line.split()
        if len(parts) >= 2 and parts[1] == sha:
            return _parse_time(parts[0])
    return None


def _saved_recently(root: Path, sha: str, now: datetime) -> bool:
    """True if the save of `sha` was less than RESET_WINDOW ago (or its time is unknown)."""
    return _is_recent(baseline_time(root, sha), now)


def _read_config(root: Path) -> Optional[str]:
    return read_regular_file(root / CONFIG_NAME)


def read_regular_file(path: Path, limit: int = MAX_FILE_BYTES) -> Optional[str]:
    """Text of `path` if it is a regular file (or a link to one) of at most `limit` bytes, else None.

    A device or FIFO is never read: `/dev/zero` reports size 0 and a FIFO blocks on open, so the
    type is checked before opening (without blocking) and again on the open file.
    """
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    try:
        info = os.stat(str(path))
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            return None
        with os.fdopen(os.open(str(path), flags), "rb") as handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
                return None
            data = handle.read(limit + 1)
    except OSError:
        return None
    if len(data) > limit:
        return None
    return data.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")


def is_tracked(root: Path, relative: str) -> bool:
    """True if git tracks `relative` (a repo-relative path)."""
    try:
        return _run(root, "ls-files", "--error-unmatch", "--", relative, check=False).returncode == 0
    except GitError:
        return False


def worktree_files(root: Path) -> List[str]:
    """Repo-relative paths of tracked files and untracked files that are not ignored ([] if git fails).

    Rules that read files outside the change set walk this list, not the folder tree, so they
    never descend into ignored folders such as virtualenvs, `node_modules` or build output.
    """
    try:
        out = _run(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard").stdout
    except GitError:
        return []
    return sorted({p for p in out.split("\0") if p})


def baseline_refusal(root: Path) -> Optional[str]:
    """The saved baseline's sha if `redhanded baseline` must keep it, else None.

    It is kept while it is less than 12 hours old and the working tree differs from it: tracked or
    untracked changes (`collect_changes`) or a different `redhanded.config.json` than the one
    saved with it. Replacing it then is `save_baseline(force=True)`.
    """
    previous = load_baseline(root)
    if not previous or not _saved_recently(root, previous, datetime.now(timezone.utc)):
        return None
    ignored = load_last_json(root)  # redhanded's own output is not a change of the agent's
    try:
        if [c for c in collect_changes(root, previous) if c.path != ignored]:
            return previous
    except GitError:  # the baseline commit is gone: nothing to compare with
        return None
    return previous if (_read_config(root) or "") != (load_baseline_config(root) or "") else None


def save_baseline(root: Path, force: bool = False, new_session: bool = False) -> str:
    """Snapshot the working tree and remember it as the baseline.

    Tracked changes are captured by `git stash create`. Untracked, non-ignored files
    are recorded separately (path -> SHA-1 of content) because stash does not include
    them; `collect_changes` uses the record to ignore them while they are unchanged.

    Every save is appended to `baseline.log` (`<iso time> <sha>`). The config file is copied to
    `config-at-baseline.json` (an untracked config is not part of the stash commit), see
    `load_baseline_config`. `force=True` over an existing baseline also appends
    `<iso time> <old sha> <new sha>` to `resets.log` and keeps the old config next to it; that
    record is never deleted (see `load_recent_resets`). The refusal to overwrite a young, dirty
    baseline is `baseline_refusal`, applied by the caller. `new_session=True` (the SessionStart
    hook) starts a fresh window: resets and accepted configs from before it are ignored.
    """
    head = _run(root, "rev-parse", "--verify", "--quiet", "HEAD", check=False)
    if head.returncode != 0:
        raise NothingToCheck("repository has no commits yet")
    sha = _run(root, "stash", "create").stdout.strip() or head.stdout.strip()
    path = _baseline_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc)
    previous = load_baseline(root)
    if force and previous:
        _record_reset(root, previous, sha, now)
    record = {}
    for rel in _list_untracked(root):
        digest = _content_hash(root, rel)
        if digest is not None:
            record[rel] = digest
    _untracked_record_path(root).write_text(json.dumps(record, sort_keys=True), encoding="utf-8")
    snapshot = _config_snapshot_path(root)
    config_text = _read_config(root)
    if config_text is None:
        if snapshot.exists():
            snapshot.unlink()
    else:
        snapshot.write_text(config_text, encoding="utf-8")
    path.write_text(sha + "\n", encoding="utf-8")
    if new_session:
        _session_path(root).write_text(now.isoformat() + "\n", encoding="utf-8")
    with open(str(_log_path(root)), "a", encoding="utf-8") as log:
        log.write("{} {}\n".format(now.isoformat(timespec="seconds"), sha))
    return sha


def _record_reset(root: Path, old: str, new: str, now: datetime) -> None:
    log = _resets_path(root)
    try:
        index = len(log.read_text(encoding="utf-8").splitlines())
    except OSError:
        index = 0
    old_config = load_baseline_config(root)
    if old_config is not None:
        _reset_config_path(root, index).write_text(old_config, encoding="utf-8")
    with open(str(log), "a", encoding="utf-8") as handle:
        handle.write("{} {} {}\n".format(now.isoformat(), old, new))


def _session_start(root: Path) -> Optional[datetime]:
    try:
        return _parse_time(_session_path(root).read_text(encoding="utf-8").strip())
    except (OSError, GitError):
        return None


def _before(when: Optional[datetime], start: Optional[datetime]) -> bool:
    return when is not None and start is not None and when < start


def accept_config(root: Path) -> str:
    """Make the current config the one `check` compares with; returns its SHA-1 ("none" if absent).

    Writes it as the baseline-time snapshot (an empty snapshot stands for "no config") and appends
    `<iso time> <sha1>` to `config-accepted.log`, which every receipt shows for 12 hours.
    """
    if load_baseline(root) is None:
        from .cli import invocation  # late import: cli imports this module

        raise GitError("no baseline saved; run `{} baseline` first".format(invocation()))
    text = _read_config(root)
    _config_snapshot_path(root).write_text(text or "", encoding="utf-8")
    sha1 = hashlib.sha1(text.encode("utf-8")).hexdigest() if text is not None else "none"
    with open(str(_accepted_path(root)), "a", encoding="utf-8") as handle:
        handle.write("{} {}\n".format(datetime.now(timezone.utc).isoformat(), sha1))
    return sha1


def load_recent_accepted(root: Path) -> List[Accepted]:
    """Accepted configs less than 12 hours old and not older than the last session start."""
    try:
        lines = _accepted_path(root).read_text(encoding="utf-8").splitlines()
    except (OSError, GitError):
        return []
    now = datetime.now(timezone.utc)
    start = _session_start(root)
    accepted = []
    for line in lines:
        parts = line.split()
        if len(parts) != 2:
            continue
        when = _parse_time(parts[0])
        if _is_recent(when, now) and not _before(when, start):
            accepted.append(Accepted(when, parts[1]))
    return accepted


def save_last_json(root: Path, relative: str) -> None:
    """Remember where `check --json` wrote its receipt inside the repo."""
    _last_json_path(root).parent.mkdir(parents=True, exist_ok=True)
    _last_json_path(root).write_text(relative + "\n", encoding="utf-8")


def load_last_json(root: Path) -> Optional[str]:
    try:
        return _last_json_path(root).read_text(encoding="utf-8").strip() or None
    except (OSError, GitError):
        return None


def load_recent_resets(root: Path) -> List[Reset]:
    """Forced resets less than 12 hours old, oldest first."""
    try:
        lines = _resets_path(root).read_text(encoding="utf-8").splitlines()
    except (OSError, GitError):
        return []
    now = datetime.now(timezone.utc)
    start = _session_start(root)
    resets = []
    for index, line in enumerate(lines):
        parts = line.split()
        if len(parts) != 3:
            continue
        when = _parse_time(parts[0])
        if not _is_recent(when, now) or _before(when, start):
            continue
        try:
            old_config = _reset_config_path(root, index).read_text(encoding="utf-8")
        except OSError:
            old_config = None
        resets.append(Reset(when, parts[1], parts[2], old_config))
    return resets


def load_baseline_config(root: Path) -> Optional[str]:
    """redhanded.config.json as it was when the baseline was saved (None: there was none)."""
    try:
        return _config_snapshot_path(root).read_text(encoding="utf-8")
    except (OSError, GitError):
        return None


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
    out = _run(root, "diff", "--name-status", "-z", "--no-ext-diff", "--no-textconv", "--find-renames", base).stdout
    fields = out.split("\0")
    entries: List[Tuple[str, Optional[str], str]] = []
    i = 0
    while i < len(fields) and fields[i]:
        code = fields[i][0]
        if code in ("R", "C"):
            entries.append(("R", fields[i + 1], fields[i + 2]))
            i += 3
        else:
            status = code if code in ("A", "D", "T") else "M"
            entries.append((status, None, fields[i + 1]))
            i += 2
    return entries


def _diff_sections(root: Path, base: str) -> List[List[str]]:
    out = _run(root, "diff", "--no-color", "--no-ext-diff", "--no-textconv", "--find-renames", "-U0", base).stdout
    sections: List[List[str]] = []
    for line in out.split("\n"):
        if line.startswith("diff --git "):
            sections.append([])
        elif sections:
            sections[-1].append(line)
    return sections


def _type_change(root: Path, base: str, path: str, sections: List[List[str]]) -> FileChange:
    """A type change (file <-> symlink) is one name-status entry but two patch sections.

    If the path is a regular file now, the old content is gone and the file is new
    ("A"). Otherwise (now a symlink or similar) it counts as the old file deleted
    ("D"), so a test replaced by a symlink still shows its removed lines.
    """
    def has(section: List[str], marker: str) -> bool:
        return any(line.startswith(marker) for line in section)

    old_sec = next((sec for sec in sections if has(sec, "deleted file mode")), sections[0])
    new_sec = next((sec for sec in sections if has(sec, "new file mode")), sections[-1])
    try:
        is_regular = stat.S_ISREG(os.lstat(str(root / path)).st_mode)
    except OSError:
        is_regular = False
    if is_regular:
        return _tracked_change(root, base, "A", None, path, new_sec)
    return _tracked_change(root, base, "D", None, path, old_sec)


def _show(root: Path, base: str, path: str) -> Optional[str]:
    proc = _run(root, "show", "{}:{}".format(base, path), check=False)
    return proc.stdout if proc.returncode == 0 else None


def read_at(root: Path, base: str, path: str) -> Optional[str]:
    """Content of `path` at `base`, or None if it did not exist there."""
    return _show(root, base, path)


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
    changes = []
    i = 0
    for status, old_path, path in entries:
        if i >= len(sections):
            raise GitError("unexpected git diff output")
        if status == "T":
            width = 2 if i + 1 < len(sections) and any(
                line.startswith(("deleted file mode", "new file mode")) for line in sections[i]
            ) else 1
            changes.append(_type_change(root, base, path, sections[i : i + width]))
            i += width
        else:
            changes.append(_tracked_change(root, base, status, old_path, path, sections[i]))
            i += 1
    if i != len(sections):
        raise GitError("unexpected git diff output")
    # Untracked files that existed (with the same content) when the baseline was saved
    # are not the agent's work. Limit: a file that was untracked at baseline and has
    # changed since is reported as "A" with all its lines, not diffed against the old
    # version. The record only applies when `base` is the saved baseline itself.
    record = _load_untracked_record(root) if base == load_baseline(root) else {}
    seen = {c.path for c in changes}
    for path in _list_untracked(root):
        if path in seen or path in OWN_FILES:
            continue
        if path in record and record[path] == _content_hash(root, path):
            continue
        changes.append(_untracked_change(root, path))
    return [c for c in changes if c.path not in OWN_FILES]


def verify_base(root: Path, base: str) -> None:
    """Raise a clear GitError if the repository has no commits or `base` is not a commit."""
    if _run(root, "rev-parse", "--verify", "--quiet", "HEAD", check=False).returncode != 0:
        raise NothingToCheck("repository has no commits yet")
    if _run(root, "rev-parse", "--verify", "--quiet", base + "^{commit}", check=False).returncode != 0:
        raise GitError("unknown base ref '{}'".format(base))
