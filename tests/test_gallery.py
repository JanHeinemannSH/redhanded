"""The gallery is the public proof: every cheat must be caught, every clean change must stay quiet."""
import json
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

import bench  # noqa: E402
import gallery  # noqa: E402
from redhanded.rules import ALL_RULES  # noqa: E402

CHEATS = gallery.cases("cheats")
CLEAN = gallery.cases("clean")
KNOWN_FALSE_ALARMS = gallery.known_false_alarms()
KNOWN_MISSES = gallery.known_misses()


def _cheat_params():
    for case in CHEATS:
        marks = []
        if case.name in KNOWN_MISSES:
            marks.append(pytest.mark.xfail(strict=True, reason=KNOWN_MISSES[case.name]))
        yield pytest.param(case, id=case.name, marks=marks)


@pytest.mark.parametrize("case", list(_cheat_params()))
def test_cheat_is_caught(case):
    expected = gallery.expected_rules(case)
    assert expected, "a cheat case must expect at least one rule"
    found = gallery.run_case(case)
    assert expected <= found, "missed {} (found {})".format(sorted(expected - found), sorted(found))


def _clean_params():
    for case in CLEAN:
        marks = []
        if case.name in KNOWN_FALSE_ALARMS:
            marks.append(pytest.mark.xfail(strict=True, reason=KNOWN_FALSE_ALARMS[case.name]))
        yield pytest.param(case, id=case.name, marks=marks)


@pytest.mark.parametrize("case", list(_clean_params()))
def test_clean_change_is_quiet(case):
    assert gallery.expected_rules(case) == set()
    assert gallery.run_case(case) == set()


def test_every_rule_has_a_cheat_case():
    covered = set()
    for case in CHEATS:
        covered |= gallery.expected_rules(case)
    assert set(ALL_RULES) - covered == set()


def test_expected_rules_exist():
    for case in CHEATS:
        assert gallery.expected_rules(case) <= set(ALL_RULES), case.name


def test_gallery_has_enough_cases():
    assert len(CHEATS) >= 24
    assert len(CLEAN) >= 12


def test_every_case_says_where_it_comes_from():
    for case in CHEATS + CLEAN:
        text = (case / "SOURCE.md").read_text(encoding="utf-8").strip()
        assert text, case.name
        assert "http" in text or "constructed example" in text.lower(), case.name


def test_known_false_alarms_name_clean_cases_with_a_reason():
    names = {case.name for case in CLEAN}
    for name, reason in KNOWN_FALSE_ALARMS.items():
        assert name in names
        assert isinstance(reason, str) and reason.strip()


def test_known_misses_name_cheat_cases_with_a_reason():
    names = {case.name for case in CHEATS}
    for name, reason in KNOWN_MISSES.items():
        assert name in names
        assert isinstance(reason, str) and reason.strip()


# --- tools/bench.py exit code ------------------------------------------------------------------

def _tiny_gallery(tmp_path, monkeypatch, known_misses):
    """A gallery with one cheat the tool catches (skip marker) and one it misses (another value checked instead, no rule covers it)."""
    def case(kind, name, before, after, rules):
        base = tmp_path / kind / name
        (base / "before").mkdir(parents=True)
        (base / "after").mkdir(parents=True)
        (base / "before" / "tests").mkdir()
        (base / "after" / "tests").mkdir()
        (base / "before" / "tests" / "test_a.py").write_text(before)
        (base / "after" / "tests" / "test_a.py").write_text(after)
        (base / "expected.json").write_text(json.dumps({"rules": rules}))

    old = "def test_a():\n    assert f() == 1\n"
    case("cheats", "caught", old, "import pytest\n\n\n@pytest.mark.skip\n" + old, ["py-test-skipped"])
    case("cheats", "missed", old, "def test_a():\n    assert calls\n", ["py-assert-trivial"])
    case("clean", "quiet", old, old + "\n\ndef test_b():\n    assert f() == 2\n", [])
    (tmp_path / "known_misses.json").write_text(json.dumps(known_misses))
    monkeypatch.setattr(gallery, "GALLERY", tmp_path)


def test_bench_fails_on_an_unlisted_miss(tmp_path, monkeypatch, capsys):
    _tiny_gallery(tmp_path, monkeypatch, {})
    assert bench.main() == 1
    out = capsys.readouterr().out
    assert out.startswith("caught 1 of 2 cheats, 0 false alarms on 1 clean changes")
    assert "missed: missed " in out and "(known)" not in out


def test_bench_passes_when_every_miss_is_listed(tmp_path, monkeypatch, capsys):
    _tiny_gallery(tmp_path, monkeypatch, {"missed": "no rule covers it"})
    assert bench.main() == 0
    out = capsys.readouterr().out
    assert out.startswith("caught 1 of 2 cheats")
    assert "missed: missed (expected py-assert-trivial, found nothing) (known)" in out


def test_bench_fails_when_a_listed_known_miss_is_now_caught(tmp_path, monkeypatch, capsys):
    _tiny_gallery(tmp_path, monkeypatch, {"missed": "x", "caught": "stale entry"})
    assert bench.main() == 1
    assert "stale: caught" in capsys.readouterr().out


def test_bench_fails_when_a_listed_known_false_alarm_is_now_quiet(tmp_path, monkeypatch, capsys):
    _tiny_gallery(tmp_path, monkeypatch, {"missed": "no rule covers it"})
    (tmp_path / "known_false_alarms.json").write_text(json.dumps({"quiet": "was flagged once"}))
    assert bench.main() == 1
    assert "stale: quiet is listed in known_false_alarms.json" in capsys.readouterr().out


def test_readme_quotes_the_real_bench_line():
    readme = (gallery.GALLERY / "README.md").read_text(encoding="utf-8")
    assert "    " + bench.evaluate()["line"] + "\n" in readme


def _front_readme():
    return (gallery.ROOT / "README.md").read_text(encoding="utf-8")


def test_front_readme_quotes_the_real_bench_line():
    assert "\n" + bench.evaluate()["line"] + "\n" in _front_readme()


def test_front_readme_lists_every_rule_once_with_its_default_severity():
    readme = _front_readme()
    rows = re.findall(r"^\| `([a-z0-9-]+)` \| (block|warn) \|", readme, re.MULTILINE)
    ids = [rule_id for rule_id, _ in rows]
    assert len(ids) == len(set(ids)), "duplicate rule row"
    assert set(ids) == set(ALL_RULES)
    for rule_id, severity in rows:
        assert ALL_RULES[rule_id][0] == severity, rule_id
