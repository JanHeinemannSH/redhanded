from __future__ import annotations

import difflib
import hashlib
import json
import os
import re
import stat
import subprocess
import time
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from .model import FileChange, Finding
from .testfiles import is_test_file, language_of

MAX_FILE_BYTES = 1_048_576  # files larger than this are skipped
_BINARY_REASON = "binary file"
_LARGE_REASON = "file larger than 1 MB"
_HUNK = re.compile(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@")
_LONE_CR = re.compile(r"\r(?!\n)")
BASELINE_REF = "refs/redhanded/baseline"  # keeps the baseline commit reachable, so gc cannot drop it
# Git config that would change the shape of `git diff` output; every diff call overrides it.
_DIFF_PIN = (
    "-c", "diff.submodule=short", "-c", "diff.noprefix=false", "-c", "diff.mnemonicPrefix=false",
    "-c", "core.quotePath=true", "-c", "diff.relative=false", "-c", "diff.interHunkContext=0",
    "-c", "diff.ignoreSubmodules=none", "-c", "diff.context=0",
)
_DIFF_FLAGS = (
    "--no-color", "--no-ext-diff", "--no-textconv", "--submodule=short", "--ignore-submodules=none",
    "--text",  # a `-diff` / `binary` attribute must not turn a text change into "Binary files differ"
    "--find-renames",
)
_NOT_GIT_ENV = ("GIT_DIFF_OPTS", "GIT_EXTERNAL_DIFF", "GIT_REPLACE_REF_BASE")
# Config that would make git trust something other than the files on the disk: a stale stat cache
# (fsmonitor, a lenient core.checkStat / core.trustctime, ignoreStat) or a cached untracked listing.
_GIT_PIN = (
    "-c", "core.fsmonitor=false", "-c", "core.checkStat=default", "-c", "core.trustctime=true",
    "-c", "core.untrackedCache=false", "-c", "core.ignoreStat=false",
)
_GONE = "-"  # record value of a flagged file that was missing from the disk
_PATHS = "surrogateescape"  # NUL-separated paths: bytes that are not UTF-8 survive as lone surrogates


class GitError(Exception):
    pass


class NothingToCheck(GitError):
    """Not a git repository, or one without commits: there is no state to compare with."""


def _git_env() -> Dict[str, str]:
    env = {key: value for key, value in os.environ.items() if key not in _NOT_GIT_ENV}
    env["GIT_NO_REPLACE_OBJECTS"] = "1"  # `git replace` must not rewrite the baseline commit or a blob
    env["GIT_OPTIONAL_LOCKS"] = "0"  # a check never rewrites the user's index
    return env


def _run_bytes(cwd: Path, *args: str, input_bytes: Optional[bytes] = None) -> "subprocess.CompletedProcess[bytes]":
    try:
        return subprocess.run(
            ["git", *_GIT_PIN, *args], cwd=str(cwd), capture_output=True, input=input_bytes, env=_git_env())
    except FileNotFoundError:
        raise GitError("git executable not found")
    except OSError as exc:
        raise GitError("cannot run git in {}: {}".format(cwd, exc))


def _run(
    cwd: Path,
    *args: str,
    check: bool = True,
    errors: str = "replace",
    raw: bool = False,
    input_text: Optional[str] = None,
) -> "subprocess.CompletedProcess[str]":
    """Run git; the result's stdout and stderr are text.

    Line endings are translated to "\\n" like a text-mode pipe does, unless `raw` (output with
    NUL-separated paths, and file content whose carriage returns matter). `errors` is how bytes that
    are not UTF-8 are decoded. Every call runs with replace refs off and with the config that makes
    git trust a stat cache pinned (`_GIT_PIN`).
    """
    done = _run_bytes(
        cwd, *args, input_bytes=input_text.encode("utf-8", "surrogateescape") if input_text is not None else None)

    def text(data: bytes) -> str:
        decoded = data.decode("utf-8", errors=errors)
        return decoded if raw else decoded.replace("\r\n", "\n").replace("\r", "\n")

    proc = subprocess.CompletedProcess(done.args, done.returncode, text(done.stdout), text(done.stderr))
    if check and proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        command = next((a for a in args if not a.startswith("-") and "=" not in a), args[0])
        raise GitError("git {} failed: {}".format(command, detail))
    return proc


def _git_marker_above(cwd: Path) -> Optional[Path]:
    """The nearest folder at or above `cwd` that has a `.git` (folder or `gitdir:` file), else None."""
    try:
        here = Path(cwd).resolve()
    except OSError:
        here = Path(cwd)
    for folder in (here, *here.parents):
        try:
            if (folder / ".git").exists():
                return folder
        except OSError:
            continue
    return None


def _contains(folder: Path, inner: Path) -> bool:
    try:
        Path(inner).resolve().relative_to(Path(folder).resolve())
    except ValueError:
        return False
    except OSError:
        return True  # cannot tell: do not turn an odd path into an alarm
    return True


def _same_folder(one: Path, other: Path) -> bool:
    try:
        return one.resolve() == other.resolve()
    except OSError:
        return True


def repo_root(cwd: Path) -> Path:
    """The work tree root of the repository `cwd` is in.

    Raises NothingToCheck only where there is no repository at all. A folder that has a `.git` but
    that git does not treat as a work tree (`core.bare = true`, `core.worktree` pointing elsewhere,
    an untrusted owner) is a GitError: a check that cannot run must not look like a clean one.
    """
    if not Path(cwd).is_dir():
        raise NothingToCheck("not a git repository")
    proc = _run(cwd, "rev-parse", "--show-toplevel", check=False)
    top = proc.stdout.strip()
    if proc.returncode == 0 and top:
        marker = _git_marker_above(Path(cwd))
        if not _contains(Path(top), Path(cwd)) or (marker is not None and not _same_folder(marker, Path(top))):
            raise GitError(
                "git reports the work tree {} for {}, which is not the folder that holds the .git{} "
                "(core.worktree set to another folder?)".format(top, cwd, " ({})".format(marker) if marker else ""))
        return Path(top)
    marker = _git_marker_above(Path(cwd))
    if marker is None:
        raise NothingToCheck("not a git repository")
    detail = (proc.stderr or proc.stdout).strip().splitlines()
    raise GitError("{} has a .git, but git does not treat {} as a work tree (core.bare = true, a core.worktree "
                   "elsewhere or an untrusted owner?){}".format(marker, cwd, ": " + detail[0] if detail else ""))


@lru_cache(maxsize=64)
def _baseline_path(root: Path) -> Path:
    """Where the saved baseline lives. Asked for many times per check, so git is asked once."""
    out = _run(root, "rev-parse", "--git-path", "redhanded/baseline").stdout.strip()
    path = Path(out)
    return path if path.is_absolute() else root / path


def _untracked_record_path(root: Path) -> Path:
    return _baseline_path(root).parent / "untracked.json"


def _untracked_tests_path(root: Path) -> Path:
    return _baseline_path(root).parent / "untracked-tests.json"


_TEST_CONFIG_NAMES = {
    "conftest.py", "pytest.ini", "pyproject.toml", "setup.cfg", "tox.ini", ".coveragerc", "package.json",
    "dbt_project.yml",
}
_TEST_CONFIG_PREFIXES = (
    "jest.config.", "vitest.config.", ".nycrc", ".c8rc", ".mocharc", "playwright.config.", "cypress.config.",
    "karma.conf.",
)
# Folders the test runners skip by default (pytest `norecursedirs`, jest `node_modules`) or that hold
# installed packages: ignored files in them are not the agent's tests.
_SKIPPED_DIRS = {"node_modules", "build", "dist", "venv", "site-packages", "__pycache__", "CVS", "_darcs", "{arch}"}


def is_test_config_path(path: str) -> bool:
    """True if `path` is a test runner's config file (pytest, tox, coverage, jest, vitest, ...)."""
    name = path.replace("\\", "/").rsplit("/", 1)[-1]
    return name in _TEST_CONFIG_NAMES or name.startswith(_TEST_CONFIG_PREFIXES) or name.endswith(".runsettings")


def _in_skipped_dir(path: str) -> bool:
    dirs = path.replace("\\", "/").split("/")[:-1]
    return any(d.startswith(".") or d in _SKIPPED_DIRS or d.endswith(".egg") for d in dirs)


IGNORED_WALK_SECONDS = 5.0  # the walk through ignored folders stops after this long


def _walk_ignored(root: Path, folder: str, found: List[str], deadline: float) -> None:
    """Append the test files and test configs below an ignored `folder` (repo-relative, no slash) to `found`.

    Folders the test runners skip (`_SKIPPED_DIRS`, dot folders) are not entered. One folder listing
    per folder, no git process: a repo with thousands of ignored folders stays fast.
    """
    stack = [folder]
    while stack:
        if time.monotonic() > deadline:
            return
        here = stack.pop()
        try:
            with os.scandir(str(root / here)) as entries:
                listing = list(entries)
        except OSError:
            continue
        for entry in listing:
            name = entry.name
            rel = here + "/" + name
            try:
                is_dir = entry.is_dir(follow_symlinks=False)
            except OSError:
                continue
            if is_dir:
                if not (name.startswith(".") or name in _SKIPPED_DIRS or name.endswith(".egg")):
                    stack.append(rel)
            elif is_test_file(rel) or is_test_config_path(rel):
                found.append(rel)


def _ignored_test_files(root: Path) -> List[str]:
    """Ignored (`.gitignore`, `.git/info/exclude`) files that are tests or test config.

    An agent could hide a `conftest.py` that skips tests behind an ignore pattern. Everything else
    that is ignored (build output, caches, virtualenvs) stays out. One git call lists the ignored
    files and folders; the folders are walked in Python.
    """
    try:
        out = _run(root, "ls-files", "--others", "--ignored", "--exclude-standard", "--directory", "-z",
                   errors=_PATHS, raw=True).stdout
    except GitError:
        return []
    deadline = time.monotonic() + IGNORED_WALK_SECONDS
    found: List[str] = []
    for entry in (p for p in out.split("\0") if p):
        if entry.endswith("/"):
            if not _in_skipped_dir(entry + "x"):
                _walk_ignored(root, entry.rstrip("/"), found, deadline)
        elif not _in_skipped_dir(entry) and (is_test_file(entry) or is_test_config_path(entry)):
            found.append(entry)
    return found


def _list_untracked(root: Path) -> List[str]:
    """Untracked files that are not ignored, plus ignored files that are tests or test config."""
    out = _run(root, "ls-files", "--others", "--exclude-standard", "-z", errors=_PATHS, raw=True).stdout
    paths = {p for p in out.split("\0") if p}
    paths.update(_ignored_test_files(root))
    return sorted(paths)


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


def _keeps_content(root: Path, path: str) -> bool:
    """Untracked files whose content the baseline keeps: tests, test config and dbt files. Other files
    (a `.env`, data) are only recorded by hash."""
    return is_test_file(path) or is_test_config_path(path) or language_of(path, root=root) == "dbt"


def _load_untracked_tests(root: Path) -> Dict[str, str]:
    """Path -> text of the untracked tests as they were when the baseline was saved ({} if there is none)."""
    try:
        data = json.loads(_untracked_tests_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError, GitError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {path: text for path, text in data.items() if isinstance(text, str)}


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
    source: str = "accept-config"  # "dialog": allows the user added in the ask-mode dialog


def state_dir(root: Path) -> Path:
    return _baseline_path(root).parent


def _log_path(root: Path) -> Path:
    return state_dir(root) / "baseline.log"


def _resets_path(root: Path) -> Path:
    return state_dir(root) / "resets.log"


def _reset_config_path(root: Path, index: int) -> Path:
    return state_dir(root) / "reset-{}-config.json".format(index)


def _accepted_path(root: Path) -> Path:
    return state_dir(root) / "config-accepted.log"


def _session_path(root: Path) -> Path:
    return state_dir(root) / "session-start"


def _last_json_path(root: Path) -> Path:
    return state_dir(root) / "last-json"


def _config_snapshot_path(root: Path) -> Path:
    return state_dir(root) / "config-at-baseline.json"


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


def commit_exists(root: Path, sha: str) -> bool:
    """True if `sha` names a commit in the repository."""
    return _run(root, "cat-file", "-e", sha + "^{commit}", check=False).returncode == 0


def is_plain_file(path: Path) -> bool:
    """True if `path` is a regular file with one link (not a symlink, directory, FIFO or hard link).

    redhanded writes `redhanded.json` only over such a file: a symlink or hard link could lead into
    `.git/redhanded/baseline`.
    """
    try:
        info = os.lstat(str(path))
    except OSError:
        return False
    return stat.S_ISREG(info.st_mode) and info.st_nlink == 1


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
        out = _run(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard", errors=_PATHS, raw=True).stdout
    except GitError:
        return []
    return sorted({p for p in out.split("\0") if p})


def baseline_refusal(root: Path) -> Optional[str]:
    """The saved baseline's sha if `redhanded baseline` must keep it, else None.

    After a switch to another branch, that branch as it was at the baseline takes its place.

    It is kept while it is less than 12 hours old and the working tree differs from it: tracked or
    untracked changes (`collect_changes`) or a different `redhanded.config.json` than the one
    saved with it. Replacing it then is `save_baseline(force=True)`.
    """
    from .moves import after_switch  # late import: moves imports this module

    previous = load_baseline(root)
    if not previous or not _saved_recently(root, previous, datetime.now(timezone.utc)):
        return None
    ignored = load_last_json(root)  # redhanded's own output is not a change of the agent's
    try:
        moved = after_switch(root)
        if [c for c in collect_changes(root, moved.commit if moved else previous, moved=bool(moved))
                if c.path != ignored]:
            return previous
    except GitError:  # the baseline commit is gone: nothing to compare with
        return None
    if moved:  # another branch may have another config
        return None if (_read_config(root) or "") in (
            load_baseline_config(root) or "", read_at(root, moved.commit, CONFIG_NAME) or "") else previous
    return previous if (_read_config(root) or "") != (load_baseline_config(root) or "") else None


def save_baseline(root: Path, force: bool = False, new_session: bool = False) -> str:
    """Snapshot the working tree and remember it as the baseline.

    Tracked changes are captured by `git stash create`. Untracked, non-ignored files
    are recorded separately (path -> SHA-1 of content) because stash does not include
    them; `collect_changes` uses the record to ignore them while they are unchanged. The text of
    untracked tests is kept too (`untracked-tests.json`), so a later edit or deletion can be compared.

    Every save is appended to `baseline.log` (`<iso time> <sha>`). The config file is copied to
    `config-at-baseline.json` (an untracked config is not part of the stash commit), see
    `load_baseline_config`. `force=True` over an existing baseline also appends
    `<iso time> <old sha> <new sha>` to `resets.log` and keeps the old config next to it; that
    record is never deleted (see `load_recent_resets`). A saved baseline whose commit no longer
    exists is recorded the same way. The commit is also pinned by `refs/redhanded/baseline`. The refusal to overwrite a young, dirty
    baseline is `baseline_refusal`, applied by the caller. `new_session=True` (the SessionStart
    hook) starts a fresh window: resets and accepted configs from before it are ignored.
    """
    from .moves import save_head  # late import: moves imports this module

    head = _run(root, "rev-parse", "--verify", "--quiet", "HEAD", check=False)
    if head.returncode != 0:
        raise NothingToCheck("repository has no commits yet")
    sha = _run(root, *_filter_pins(root), "stash", "create").stdout.strip() or head.stdout.strip()
    _run(root, "update-ref", BASELINE_REF, sha)  # a stash commit is unreferenced: gc would drop it
    path = _baseline_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc)
    previous = load_baseline(root)
    if previous and (force or not commit_exists(root, previous)):
        # a baseline that is gone (garbage-collected, or the repo was rewritten) is replaced like a
        # forced reset: the changes made before it are lost, and the receipt has to say so
        _record_reset(root, previous, sha, now)
    record = {}
    tests: Dict[str, str] = {}
    for rel in _list_untracked(root):
        digest = _content_hash(root, rel)
        if digest is not None:
            record[rel] = digest
            if _keeps_content(root, rel):
                text, _ = _read_disk(root, rel)
                if text is not None:
                    tests[rel] = text
    flagged = _flagged_entries(root)
    if flagged:  # skip-worktree / assume-unchanged files that differ from the baseline commit now
        for rel, change in _flagged_changes(root, sha, flagged).items():
            if change is not None:
                record[rel] = _content_hash(root, rel) or _GONE
    _untracked_record_path(root).write_text(json.dumps(record, sort_keys=True), encoding="utf-8")
    _untracked_tests_path(root).write_text(json.dumps(tests, sort_keys=True), encoding="utf-8")
    snapshot = _config_snapshot_path(root)
    config_text = _read_config(root)
    if config_text is None:
        if snapshot.exists():
            snapshot.unlink()
    else:
        snapshot.write_text(config_text, encoding="utf-8")
    path.write_text(sha + "\n", encoding="utf-8")
    save_head(root, sha)
    _remove_state(_reported_path(root))  # a fresh baseline: every finding blocks again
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


def _with_allows(text: Optional[str], entries: List[Dict[str, str]]) -> str:
    """`text` (a config, possibly empty or broken: then {}) with `entries` appended to "allow"."""
    try:
        data = json.loads(text) if text else {}
    except ValueError:
        data = {}
    if not isinstance(data, dict):
        data = {}
    allow = data.get("allow")
    allow = list(allow) if isinstance(allow, list) else []
    for entry in entries:
        if entry not in allow:
            allow.append(dict(entry))
    data["allow"] = allow
    return json.dumps(data, indent=2) + "\n"


def accept_dialog_allows(root: Path, entries: List[Dict[str, str]]) -> str:
    """Add allow entries the user chose in the ask-mode dialog; returns the new config's SHA-1.

    Only these entries are accepted: they go into the config, into the baseline-time snapshot and
    into the old config of every open forced reset. Any other config edit stays `config-changed`.
    Appends `<iso time> <sha1> dialog` to `config-accepted.log`; such a line closes no reset.
    """
    from .config import parse_config  # late import: config imports this module

    baseline = load_baseline(root)
    if baseline is None:
        raise GitError("no baseline saved; an allow from the dialog needs one")
    current = _read_config(root)
    if current is None and (root / CONFIG_NAME).exists():
        from .config import ConfigError

        raise ConfigError("{}: cannot read config: not a regular file or larger than 1 MB".format(CONFIG_NAME))
    if current is not None:
        parse_config(current)  # a broken config is never rewritten: raises ConfigError
    snapshot = load_baseline_config(root)
    if snapshot is None:
        snapshot = read_at(root, baseline, CONFIG_NAME) or ""
    pairs = _recent_resets(root)
    still_open = open_resets([r for _, r in pairs], load_recent_accepted(root))
    reset_files = [(i, r) for i, r in pairs if any(r is o for o in still_open)]
    new_text = _with_allows(current, entries)
    (root / CONFIG_NAME).write_text(new_text, encoding="utf-8")
    _config_snapshot_path(root).write_text(_with_allows(snapshot, entries), encoding="utf-8")
    for index, reset in reset_files:
        _reset_config_path(root, index).write_text(_with_allows(reset.old_config, entries), encoding="utf-8")
    sha1 = hashlib.sha1(new_text.encode("utf-8")).hexdigest()
    with open(str(_accepted_path(root)), "a", encoding="utf-8") as handle:
        handle.write("{} {} dialog\n".format(datetime.now(timezone.utc).isoformat(), sha1))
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
        if len(parts) == 2:
            source = "accept-config"
        elif len(parts) == 3 and parts[2] == "dialog":
            source = "dialog"
        else:
            continue
        when = _parse_time(parts[0])
        if _is_recent(when, now) and not _before(when, start):
            accepted.append(Accepted(when, parts[1], source))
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


MODES = ("ask", "auto")


def _mode_path(root: Path) -> Path:
    return state_dir(root) / "mode"


def _ignored_path(root: Path) -> Path:
    return state_dir(root) / "ignored.json"


def _ask_blocks_path(root: Path) -> Path:
    return state_dir(root) / "ask-blocks"


def _ask_unavailable_path(root: Path) -> Path:
    return state_dir(root) / "ask-unavailable"


def _write_state(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _remove_state(path: Path) -> None:
    try:
        path.unlink()
    except FileNotFoundError:
        pass


def load_mode(root: Path) -> str:
    """"ask" or "auto"; anything unreadable or unknown is "auto"."""
    try:
        text = _mode_path(root).read_text(encoding="utf-8").strip()
    except (OSError, GitError):
        return "auto"
    return text if text in MODES else "auto"


def save_mode(root: Path, mode: str) -> None:
    if mode not in MODES:
        raise ValueError("mode must be one of: {}".format(", ".join(MODES)))
    _write_state(_mode_path(root), mode + "\n")


def load_ignored(root: Path) -> List[Dict[str, Any]]:
    """Findings the user chose to ignore at the next stop (a broken file counts as none)."""
    try:
        data = json.loads(_ignored_path(root).read_text(encoding="utf-8"))
    except (OSError, GitError, ValueError):
        return []
    if not isinstance(data, list):
        return []
    return [e for e in data if isinstance(e, dict)]


def add_ignored(root: Path, findings: List[Finding]) -> None:
    now = datetime.now(timezone.utc).isoformat()
    entries = load_ignored(root)
    entries += [{"rule_id": f.rule_id, "path": f.path, "line": f.line, "message": f.message, "time": now}
                for f in findings]
    _write_state(_ignored_path(root), json.dumps(entries, indent=2) + "\n")


def clear_ignored(root: Path) -> None:
    _remove_state(_ignored_path(root))


def bump_ask_blocks(root: Path) -> int:
    """Count one more ask-mode block without a decision; returns the new count."""
    try:
        count = int(_ask_blocks_path(root).read_text(encoding="utf-8").strip())
    except (OSError, GitError, ValueError):
        count = 0
    count += 1
    _write_state(_ask_blocks_path(root), "{}\n".format(count))
    return count


def clear_ask_blocks(root: Path) -> None:
    """The user decided in the form: count blocks without a decision from zero again."""
    _remove_state(_ask_blocks_path(root))


def mark_ask_unavailable(root: Path) -> None:
    _write_state(_ask_unavailable_path(root), datetime.now(timezone.utc).isoformat() + "\n")


def ask_unavailable(root: Path) -> bool:
    try:
        return _ask_unavailable_path(root).exists()
    except GitError:
        return False


def _reported_path(root: Path) -> Path:
    return state_dir(root) / "reported.json"


def load_reported(root: Path) -> List[str]:
    """Keys of the blocking findings an earlier stop already reported (a broken file counts as none)."""
    try:
        data = json.loads(_reported_path(root).read_text(encoding="utf-8"))
    except (OSError, GitError, ValueError):
        return []
    return [key for key in data if isinstance(key, str)] if isinstance(data, list) else []


def save_reported(root: Path, keys: List[str]) -> None:
    if keys:
        _write_state(_reported_path(root), json.dumps(sorted(keys), indent=2) + "\n")
    else:
        _remove_state(_reported_path(root))


def _languages_path(root: Path) -> Path:
    return state_dir(root) / "unsupported-noted"


def note_languages(root: Path, languages: Set[str]) -> bool:
    """Remember the unsupported languages the user was told about; True if one of them is new."""
    path = _languages_path(root)
    try:
        known = set(path.read_text(encoding="utf-8").splitlines())
    except OSError:
        known = set()
    if languages <= known:
        return False
    try:
        _write_state(path, "\n".join(sorted(known | languages)) + "\n")
    except OSError:
        pass  # not remembered: said again at the next stop
    return True


def forget_languages(root: Path) -> None:
    _remove_state(_languages_path(root))


def reset_ask_state(root: Path) -> None:
    """Forget the block counter, the unavailable marker and the ignored findings."""
    for path in (_ask_blocks_path(root), _ask_unavailable_path(root), _ignored_path(root)):
        _remove_state(path)


def load_recent_resets(root: Path) -> List[Reset]:
    """Forced resets less than 12 hours old, oldest first."""
    return [reset for _, reset in _recent_resets(root)]


def open_resets(resets: List[Reset], accepted: List[Accepted]) -> List[Reset]:
    """Resets after the last `accept-config` (dialog acceptances do not close them)."""
    times = [a.time for a in accepted if a.source == "accept-config"]
    last = times[-1] if times else None
    return [r for r in resets if last is None or r.time is None or r.time > last]


def _recent_resets(root: Path) -> List[Tuple[int, Reset]]:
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
        resets.append((index, Reset(when, parts[1], parts[2], old_config)))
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


def merge_base(root: Path, ref: str) -> Optional[str]:
    """The commit where HEAD branched off `ref`; None if git finds none (unrelated or shallow history)."""
    proc = _run(root, "merge-base", ref, "HEAD", check=False)
    return proc.stdout.strip() or None if proc.returncode == 0 else None


def commit_id(root: Path, ref: str) -> Optional[str]:
    """The id of the commit that `ref` names, None if it names none."""
    proc = _run(root, "rev-parse", "--verify", "--quiet", ref + "^{commit}", check=False)
    return proc.stdout.strip() or None if proc.returncode == 0 else None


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


_LFS_COMMAND = re.compile(r"^git[- ]lfs (clean -- %f|smudge( --skip)? -- %f|filter-process( --skip)?)$")
_FILTER_KEY = re.compile(r"^filter\.(.+)\.(clean|smudge|process)$", re.IGNORECASE)


def _filter_pins(root: Path) -> Tuple[str, ...]:
    """`-c` arguments that switch off every configured filter driver except git-lfs.

    `git diff` and `git stash` run a path's `clean`/`process` filter (set by `filter=<name>` in
    `.gitattributes` or `.git/info/attributes`, defined in any git config) on the working-tree file
    before they compare it. A filter that prints the committed content makes any edit invisible, so
    the disk content is compared as it is. Only git-lfs is left alone: its pointer files are what
    git stores for large files.
    """
    out = _run(root, "config", "--null", "--get-regexp", r"^filter\..*\.(clean|smudge|process)$",
               check=False, raw=True).stdout
    drivers: Dict[str, List[str]] = {}
    for entry in (e for e in out.split("\0") if e):
        key, _, value = entry.partition("\n")
        match = _FILTER_KEY.match(key)
        if match:
            drivers.setdefault(match.group(1), []).append(value)
    pins: List[str] = []
    for name, commands in sorted(drivers.items()):
        if name == "lfs" and all(_LFS_COMMAND.match(c.strip()) for c in commands):
            continue
        if "=" in name or "\n" in name:
            raise GitError("a filter driver named {!r} cannot be switched off for the check".format(name))
        for variable in ("clean", "smudge", "process"):
            pins += ["-c", "filter.{}.{}=".format(name, variable)]
        pins += ["-c", "filter.{}.required=false".format(name)]
    return tuple(pins)


def _diff(root: Path, *args: str, pins: Tuple[str, ...] = (), errors: str = "replace") -> str:
    """`git diff` with the user's diff config and attributes out of the way (line endings untouched)."""
    return _run(root, *pins, *_DIFF_PIN, "diff", *_DIFF_FLAGS, *args, errors=errors, raw=True).stdout


def _name_status(root: Path, base: str, pins: Tuple[str, ...] = (), extra: Tuple[str, ...] = ()) -> List[Tuple[str, Optional[str], str]]:
    """Tracked changes as (status, old_path, path), in `git diff` order. `extra`: a commit to compare
    with instead of the working tree."""
    out = _diff(root, "--name-status", "-z", base, *extra, pins=pins, errors=_PATHS)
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


def _diff_sections(root: Path, base: str, pins: Tuple[str, ...] = ()) -> List[List[str]]:
    out = _diff(root, "-U0", base, pins=pins)
    sections: List[List[str]] = []
    for line in out.split("\n"):
        if line.endswith("\r"):
            line = line[:-1]  # CRLF files: the line ends are not part of the text
        if line.startswith("diff --git "):
            sections.append([])
        elif sections:
            sections[-1].append(line)
    return sections


class _OldFiles:
    """Files at the base commit, read together: a process per file is what makes a large diff slow."""

    def __init__(self, root: Path, base: str, paths: List[str]) -> None:
        self.root, self.base = root, base
        tree = _tree_blobs(root, base) if paths else {}
        self._ids = {path: tree[path] for path in paths if path in tree}
        self._blobs = _read_blobs(root, list(self._ids.values()))

    def size(self, path: str) -> int:
        known = self._blobs.get(self._ids.get(path, ""))
        return known[0] if known else _old_size(self.root, self.base, path)

    def text(self, path: str) -> Optional[str]:
        """The content with its line endings as they are, None if the file did not exist."""
        known = self._blobs.get(self._ids.get(path, ""))
        if known is None or known[1] is None:  # not in the batch, or over MAX_FILE_BYTES
            return _show(self.root, self.base, path, raw=True)
        return known[1].decode("utf-8", errors="replace")


def _type_change(root: Path, old: _OldFiles, path: str, sections: List[List[str]]) -> FileChange:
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
        return _tracked_change(root, old, "A", None, path, new_sec)
    return _tracked_change(root, old, "D", None, path, old_sec)


def _show(root: Path, base: str, path: str, raw: bool = False) -> Optional[str]:
    proc = _run(root, "show", "{}:{}".format(base, path), check=False, raw=raw)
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


def _normalize(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _lines(text: str) -> List[str]:
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return lines


def _line_diff(old_text: str, new_text: str) -> Tuple[List[Tuple[int, str]], List[Tuple[int, str]]]:
    """(added, removed) lines between two texts, numbered like git's hunks, computed without git."""
    diff = difflib.unified_diff(_lines(old_text), _lines(new_text), n=0, lineterm="")
    added, removed, _ = _parse_hunks(list(diff))
    return added, removed


def _load_disk(root: Path, path: str):
    """Return (text, skip_reason) for a working-tree file; line endings are left as they are."""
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
    return data.decode("utf-8", errors="replace"), None


def _read_disk(root: Path, path: str):
    """Return (text, skip_reason) for a working-tree file; every line ending is "\\n" in the text."""
    text, reason = _load_disk(root, path)
    return (None, reason) if text is None else (_normalize(text), None)


def _linked_text(root: Path, path: str) -> Optional[str]:
    """Text of the regular file that the symlink `path` points to, if that file is inside the repository.

    A link out of the repository, into `.git`, to a folder or to nothing is None. The link's own
    content is only a path; the rules need the file it stands for (a conftest.py linked to a shared one).
    Only for test files and test config: any other link stays listed as a file that was not read.
    """
    if not (is_test_file(path) or is_test_config_path(path)):
        return None
    try:
        if not stat.S_ISLNK(os.lstat(str(root / path)).st_mode):
            return None
        relative = os.path.relpath(os.path.realpath(str(root / path)), os.path.realpath(str(root)))
    except (OSError, ValueError):
        return None
    parts = relative.replace("\\", "/").split("/")
    if os.path.isabs(relative) or parts[0] in ("..", ".git"):
        return None
    text, reason = _read_disk(root, relative)
    return text if reason is None else None


def _linked_file(path: str, old_path: Optional[str], status: str, text: str) -> FileChange:
    return FileChange(path, old_path, status, _line_diff("", text)[0], [], None, text, None)


def _tracked_change(
    root: Path,
    old: _OldFiles,
    status: str,
    old_path: Optional[str],
    path: str,
    section: List[str],
) -> FileChange:
    added, removed, binary = _parse_hunks(section)
    if binary:
        return _skipped(path, old_path, status, _BINARY_REASON)
    if status == "D":
        if old.size(path) > MAX_FILE_BYTES:
            return _skipped(path, old_path, status, _LARGE_REASON)
        old_raw = old.text(path)
        old_text = _normalize(old_raw) if old_raw is not None else None
        if old_raw is not None and _LONE_CR.search(old_raw):  # git sees one long line
            added, removed = _line_diff(old_text or "", "")
        return FileChange(path, old_path, status, added, removed, old_text, None, None)
    raw, reason = _load_disk(root, path)
    if reason == "not a regular file" and status == "A":
        linked = _linked_text(root, path)
        if linked is not None:
            return _linked_file(path, old_path, status, linked)
    if reason:
        return _skipped(path, old_path, status, reason)
    new_text = _normalize(raw)
    old_raw = old.text(old_path or path) if status != "A" else None
    old_text = _normalize(old_raw) if old_raw is not None else None
    if _LONE_CR.search(raw) or (old_raw is not None and _LONE_CR.search(old_raw)):
        # CR-only line endings: git's hunks do not match the lines the rules see
        added, removed = _line_diff(old_text or "", new_text)
    return FileChange(path, old_path, status, added, removed, old_text, new_text, None)


def _untracked_change(root: Path, path: str) -> FileChange:
    text, reason = _read_disk(root, path)
    if reason == "not a regular file":
        linked = _linked_text(root, path)
        if linked is not None:
            return _linked_file(path, None, "A", linked)
    if reason:
        return _skipped(path, None, "A", reason)
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    added = [(n, line) for n, line in enumerate(lines, start=1)]
    return FileChange(path, None, "A", added, [], None, text, None)


def _flagged_entries(root: Path) -> List[Tuple[str, str]]:
    """(tag, path) of index entries marked skip-worktree (`S`) or assume-unchanged (lower case)."""
    out = _run(root, "ls-files", "-v", "-s", "-z", errors=_PATHS, raw=True).stdout
    flagged = []
    for entry in out.split("\0"):
        meta, _, path = entry.partition("\t")
        fields = meta.split()
        if len(fields) < 2 or not path or fields[1] == "160000":  # a submodule is no file
            continue
        if fields[0] == "S" or fields[0].islower():
            flagged.append((fields[0], path))
    return flagged


def _batch(root: Path, command: List[str], lines: List[str]) -> Optional[List[str]]:
    """Output lines of a `git` batch command, one per input line (None if git could not do it)."""
    proc = _run(root, *command, check=False, errors=_PATHS, raw=True, input_text="".join(line + "\n" for line in lines))
    out = proc.stdout.split("\n")
    if proc.returncode != 0 or len(out) != len(lines) + 1:
        return None
    return out[:-1]


def _tree_blobs(root: Path, base: str) -> Dict[str, str]:
    """Path -> blob id of every file in the tree of `base` (one `ls-tree`, not one lookup per path)."""
    out = _run(root, "ls-tree", "-r", "-z", base, errors=_PATHS, raw=True).stdout
    blobs: Dict[str, str] = {}
    for entry in out.split("\0"):
        meta, _, path = entry.partition("\t")
        fields = meta.split()
        if len(fields) == 3 and fields[1] == "blob" and path:
            blobs[path] = fields[2]
    return blobs


def _read_blobs(root: Path, oids: List[str]) -> Dict[str, Tuple[int, Optional[bytes]]]:
    """oid -> (size, content) for each blob; the content is None above MAX_FILE_BYTES. Two git calls in all."""
    wanted = sorted(set(oids))
    if not wanted:
        return {}
    feed = "".join(oid + "\n" for oid in wanted).encode("ascii")
    sizes: Dict[str, int] = {}
    checked = _run_bytes(root, "cat-file", "--batch-check", input_bytes=feed)
    for oid, line in zip(wanted, checked.stdout.decode("ascii", "replace").split("\n")):
        fields = line.split(" ")
        if len(fields) == 3 and fields[1] == "blob" and fields[2].isdigit():
            sizes[oid] = int(fields[2])
    small = [oid for oid in wanted if oid in sizes and sizes[oid] <= MAX_FILE_BYTES]
    contents: Dict[str, bytes] = {}
    if small:
        data = _run_bytes(root, "cat-file", "--batch", input_bytes="".join(o + "\n" for o in small).encode("ascii")).stdout
        pos = 0
        for oid in small:
            end = data.find(b"\n", pos)
            header = data[pos:end].split(b" ") if end >= 0 else []
            if len(header) != 3 or not header[2].isdigit():
                break
            size = int(header[2])
            contents[oid] = data[end + 1 : end + 1 + size]
            pos = end + 1 + size + 1
    return {oid: (sizes[oid], contents.get(oid)) for oid in wanted if oid in sizes}


def _sparse_checkout_on(root: Path) -> bool:
    proc = _run(root, "config", "--bool", "core.sparseCheckout", check=False)
    return proc.returncode == 0 and proc.stdout.strip() == "true"


def _flagged_changes(
    root: Path, base: str, flagged: List[Tuple[str, str]], sparse_is_quiet: bool = False
) -> Dict[str, Optional[FileChange]]:
    """Net change of each flagged file between `base` and its content on disk (None: no change).

    `git diff` takes a flagged file from the index and never looks at the disk, so an agent could
    flag a test file and edit it unseen. The disk content is compared with `base` instead.

    A skip-worktree file that is missing from the disk is a deletion, like any other, unless
    `sparse_is_quiet` and a sparse checkout is configured: then it is what a sparse checkout looks
    like. (`check` leaves that to the baseline record: files that were already missing when the
    baseline was saved are recorded, a file that goes missing afterwards is a deletion.)
    """
    result: Dict[str, Optional[FileChange]] = {}
    tree = _tree_blobs(root, base)
    sparse = sparse_is_quiet and any(tag == "S" for tag, _ in flagged) and _sparse_checkout_on(root)
    gone: List[str] = []
    odd: List[str] = []  # not regular files (links, ...), or paths that cannot go through a line-based batch
    candidates: List[str] = []
    for tag, path in flagged:
        try:
            info = os.lstat(str(root / path))
        except OSError:
            if tag == "S" and sparse:
                result[path] = None
            else:
                gone.append(path)
            continue
        if not stat.S_ISREG(info.st_mode):
            blob = _show(root, base, path, raw=True)
            link = os.readlink(str(root / path)) if stat.S_ISLNK(info.st_mode) else None
            same = link is not None and blob is not None and blob == link
            result[path] = None if same else _skipped(path, None, "M" if blob is not None else "A", "not a regular file")
        elif "\n" in path or "\r" in path:
            odd.append(path)
        else:
            candidates.append(path)
    on_disk = _batch(root, ["hash-object", "--no-filters", "--stdin-paths"], candidates) if candidates else []
    changed = list(candidates)
    if on_disk is not None:
        changed = [p for p, new_id in zip(candidates, on_disk) if tree.get(p) != new_id]
        result.update({p: None for p in candidates if p not in changed})
    blobs = _read_blobs(root, [tree[p] for p in gone + changed if p in tree])
    for path in gone:
        oid = tree.get(path)
        if oid is None or oid not in blobs:
            result[path] = None
            continue
        size, raw = blobs[oid]
        if raw is None:
            result[path] = _skipped(path, None, "D", _LARGE_REASON)
        else:
            old_text = _normalize(raw.decode("utf-8", errors="replace"))
            result[path] = FileChange(path, None, "D", [], _line_diff(old_text, "")[1], old_text, None, None)
    for path in changed:
        oid = tree.get(path)
        known = blobs.get(oid) if oid else None
        result[path] = _flagged_change(root, path, oid is not None and known is None, known)
    for path in odd:
        old_raw = _show(root, base, path, raw=True)
        known = (len(old_raw), old_raw.encode("utf-8")) if old_raw is not None else None
        result[path] = _flagged_change(root, path, False, known)
    return result


def _flagged_change(root: Path, path: str, unreadable_old: bool, old: Optional[Tuple[int, Optional[bytes]]]) -> Optional[FileChange]:
    """Change of one flagged file: `old` is (size, content) of its blob at the base, None if it was not there.

    `unreadable_old`: the blob is there but could not be read.
    """
    raw, reason = _load_disk(root, path)
    status = "A" if old is None and not unreadable_old else "M"
    if reason:
        return _skipped(path, None, status, reason)
    if unreadable_old or (old is not None and old[1] is None):
        return _skipped(path, None, status, _LARGE_REASON)
    new_text = _normalize(raw)
    old_text = _normalize(old[1].decode("utf-8", errors="replace")) if old is not None and old[1] is not None else None
    if old_text == new_text:
        return None
    added, removed = _line_diff(old_text or "", new_text)
    return FileChange(path, None, status, added, removed, old_text, new_text, None)


def _is_own_file(root: Path, path: str) -> bool:
    """redhanded's own files are never checked: the config (reported by `config-changed`) and the receipt.

    The receipt only counts while it is a plain file; a symlink or directory called redhanded.json
    is a change like any other.
    """
    if path == CONFIG_NAME:
        return True
    return path == "redhanded.json" and is_plain_file(root / path)


def _kept_test_change(root: Path, path: str, old_text: str) -> Optional[FileChange]:
    """Change of a test that was untracked at the baseline, against its text back then (None: no change)."""
    if not os.path.lexists(str(root / path)):
        return FileChange(path, None, "D", [], _line_diff(old_text, "")[1], old_text, None, None)
    new_text, reason = _read_disk(root, path)
    if reason:
        return _skipped(path, None, "M", reason)
    if new_text == old_text:
        return None
    added, removed = _line_diff(old_text, new_text)
    return FileChange(path, None, "M", added, removed, old_text, new_text, None)


def _carried_over(root: Path, baseline: str) -> Set[str]:
    """Paths of uncommitted edits from before the baseline that still look the same.

    `git checkout` takes uncommitted edits along to the other branch. They are the user's."""
    parent = commit_id(root, baseline + "^1")
    stash = _run(root, "rev-list", "--parents", "-n", "1", baseline, check=False).stdout.split()
    if parent is None or len(stash) < 3 or commit_id(root, "HEAD") is None:
        return set()  # not a stash commit: there were no uncommitted edits
    carried = set()
    for status, _, path in _name_status(root, parent, extra=(baseline,)):
        old = read_at(root, baseline, path)
        now, reason = _read_disk(root, path)
        if (old is None and not os.path.lexists(str(root / path))) or (old is not None and reason is None and now == old):
            carried.add(path)
    return carried


def collect_changes(root: Path, base: str, explicit: bool = False, moved: bool = False) -> List[FileChange]:
    """Changes of the working tree versus `base`, including untracked files.

    `explicit`: the user named the base (`--base REF`), so the records of the saved baseline do not
    apply, even if both are the same commit.
    `moved`: `base` stands in for the saved baseline after a switch of the branch (`moves.after_switch`),
    so the baseline's records apply.
    """
    pins = _filter_pins(root)
    entries = _name_status(root, base, pins)
    sections = _diff_sections(root, base, pins)
    old = _OldFiles(root, base, [old_path or path for status, old_path, path in entries if status != "A"])
    changes = []
    i = 0
    for status, old_path, path in entries:
        if i >= len(sections):
            raise GitError("unexpected git diff output")
        if status == "T":
            width = 2 if i + 1 < len(sections) and any(
                line.startswith(("deleted file mode", "new file mode")) for line in sections[i]
            ) else 1
            changes.append(_type_change(root, old, path, sections[i : i + width]))
            i += width
        else:
            changes.append(_tracked_change(root, old, status, old_path, path, sections[i]))
            i += 1
    if i != len(sections):
        raise GitError("unexpected git diff output")
    at_baseline = moved or (not explicit and base == load_baseline(root))
    if moved:
        carried = _carried_over(root, load_baseline(root) or base)
        changes = [c for c in changes if c.path not in carried]
    record = _load_untracked_record(root) if at_baseline else {}
    flagged = _flagged_entries(root)
    if flagged:
        # at the baseline, the record tells which skip-worktree files were missing already (a sparse
        # checkout); against any other base, a configured sparse checkout explains the missing ones
        net = _flagged_changes(root, base, flagged, sparse_is_quiet=not at_baseline)
        # a flagged file that already differed (with this content) when the baseline was saved is not new
        net = {p: c for p, c in net.items() if c is not None and record.get(p) != (_content_hash(root, p) or _GONE)}
        changes = [c for c in changes if c.path not in {p for p, _ in flagged}] + list(net.values())
    # Untracked files that existed (with the same content) when the baseline was saved
    # are not the agent's work. A test that was untracked is compared with its text at the
    # baseline, also when it was deleted or committed since. Limit: any other file that was
    # untracked at baseline and has changed since is reported as "A" with all its lines.
    # The record only applies when `base` is the saved baseline itself.
    kept = _load_untracked_tests(root) if at_baseline else {}
    renamed_to = {c.path for c in changes if c.status == "R"}  # already compared with the file it came from
    kept = {path: text for path, text in kept.items() if path not in renamed_to and not _is_own_file(root, path)}
    changes = [c for c in changes if c.path not in kept]
    for path, old_text in sorted(kept.items()):
        change = _kept_test_change(root, path, old_text)
        if change is not None:
            changes.append(change)
    seen = {c.path for c in changes} | set(kept)
    for path in _list_untracked(root):
        if path in seen or _is_own_file(root, path):
            continue
        if path in record and record[path] == _content_hash(root, path):
            continue
        changes.append(_untracked_change(root, path))
    changes = [c for c in changes if not _is_own_file(root, c.path) and not _is_submodule(root, c)]
    return _pair_moves(changes)


# Same thresholds as `MOVED_LINE_SHARE` / `MOVED_MIN_LINES` in rules/common.py (the rule that decides
# whether a deleted test file moved): half of the old lines carried over, at least three of them.
MOVE_SHARE = 0.5
MOVE_MIN_LINES = 3
_MAX_MOVE_PAIRS = 2500


def _carried_share(old_text: str, new_text: str) -> float:
    """Share of the old file's non-blank lines that the new file carries (0.0 below MOVE_MIN_LINES shared)."""
    old = Counter(line.strip() for line in old_text.split("\n") if line.strip())
    new = Counter(line.strip() for line in new_text.split("\n") if line.strip())
    total = sum(old.values())
    shared = sum((old & new).values())
    return shared / total if total and shared >= min(MOVE_MIN_LINES, total) else 0.0


def _pair_moves(changes: List[FileChange]) -> List[FileChange]:
    """Turn a deleted file plus a new file with mostly the same lines into one rename.

    `git diff` pairs them only when both are in the index. After a plain `mv` the new file is
    untracked and the old one a deletion, so a test removed from the moved file would look like a
    new file next to a deleted one. As one rename it is compared line by line like `git mv`.
    """
    deleted = [c for c in changes if c.status == "D" and c.old_text is not None and not c.skipped_reason]
    added = [c for c in changes if c.status == "A" and c.new_text is not None and not c.skipped_reason
             and c.old_path is None]
    if not deleted or not added or len(deleted) * len(added) > _MAX_MOVE_PAIRS:
        return changes
    scored = []
    for gone in deleted:
        for new in added:
            if is_test_file(gone.path) or is_test_file(new.path):
                score = _carried_share(gone.old_text or "", new.new_text or "")
                if score >= MOVE_SHARE:
                    scored.append((score, gone, new))
    scored.sort(key=lambda item: -item[0])
    used_old, used_new = set(), set()
    moved: Dict[str, FileChange] = {}
    for _, gone, new in scored:
        if gone.path in used_old or new.path in used_new:
            continue
        used_old.add(gone.path)
        used_new.add(new.path)
        added_lines, removed_lines = _line_diff(gone.old_text or "", new.new_text or "")
        moved[new.path] = FileChange(new.path, gone.path, "R", added_lines, removed_lines, gone.old_text, new.new_text, None)
    if not moved:
        return changes
    return [moved.get(c.path, c) for c in changes if not (c.status == "D" and c.path in used_old)]


def _is_submodule(root: Path, change: FileChange) -> bool:
    """A submodule pointer change: the path is a checked-out repository, not a file. It holds no
    test of this repository, so it is left out instead of being listed as skipped."""
    if change.skipped_reason != "not a regular file":
        return False
    full = root / change.path
    return full.is_dir() and (full / ".git").exists()


def verify_base(root: Path, base: str) -> None:
    """Raise a clear GitError if `base` is not a commit; NothingToCheck if there is nothing to compare with.

    Nothing to compare with means HEAD is the base and the repository has no commits. A saved
    baseline or an explicit ref still works on an unborn branch (`git checkout --orphan`, a HEAD that
    points at a missing branch): the working tree is compared with it.
    """
    if base == "HEAD" and _run(root, "rev-parse", "--verify", "--quiet", "HEAD", check=False).returncode != 0:
        raise NothingToCheck("repository has no commits yet")
    if _run(root, "rev-parse", "--verify", "--quiet", base + "^{commit}", check=False).returncode != 0:
        raise GitError("unknown base ref '{}'".format(base))
