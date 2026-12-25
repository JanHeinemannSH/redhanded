#!/usr/bin/env python3
"""Check that every place that names the version agrees, and the changelog has it.

    python3 tools/check_version.py [v0.3.0]

With a tag, the version has to be the tag's, and the changelog entry needs its date.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import List, Optional

ROOT = Path(__file__).resolve().parent.parent


def problems(root: Path = ROOT, tag: Optional[str] = None) -> List[str]:
    def text(path: str) -> str:
        return (root / path).read_text(encoding="utf-8")

    def first(pattern: str, path: str) -> str:
        match = re.search(pattern, text(path), re.MULTILINE)
        return match.group(1) if match else "nothing"

    package = "skills/redhanded/scripts/redhanded/__init__.py"
    version = first(r'^__version__ = "([^"]+)"', package)
    named = {
        "pyproject.toml": first(r'^version = "([^"]+)"', "pyproject.toml"),
        ".claude-plugin/plugin.json": json.loads(text(".claude-plugin/plugin.json"))["version"],
        "CHANGELOG.md": first(r"^## \[([^\]]+)\]", "CHANGELOG.md"),
    }
    found = ["{} says {}, {} says {}".format(path, other, package, version)
             for path, other in named.items() if other != version]
    if tag is not None:
        if tag != "v" + version:
            found.append("the tag is {}, the version is {}".format(tag, version))
        if not re.search(r"^## \[{}\] - \d{{4}}-\d\d-\d\d$".format(re.escape(version)), text("CHANGELOG.md"), re.MULTILINE):
            found.append("CHANGELOG.md has no date for {}".format(version))
    return found


if __name__ == "__main__":
    wrong = problems(tag=sys.argv[1] if len(sys.argv) > 1 else None)
    print("\n".join(wrong) if wrong else "versions agree")
    sys.exit(1 if wrong else 0)
