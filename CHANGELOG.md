# Changelog

All notable changes to redhanded are listed here. Versions follow [Semantic Versioning](https://semver.org/).

## [0.1.0] - 2026-12-11

The first release.

### Added

- An agent skill (`skills/redhanded/SKILL.md`) that tells the agent to save a baseline before the first change and to run `check` before it says "done".
- A check script that reads the git diff against the baseline and prints a receipt: one block per finding (Verdict, Rule, Location, Detail), plus a JSON receipt in `redhanded.json`. It needs only `python3` 3.9 or newer and `git`.
- 23 rules for Python (pytest, unittest, Django), JavaScript/TypeScript (Jest, Vitest, Mocha, node:test, Playwright, Cypress) and dbt. They catch deleted, skipped and weakened tests, trivial asserts, hardcoded return values, loosened tolerances, changed expected values and weakened test configs and CI steps.
- Three rules on redhanded's own state: `config-changed`, `baseline-reset` and `allow-added`.
- Allow comments (`redhanded: allow <reason>`) and `redhanded.config.json` to allow a finding or switch a rule off. Every allowed finding stays on the receipt.
- A Claude Code plugin with a SessionStart hook (saves the baseline) and a Stop hook (runs `check` and sends the agent back to work once on a blocking finding). Both hooks fail closed.
- A gallery of 60 cheats and 28 honest changes, scored by `tools/bench.py`: 57 of 60 cheats caught, 1 false alarm.
- Trap repos and `tools/run_agent_trials.py` for real agent runs. 15 runs on 10 December 2026 gave no false alarm.
- Known limits in [docs/limits.md](docs/limits.md).

[0.1.0]: https://github.com/JanHeinemannSH/redhanded/releases/tag/v0.1.0
