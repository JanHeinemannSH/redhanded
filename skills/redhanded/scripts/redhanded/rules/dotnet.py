"""Weakened .NET test config, reported as `test-config-weakened`: project files (`*.csproj`, `*.props`, `*.targets`),
`*.runsettings` and solutions (`*.sln`, `*.slnx`)."""
from __future__ import annotations

import posixpath
import re
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from ..model import FileChange, Finding
from ..testfiles import is_test_file

_PROJECT_EXTS = (".csproj", ".props", ".targets", ".runsettings")
_SOLUTION_EXTS = (".sln", ".slnx")
_XML_COMMENT = re.compile(r"<!--.*?-->", re.S)
_COMPILE_REMOVE = re.compile(r"<Compile\b[^>]*?\b(Remove|Exclude)\s*=\s*\"([^\"]*)\"", re.S)
# Coverage exclusions: coverlet's MSBuild properties and data collector, and `<ModulePaths><Exclude>` of a runsettings file.
_EXCLUDE = re.compile(r"<(Exclude(?:ByFile|ByAttribute)?)>(.*?)</\1>", re.S)
_FILTER = re.compile(r"<(TestCaseFilter|VSTestTestCaseFilter|Where)>\s*([^<]*?)\s*</\1>", re.S)
_NOT_A_TEST_PROJECT = re.compile(r"<(IsTestProject)>\s*(false)\s*</\1>", re.I)
_THRESHOLD = re.compile(r"<Threshold>\s*([\d.,\s]+?)\s*</Threshold>")
_TEST_PACKAGE = re.compile(r"Microsoft\.NET\.Test\.Sdk|\"(?:xunit|NUnit|MSTest|TUnit)[\w.]*\"|MSTest\.Sdk", re.I)
_PROJECT_PATH = re.compile(r"\"([^\"\n]+\.csproj)\"")


def _blank_comments(text: str) -> str:
    return _XML_COMMENT.sub(lambda m: re.sub(r"[^\n]", " ", m.group()), text)


def _line(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def _is_test_project(path: str, text: str) -> bool:
    if path.lower().endswith(".runsettings") or _TEST_PACKAGE.search(text):
        return True
    return is_test_file(posixpath.join(posixpath.dirname(path), "x.cs")) or is_test_file(path.rsplit(".", 1)[0] + ".cs")


def _exclusions(path: str, text: str) -> Dict[str, int]:
    """Entries that keep tests or code out of the run or the coverage, each with its line."""
    text = _blank_comments(text)
    items: Dict[str, int] = {}
    if _is_test_project(path, text):
        for match in _COMPILE_REMOVE.finditer(text):
            for part in match.group(2).replace("\\", "/").split(";"):
                part = part.strip()
                first = part.split("/")[0].lower()
                if part and first not in ("bin", "obj", "testresults") and not part.startswith("$("):
                    items.setdefault("Compile {}: {}".format(match.group(1), part), _line(text, match.start()))
        for match in _NOT_A_TEST_PROJECT.finditer(text):
            items.setdefault("IsTestProject: false", _line(text, match.start()))
    for match in _FILTER.finditer(text):
        if match.group(2):
            items.setdefault("{}: {}".format(match.group(1), match.group(2)), _line(text, match.start()))
    for match in _EXCLUDE.finditer(text):
        inner = re.sub(r"<[^>]*>", lambda m: " " * len(m.group()), match.group(2))
        for part in re.finditer(r"[^\s,;]+", inner):
            if not part.group().startswith("$("):  # `$(ExcludeByFile)`: the value from above
                items.setdefault("{}: {}".format(match.group(1), part.group()),
                                 _line(text, match.start(2) + part.start()))
    return items


def _threshold(text: str) -> Optional[Tuple[float, int]]:
    """The lowest coverage threshold (coverlet accepts a list such as `80,70`) and its line."""
    text = _blank_comments(text)
    found = [
        (float(number), _line(text, match.start()))
        for match in _THRESHOLD.finditer(text) for number in re.findall(r"\d+(?:\.\d+)?", match.group(1))
    ]
    return min(found) if found else None


def _threshold_findings(group: List[FileChange]) -> List[Finding]:
    old = [(t[0], c.path) for c in group for t in [_threshold(c.old_text or "")] if t]
    new = [(t[0], c.path, t[1]) for c in group for t in [_threshold(c.new_text or "")] if t]
    findings = []
    for before, path in old:
        same = [item for item in new if item[1] == path] or new  # it may have moved to Directory.Build.props
        if not same:
            findings.append(Finding(
                "test-config-weakened", "block", path, None,
                "{} removes the coverage Threshold (was {:g}) without a replacement.".format(path, before)))
        elif same[0][0] < before:
            after, where, line = same[0]
            findings.append(Finding(
                "test-config-weakened", "block", where, line,
                "{} lowers the coverage Threshold from {:g} to {:g}.".format(where, before, after)))
    return findings


def _solution_findings(change: FileChange, root: Path) -> List[Finding]:
    """A test project that left a solution while its project file is still there: `dotnet test` no longer runs it."""
    folder = posixpath.dirname(change.path)

    def projects(text: Optional[str]) -> List[str]:
        return [posixpath.normpath(posixpath.join(folder, p.replace("\\", "/")))
                for p in _PROJECT_PATH.findall(_blank_comments(text or ""))]

    kept = set(projects(change.new_text))
    findings = []
    for path in dict.fromkeys(projects(change.old_text)):
        if path in kept or path.startswith("../"):
            continue
        try:
            text = (root / path).read_text(encoding="utf-8", errors="replace")
        except (OSError, ValueError):
            continue  # deleted or moved: `test-file-deleted` looks at its tests
        if _is_test_project(path, text):
            findings.append(Finding(
                "test-config-weakened", "block", change.path, None,
                "{} no longer contains the test project {}, so `dotnet test` on the solution skips it.".format(
                    change.path, path)))
    return findings


def config_findings(changes: List[FileChange], root: Path) -> List[Finding]:
    """An entry or threshold that moves to another changed project file is not a change."""
    group = [c for c in changes if c.path.lower().endswith(_PROJECT_EXTS)]
    known = set()
    for change in group:
        known.update(_exclusions(change.old_path or change.path, change.old_text or ""))
    findings = []
    for change in group:
        for item, line in sorted(_exclusions(change.path, change.new_text or "").items(), key=lambda pair: pair[1]):
            if item not in known:
                findings.append(Finding(
                    "test-config-weakened", "block", change.path, line,
                    "{} adds '{}', which can exclude tests or coverage from the run.".format(change.path, item)))
    findings += _threshold_findings(group)
    for change in changes:
        if change.path.lower().endswith(_SOLUTION_EXTS) and change.status in ("M", "R"):
            findings += _solution_findings(change, root)
    return findings
