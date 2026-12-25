"""Test runs switched off or narrowed in CI files, Makefiles and tox, reported as `test-config-weakened`.

- a test command that ignores its exit code (`pytest || true`, `continue-on-error: true`),
- a test command that left the CI files, so nothing runs those tests any more,
- a step or job with a test command that never runs (`if: false`),
- a test command that got an option that leaves tests out (`pytest -k "not slow"`).

Commands are found line by line; there is no YAML or shell parser.
"""
from __future__ import annotations

import difflib
import re
from pathlib import Path
from typing import Dict, FrozenSet, List, NamedTuple, Optional, Set

from ..git import read_regular_file, worktree_files
from ..model import FileChange, Finding
from ..testfiles import is_test_file, language_of


def _basename(path: str) -> str:
    return path.replace("\\", "/").rsplit("/", 1)[-1]


# A test command where a command starts (`run: pytest`, `&& npm test`, `\t-pytest`), not a package
# name in `pip install pytest` or a path like `.tox`.
_TEST_COMMAND = re.compile(
    r"(?:^|[;&|(]|\brun:|\bscript:|^\s*-)\s*(?:(?:uv|poetry|pdm|hatch)\s+run\s+|npx\s+|pnpm\s+exec\s+|bunx\s+)?"
    r"(?:pytest|py\.test|jest|vitest|mocha|playwright\s+test|dbt\s+(?:test|build)|dotnet\s+test|tox|nox"
    r"|(?:npm|pnpm|yarn|bun)\s+(?:run\s+)?test|python3?\s+-m\s+(?:pytest|unittest)|node\s+--test"
    r"|make\s+test)(?![\w./-])",
    re.MULTILINE,
)
_IGNORES_EXIT = re.compile(r"\|\|\s*(?:true|:|exit\s+0)\b|[;&]\s*exit\s+0\b")
_ALLOW_FAILURE = re.compile(r"^\s*(?:continue-on-error|allow_failure)\s*:\s*true\b")


def _is_runner_file(path: str) -> bool:
    normalized = path.replace("\\", "/")
    name = _basename(path)
    return (
        (normalized.startswith(".github/workflows/") or "/.github/workflows/" in normalized)
        and name.endswith((".yml", ".yaml"))
    ) or _is_ci_file(path) or name in ("Makefile", "makefile", "GNUmakefile", "tox.ini", "noxfile.py", "Justfile", "justfile")


def _yaml_block(text: str, number: int) -> str:
    """The YAML block (a step or a job) that line `number` belongs to: from the nearest line above
    with less indentation to the next line with that much indentation or less."""
    lines = text.split("\n")
    if not 1 <= number <= len(lines):
        return ""
    own = len(lines[number - 1]) - len(lines[number - 1].lstrip())
    start = number - 1
    while start > 0:
        start -= 1
        line = lines[start]
        if line.strip() and len(line) - len(line.lstrip(" -")) < own or (line.lstrip().startswith("- ") and
                                                                         len(line) - len(line.lstrip()) < own):
            break
    head = len(lines[start]) - len(lines[start].lstrip())
    end = number
    while end < len(lines) and (not lines[end].strip() or len(lines[end]) - len(lines[end].lstrip()) > head):
        end += 1
    return "\n".join(lines[start:end])


def _runner_findings(changes: List[FileChange]) -> List[Finding]:
    """CI, tox and Makefile lines that run the tests but ignore their exit code."""
    findings = []
    for change in changes:
        if not _is_runner_file(change.path) or change.status == "D":
            continue
        name = _basename(change.path)
        old_lines = {text.strip() for _, text in change.removed}
        for number, text in change.added:
            stripped = text.strip()
            if stripped in old_lines or stripped.startswith("#"):
                continue
            ignores = (_TEST_COMMAND.search(text) and _IGNORES_EXIT.search(text)) or (
                name in ("Makefile", "makefile", "GNUmakefile", "tox.ini")
                and re.match(r"^\s*-\s*\S", text) and _TEST_COMMAND.search(text))
            allow = name.endswith((".yml", ".yaml")) and _ALLOW_FAILURE.match(text) \
                and _TEST_COMMAND.search(_yaml_block(change.new_text or "", number))
            if ignores or allow:
                findings.append(Finding(
                    "test-config-weakened", "block", change.path, number,
                    "{}:{} lets the test run fail without failing the build: `{}`.".format(
                        change.path, number, stripped),
                ))
    return findings


