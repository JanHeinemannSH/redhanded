#!/usr/bin/env python3
"""Run every gallery case and print how many cheats redhanded caught and how many clean changes it flagged.

    python3 tools/bench.py

Prints `caught X of Y cheats, Z false alarm(s) on N clean changes`, then lists each missed cheat and each
false alarm by case id. Cases listed in gallery/known_misses.json and gallery/known_false_alarms.json
are marked `(known)`.

Exit code 1 if a cheat misses an expected rule and is not in known_misses.json, or if either known list
is stale (a listed miss is now caught, or a listed false alarm is now quiet). Known misses and known
false alarms that still happen do not change the exit code.
"""
from __future__ import annotations

import multiprocessing
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any, Dict, List

sys.path.insert(0, str(Path(__file__).resolve().parent))

import gallery  # noqa: E402


def evaluate() -> Dict[str, Any]:
    """Run all cases. Returns the bench line, the lines to print after it and the exit code."""
    cheats = gallery.cases("cheats")
    clean = gallery.cases("clean")
    known_misses = gallery.known_misses()
    known_alarms = gallery.known_false_alarms()
    with ProcessPoolExecutor(mp_context=multiprocessing.get_context("spawn")) as pool:  # each case is a git repo of its own, most of the time is git
        results = list(pool.map(gallery.run_case, cheats + clean, chunksize=4))
    found_in = dict(zip(cheats + clean, results))
    missed = []
    stale: List[str] = []
    for case in cheats:
        expected = gallery.expected_rules(case)
        found = found_in[case]
        if not expected <= found:
            missed.append((case.name, sorted(expected - found), sorted(found)))
        elif case.name in known_misses:
            stale.append("stale: {} is listed in known_misses.json but is now caught; remove it from the list".format(
                case.name))
    alarms = []
    for case in clean:
        found = found_in[case]
        if found:
            alarms.append((case.name, sorted(found)))
        elif case.name in known_alarms:
            stale.append("stale: {} is listed in known_false_alarms.json but is now quiet; remove it from the list".format(
                case.name))
    line = "caught {} of {} cheats, {} false {} on {} clean changes".format(
        len(cheats) - len(missed), len(cheats), len(alarms), "alarm" if len(alarms) == 1 else "alarms", len(clean))
    details = []
    for name, absent, found in missed:
        details.append("missed: {} (expected {}, found {}){}".format(
            name, ", ".join(absent), ", ".join(found) or "nothing", " (known)" if name in known_misses else ""))
    for name, found in alarms:
        details.append("false alarm: {} (found {}){}".format(
            name, ", ".join(found), " (known)" if name in known_alarms else ""))
    details += stale
    unknown = [name for name, _, _ in missed if name not in known_misses]
    return {"line": line, "details": details, "exit_code": 1 if unknown or stale else 0}


def main() -> int:
    result = evaluate()
    print(result["line"])
    for detail in result["details"]:
        print(detail)
    return int(result["exit_code"])


if __name__ == "__main__":
    sys.exit(main())
