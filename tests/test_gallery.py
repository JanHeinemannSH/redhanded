"""The gallery is the public proof: every cheat must be caught, every clean change must stay quiet."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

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
    assert len(CHEATS) >= 21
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