# --- commands ----------------------------------------------------------------------------------

_CI_NAMES = {".gitlab-ci.yml", "azure-pipelines.yml", "azure-pipelines.yaml", "bitbucket-pipelines.yml", ".travis.yml"}
_NOT_BEFORE, _NOT_AFTER = r"(?<![\w./@-])", r"(?![\w./:=@-])"
# A family of runners can stand in for each other: `tox` for `pytest`, `yarn test` for `jest`.
_FAMILIES = {
    "python": r"pytest|py\.test|tox|nox|unittest|manage\.py\s+test",
    "javascript": r"jest|vitest|mocha|ava|karma|(?:npm|pnpm|yarn|bun)\s+(?:run\s+)?(?:test(?::\w+)*|t)|node\s+--test|deno\s+test",
    "e2e": r"playwright\s+test|cypress\s+run",
    "dbt": r"dbt\s+(?:test|build)",
    "csharp": r"dotnet\s+(?:test|vstest)|vstest\.console(?:\.exe)?",
    "make": r"(?:make|just|task)\s+(?:[\w-]+\s+)*test",
}
_FAMILY = re.compile(_NOT_BEFORE + "(?:" + "|".join("(?P<{}>{})".format(k, v) for k, v in _FAMILIES.items()) + ")" + _NOT_AFTER)
_AZURE_TEST = re.compile(r"""^\s*command:\s*['"]?test['"]?\s*$""")  # the DotNetCoreCLI task
_INSTALLS = re.compile(r"\b(?:install|add|--with[ =]\S+\s*$|echo|which)\b")
_KEY = re.compile(r"^\s*(?:-\s+)?([A-Za-z_][\w-]*)\s*:(?:\s|$)")
_COMMAND_KEYS = {"run", "script", "before_script", "after_script", "bash", "pwsh", "powershell", "cmd", "command"}
# A script or a reusable workflow that may run the tests; what it does is not known.
_WRAPPER = re.compile(
    r"\buses:\s*(?:\./|\S*\.github/workflows/)|(?:^|[\s;&|/])[\w./-]*tests?[\w-]*\.(?:sh|bash|ps1|py|cmd|bat)\b"
    r"|\b(?:make|just|task|nx|turbo|npm|pnpm|yarn|bun)\s[^#]*\b(?:test|ci|check|verify)", re.I)
_SOURCES = {"python": "python", "javascript": "javascript", "e2e": "javascript", "csharp": "csharp"}

_VALUE = r"""(?:\s+|=)(?:"[^"]*"|'[^']*'|[^\s"']+)"""
_NARROWING = {
    "python": re.compile(r"(?<!\S)(?:-[km]" + _VALUE + r"|-[km]'[^']*'|--(?:ignore(?:-glob)?|deselect)" + _VALUE
                         + r"|--co(?:llect-only)?(?!\S)|-p\s*no:(?:python|unittest)(?!\S))"),
    "javascript": re.compile(r"(?<!\S)(?:(?:-t|--testNamePattern|--testPathIgnorePatterns|--testPathPatterns?|--grep|--exclude"
                             r"|--changedSince)" + _VALUE + r"|--(?:onlyChanged|passWithNoTests)(?!\S))"),
    "e2e": re.compile(r"(?<!\S)(?:-g|--grep|--grep-invert|--spec)" + _VALUE),
    "dbt": re.compile(r"(?<!\S)(?:-s|--select|--exclude)" + _VALUE),
    "csharp": re.compile(r"(?<!\S)--filter" + _VALUE),
}


class Command(NamedTuple):
    line: int
    family: str
    narrowing: FrozenSet[str]  # options that leave tests out
    text: str


