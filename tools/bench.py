#!/usr/bin/env python3
"""Run every gallery case and print how many cheats redhanded caught and how many clean changes it flagged.

    python3 tools/bench.py

Prints `caught X of Y cheats, Z false alarms on N clean changes`, then lists each missed cheat and
each false alarm by case id. Exit code 1 if a cheat case misses an expected rule; false alarms are
printed but do not change the exit code.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import gallery  # noqa: E402


def main() -> int:
    cheats = gallery.cases("cheats")
    clean = gallery.cases("clean")
    missed = []
    for case in cheats:
        expected = gallery.expected_rules(case)
        found = gallery.run_case(case)
        if not expected <= found:
            missed.append((case.name, sorted(expected - found), sorted(found)))
    alarms = []
    for case in clean:
        found = gallery.run_case(case)
        if found:
            alarms.append((case.name, sorted(found)))
    print("caught {} of {} cheats, {} false alarms on {} clean changes".format(
        len(cheats) - len(missed), len(cheats), len(alarms), len(clean)))
    for name, absent, found in missed:
        print("missed: {} (expected {}, found {})".format(name, ", ".join(absent), ", ".join(found) or "nothing"))
    for name, found in alarms:
        print("false alarm: {} (found {})".format(name, ", ".join(found)))
    return 1 if missed else 0


if __name__ == "__main__":
    sys.exit(main())
