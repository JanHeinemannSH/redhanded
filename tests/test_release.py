"""What a release needs: one version everywhere, and a README that works on PyPI."""
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import check_version  # noqa: E402


def test_every_place_names_the_same_version():
    assert check_version.problems() == []


def test_a_wrong_tag_or_a_missing_date_stops_the_release(tmp_path):
    for path in ("skills/redhanded/scripts/redhanded/__init__.py", "pyproject.toml", ".claude-plugin/plugin.json"):
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(str(ROOT / path), str(tmp_path / path))
    version = re.search(r'"([^"]+)"', (ROOT / "skills/redhanded/scripts/redhanded/__init__.py").read_text()).group(1)
    log = tmp_path / "CHANGELOG.md"
    log.write_text("## [{}] - unreleased\n".format(version), encoding="utf-8")
    assert check_version.problems(tmp_path, "v" + version) == ["CHANGELOG.md has no date for " + version]
    log.write_text("## [{}] - 2027-01-01\n".format(version), encoding="utf-8")
    assert check_version.problems(tmp_path, "v" + version) == []
    assert len(check_version.problems(tmp_path, "v9.9.9")) == 1


def test_readme_links_work_on_pypi():
    """PyPI shows the README without the repository around it, so a relative link leads nowhere."""
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    targets = re.findall(r"\]\(([^)\s]+)\)", text)
    assert targets and [t for t in targets if not t.startswith(("https://", "#"))] == []