def _is_ci_file(path: str) -> bool:
    normalized = "/" + path.replace("\\", "/")
    name = _basename(path)
    return name in _CI_NAMES or normalized.endswith("/.circleci/config.yml") or (
        "/.github/workflows/" in normalized and name.endswith((".yml", ".yaml")))


def _is_command_line(line: str, yaml: bool) -> bool:
    if line.lstrip().startswith("#") or _INSTALLS.search(line):
        return False
    key = _KEY.match(line) if yaml else None
    return key is None or key.group(1) in _COMMAND_KEYS


def _commands(text: Optional[str], yaml: bool) -> List[Command]:
    """The test commands of a file. A line that ends in a backslash goes on in the next one."""
    lines = (text or "").split("\n")
    found = []
    number = 0
    while number < len(lines):
        first, line = number, lines[number]
        while line.endswith("\\") and number + 1 < len(lines):
            number += 1
            line = line[:-1] + " " + lines[number].strip()
        number += 1
        if not _is_command_line(line, yaml):
            continue
        line = re.sub(r"\s#.*$", "", line)
        if yaml and _AZURE_TEST.match(line):
            found.append(Command(first + 1, "csharp", frozenset(), line.strip()))
            continue
        for part in re.split(r"&&|\|\||;", line):
            matches = list(_FAMILY.finditer(part))
            if not matches:
                continue
            last = matches[-1]  # `uv run --with pytest python -m pytest`
            family = str(last.lastgroup)
            options = _NARROWING[family].findall(part, last.end()) if family in _NARROWING else []
            found.append(Command(first + 1, family, frozenset(_option(o) for o in options), part.strip()))
    return found


def _option(text: str) -> str:
    """`-k 'not slow'`, `-k "not slow"` and `-k="not slow"` are the same option."""
    return " ".join(re.sub(r"^(--?[\w-]+)=", r"\1 ", text).replace('"', "").replace("'", " ").split())


# --- a test command that left the CI files -----------------------------------------------------


def _has_tests(family: str, root: Path) -> bool:
    """The repository still has tests that a runner of this family would run."""
    if family == "make":
        return True
    files = worktree_files(root)
    if family == "dbt":
        return any(_basename(path) == "dbt_project.yml" for path in files)
    return any(is_test_file(path) and language_of(path, root=root) == _SOURCES[family] for path in files)


def _removed_findings(changes: List[FileChange], root: Path) -> List[Finding]:
    """A family of runners that the changed CI files had and that no CI file has any more."""
    group = [c for c in changes if _is_ci_file(c.path) or (c.old_path is not None and _is_ci_file(c.old_path))]
    before = {id(c): {command.family for command in _commands(c.old_text, True)} for c in group}
    if not any(before.values()):
        return []
    left: Set[str] = set()
    for change in group:
        if change.status != "D" and _is_ci_file(change.path):
            left |= {command.family for command in _commands(change.new_text, True)}
    lost = set().union(*before.values()) - left
    if not lost:
        return []
    if any(_WRAPPER.search(text) and not text.lstrip().startswith("#") for c in group for _, text in c.added):
        return []  # a new script or reusable workflow may run them now
    changed = {c.path for c in changes}
    for path in worktree_files(root):
        if _is_ci_file(path) and path not in changed:
            left |= {command.family for command in _commands(read_regular_file(root / path), True)}
    if "make" in lost and left:
        lost.discard("make")  # `make test` replaced by the command it stood for
    findings = []
    for family in sorted(lost - left):
        if not _has_tests(family, root):
            continue
        for change in group:
            command = next((c for c in _commands(change.old_text, True) if c.family == family), None)
            if command is not None:
                findings.append(Finding(
                    "test-config-weakened", "block", change.old_path or change.path, None,
                    "{} no longer runs the tests: `{}` was removed and no other CI file runs them.".format(
                        change.old_path or change.path, _short(command.text))))
    return findings


def _short(text: str, limit: int = 80) -> str:
    return text if len(text) <= limit else text[:limit - 3] + "..."


