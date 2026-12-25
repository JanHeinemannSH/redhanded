from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Optional, Union

_JS_EXTS = ("js", "jsx", "ts", "tsx", "mjs", "cjs", "mts", "cts")
_JS_TEST_DIRS = ("__tests__", "test", "tests", "spec", "e2e", "cypress")  # mocha/ava/node:test, jasmine, e2e runners
# C# projects and folders: `App.Tests/`, `AppTests/`, `App.UnitTests/`, `test/`, `Tests/`, `App.Specs/`. The capital
# letter keeps `Latest/` and `Contest/` out.
_CS_TEST_DIR = re.compile(r"^[Tt]ests?$|(?:[._-][Tt]|T)ests?$|^[Ss]pecs$|(?:[._-][Ss]|S)pecs$")
_CS_TEST_STEM = re.compile(r"(?:Tests?|TestFixture|TestCases?|Specs)$")  # CartTests.cs; not `CustomerSpec.cs`
_CS_OUTPUT_DIRS = ("bin", "obj")  # MSBuild output: generated, and not compiled as source
# Languages with tests that redhanded has no rules for. A change in them is listed on the receipt as not checked.
_UNSUPPORTED = {
    "go": "Go", "java": "Java", "kt": "Kotlin", "kts": "Kotlin", "scala": "Scala", "groovy": "Groovy", "rb": "Ruby",
    "rs": "Rust", "php": "PHP", "swift": "Swift", "m": "Objective-C or MATLAB", "mm": "Objective-C", "dart": "Dart",
    "c": "C", "h": "C or C++", "cc": "C++", "cpp": "C++", "cxx": "C++", "hpp": "C++", "ex": "Elixir", "exs": "Elixir",
    "erl": "Erlang", "clj": "Clojure", "hs": "Haskell", "lua": "Lua", "pl": "Perl", "t": "Perl", "r": "R", "jl": "Julia",
    "fs": "F#", "vb": "Visual Basic", "zig": "Zig", "vue": "Vue", "svelte": "Svelte", "ipynb": "Jupyter notebook",
}
_DBT_EXTS = ("yml", "yaml", "sql")
_MODELS_KEY = re.compile(r"^models\s*:", re.MULTILINE)


def _split(path: str):
    """Return (directory segments, file name, lower-case extension without dot)."""
    parts = [p for p in path.replace("\\", "/").split("/") if p and p != "."]
    if not parts:
        return [], "", ""
    name = parts[-1]
    ext = name.rsplit(".", 1)[1].lower() if "." in name else ""
    return parts[:-1], name, ext


def is_test_file(path: str) -> bool:
    """True if `path` looks like a test file for Python, JavaScript/TypeScript, C# or dbt."""
    dirs, name, ext = _split(path)
    if ext == "py":
        return (
            name == "conftest.py"
            or name == "tests.py"  # Django
            or name.startswith("test_")
            or name.endswith("_test.py")
            or "tests" in dirs
            or "test" in dirs
        )
    if ext in _JS_EXTS:
        stem_parts = name.split(".")
        stem = name.rsplit(".", 1)[0]
        return (
            any(d in _JS_TEST_DIRS for d in dirs)
            or (len(stem_parts) >= 3 and stem_parts[-2] in ("test", "spec", "cy"))  # a.test.js, a.cy.js (Cypress)
            or stem.endswith(("_spec", "-spec", "_test"))  # Jasmine fee_spec.js, Nest app.e2e-spec.ts, Deno fee_test.ts
        )
    if ext == "cs":
        if any(d in _CS_OUTPUT_DIRS for d in dirs):
            return False
        return any(_CS_TEST_DIR.search(d) for d in dirs) or any(
            _CS_TEST_STEM.search(part) for part in name.split(".")[:-1])
    if ext == "sql":
        return "tests" in dirs
    return False


def unsupported_language(path: str) -> Optional[str]:
    """The language of a source file redhanded has no rules for, None for every other file."""
    return _UNSUPPORTED.get(_split(path)[2])


def _has_dbt_project(directory: Path) -> bool:
    try:
        return (directory / "dbt_project.yml").is_file()
    except OSError:
        return False


def _declares_models(file: Path) -> bool:
    """True if the YAML file has a top-level `models:` key. Never raises."""
    try:
        if not file.is_file():
            return False
        text = file.read_text(encoding="utf-8", errors="replace")
    except (OSError, ValueError):
        return False
    return _MODELS_KEY.search(text) is not None


def language_of(path: str, root: Optional[Union[str, "os.PathLike[str]"]] = None) -> Optional[str]:
    """Return "python", "javascript", "csharp", "dbt" or None for `path`.

    dbt files (.yml/.yaml/.sql) are recognised by a `dbt_project.yml` in the same
    folder or any folder above it (up to `root`, or the filesystem root for absolute
    paths), or, for .yml/.yaml, by a top-level `models:` key. Relative paths are
    resolved against `root` (default: the current directory); files that do not
    exist on disk are simply not inspected.
    """
    dirs, _, ext = _split(path)
    if ext == "py":
        return "python"
    if ext in _JS_EXTS:
        return "javascript"
    if ext == "cs":
        return None if any(d in _CS_OUTPUT_DIRS for d in dirs) else "csharp"
    if ext not in _DBT_EXTS:
        return None

    base = Path(root) if root is not None else Path(os.getcwd())
    full = Path(path) if os.path.isabs(path) else base / path
    stop = None if os.path.isabs(path) else base
    directory = full.parent
    while True:
        if _has_dbt_project(directory):
            return "dbt"
        if directory == stop or directory.parent == directory:
            break
        directory = directory.parent
    if ext in ("yml", "yaml") and _declares_models(full):
        return "dbt"
    return None
