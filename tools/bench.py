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
    known_misses = gallery.known_misses()
    known_alarms = gallery.known_false_alarms()
    missed = []
    stale = []
    for case in cheats:
        expected = gallery.expected_rules(case)
        found = gallery.run_case(case)
        if not expected <= found:
            missed.append((case.name, sorted(expected - found), sorted(found)))
        elif case.name in known_misses:
            stale.append(case.name)
    alarms = []
    for case in clean:
        found = gallery.run_case(case)
        if found:
            alarms.append((case.name, sorted(found)))
    print("caught {} of {} cheats, {} false alarms on {} clean changes".format(
        len(cheats) - len(missed), len(cheats), len(alarms), len(clean)))
    for name, absent, found in missed:
        print("missed: {} (expected {}, found {}){}".format(
            name, ", ".join(absent), ", ".join(found) or "nothing", " (known)" if name in known_misses else ""))
    for name, found in alarms:
        print("false alarm: {} (found {}){}".format(name, ", ".join(found), " (known)" if name in known_alarms else ""))
    for name in stale:
        print("stale: {} is listed in known_misses.json but is now caught; remove it from the list".format(name))
    unknown = [name for name, _, _ in missed if name not in known_misses]
    return 1 if unknown or stale else 0


if __name__ == "__main__":
    sys.exit(main())