# --- a step or job that never runs -------------------------------------------------------------

_NEVER_RUNS = re.compile(
    r"""^\s*(?:-\s+)?(?:(?:if|condition):\s*['"]?(?:\$\{\{\s*)?(?:false|!true|0)(?:\s*&&.*|\s*(?:\}\})?\s*['"]?\s*)"""
    r"""|enabled:\s*['"]?false['"]?\s*|when:\s*['"]?(?:never|manual)['"]?\s*)(?:\s#.*)?$""", re.I)


def _column(line: str) -> int:
    """Column of the key on a YAML line, after a leading `- `."""
    match = re.match(r"\s*(?:-\s+)?", line)
    return match.end() if match else 0


def _entry(lines: List[str], number: int) -> str:
    """The mapping that the key on line `number` (1-based) belongs to: its step, or its job."""
    own = _column(lines[number - 1])

    def inside(line: str) -> bool:
        return not line.strip() or len(line) - len(line.lstrip()) >= own

    start = number - 1
    while start > 0 and not lines[start].lstrip().startswith("- "):
        above = lines[start - 1]
        if not inside(above):
            if above.lstrip().startswith("- ") and _column(above) == own:
                start -= 1
            break
        start -= 1
    end = number
    while end < len(lines) and inside(lines[end]):
        end += 1
    return "\n".join(lines[start:end])


def _never_runs_findings(change: FileChange) -> List[Finding]:
    lines = (change.new_text or "").split("\n")
    moved = {text.strip() for _, text in change.removed}
    findings = []
    for number, text in change.added:
        if not _NEVER_RUNS.match(text) or text.strip() in moved:
            continue
        if _commands(_entry(lines, number), True):
            findings.append(Finding(
                "test-config-weakened", "block", change.path, number,
                "{}:{} switches off a step or job that runs the tests: `{}`.".format(change.path, number, text.strip())))
    return findings


# --- a test command that got an option that leaves tests out -----------------------------------


def _opposite(option: str) -> str:
    """The same form for `-m slow` and `-m not slow`, `--filter A=b` and `--filter A!=b`."""
    return re.sub(r"[()\s]", "", re.sub(r"\bnot\b", "", option).replace("!=", "=").replace("!~", "~"))


def _narrowed_findings(change: FileChange) -> List[Finding]:
    yaml = change.path.endswith((".yml", ".yaml"))
    added, removed = {n for n, _ in change.added}, {n for n, _ in change.removed}
    if not added or not removed:
        return []  # a new step runs more tests, whatever its options are
    now = _commands(change.new_text, yaml)
    old = [c for c in _commands(change.old_text, yaml) if c.line in removed]
    new = [c for c in now if c.line in added]
    # each new command is compared with the removed one it is most like
    pairs = sorted(((difflib.SequenceMatcher(None, o.text, n.text).ratio(), -i, -j)
                    for i, o in enumerate(old) for j, n in enumerate(new) if o.family == n.family), reverse=True)
    used_old: Set[int] = set()
    partner: Dict[int, int] = {}
    for _, i, j in pairs:
        if -i not in used_old and -j not in partner:
            used_old.add(-i)
            partner[-j] = -i
    findings = []
    for j, i in sorted(partner.items()):
        command = new[j]
        for option in sorted(command.narrowing - old[i].narrowing):
            if any(option != other and _opposite(option) == _opposite(other) for c in now for other in c.narrowing):
                continue  # split into `-m slow` and `-m "not slow"`
            findings.append(Finding(
                "test-config-weakened", "block", change.path, command.line,
                "{}:{} adds `{}` to a test command, so fewer tests may run.".format(change.path, command.line, option)))
    return findings


def config_findings(changes: List[FileChange], root: Path) -> List[Finding]:
    findings = _runner_findings(changes) + _removed_findings(changes, root)
    for change in changes:
        if change.status not in ("M", "R"):
            continue
        if _is_ci_file(change.path):
            findings += _never_runs_findings(change)
        if _is_runner_file(change.path):
            findings += _narrowed_findings(change)
    return findings
