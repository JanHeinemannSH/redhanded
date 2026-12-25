# Changelog

All notable changes to redhanded are listed here. Versions follow [Semantic Versioning](https://semver.org/).

## [0.4.0] - 2026-12-25

### Added

- The skill `/redhanded:goal`: before it changes code, the agent asks what only you can know, shows its assumptions and waits for your yes. Plain instructions, nothing is enforced. In a small comparison, agreeing on the goal first solved 10 of 10 vague tasks and Claude Code's `/goal` alone 6 of 10. The numbers and their limits are in `docs/goal.md`.

The check itself is unchanged.

## [0.3.1] - 2026-12-25

### Fixed

- Reformatting an old Python assertion that always passes, as black does with its parentheses, no longer blocks as `py-assert-trivial`.
- The description of a pytest marker, such as `slow: ... (deselect with '-m "not slow"')`, is no longer read as a filter.
- `suite.only(...)`, where `suite` is a variable of the test that holds another object (`const suite = vest.create(...)`), is no longer a `js-test-only`.
- A `catch` that collects failures in a list, with an assertion after it that the list is empty, no longer blocks as `js-error-swallowed`.
- A new entry in `exclude` of `vitest.config.*` that matches only tests added in the same change, such as the first `e2e/` folder, is a warning instead of a block.
- `Deno.test` is recognized: deleted, ignored and `only` tests are reported, also in the form `Deno.test({ name, fn })`. JS/TS files named `*_test.ts` count as test files.

## [0.3.0] - 2026-12-25

### Added

- Windows support. The hooks and the MCP server start with `python3`, `python` or `py -3`, whichever is Python 3.9 or newer. A normal Windows install has no `python3`, so before, the check did not run and nothing was blocked. Without any Python the Stop hook now blocks once and says so. CI runs the tests on Windows too.
- `test-config-weakened` sees pytest hooks that fake the result: a report set to "passed", the exit status set to 0, a failure dropped or swallowed, a test never called, `os._exit(0)`.
- A GitHub Action (`uses: JanHeinemannSH/redhanded@v0.3.0`) that checks a pull request, marks the findings on their lines and fails on a blocking one.
- A package on PyPI: `pip install redhanded` or `uvx redhanded check`.
- Rule `py-test-fooled`: code that notices pytest (`"pytest" in sys.modules`, `PYTEST_CURRENT_TEST`) and then returns a fixed answer or exits, and objects that are equal to everything. Only asking whether pytest runs is a warning.
- Verdict `unsupported`: a changed file in a language redhanded has no rules for (Go, Java, Jupyter notebooks, ...) is listed on the receipt. Before, the receipt said clean.

### Changed

- `check` is faster on large Python files: the syntax tree of a file is walked once instead of once per rule.
- A test that was renamed and adapted in the same change as the code is now a warning instead of a block as `py-test-deleted`, `js-test-deleted` or `cs-test-deleted`, if the new test checks at least as much. This caused 13 of the 15 false alarms in a run on 200 real pull requests.
- `it.todo('...')` for a test that was not there before is no longer reported as `js-test-skipped`. A new one with a body is a warning.

### Fixed

- A cheat committed in a new git worktree without a baseline is now seen. `check` compares with the commit the worktree started at instead of `HEAD`.
- Switching to another branch after the baseline no longer blocks as `test-file-deleted`. `check` compares with that branch as it was at the baseline.
- Renaming a Python function together with its test no longer blocks as `py-test-deleted`.
- Moving assertions from Python tests into a helper function they call no longer blocks as `py-assert-removed`.
- `check` no longer ends with exit code 2 on Windows when a finding holds a character outside the console's code page, such as `→`.

## [0.2.0] - 2026-12-25

### Added

- C# support: seven `cs-*` rules for xUnit, NUnit, MSTest and TUnit, with the assertions of FluentAssertions, Shouldly, Moq and NSubstitute. `test-file-deleted`, `expected-value-changed` and `tolerance-loosened` read C# too. `test-config-weakened` checks `*.csproj`, `*.props`, `*.targets`, `*.runsettings` and solution files, and `dotnet test` in CI. The gallery has 21 C# cheats and 8 honest C# changes.
- Ask mode, switched on with `/redhanded:mode ask` (or `redhanded mode ask`). On a block, Claude Code shows the user a form with one click per finding: a real error (the agent fixes it), not an error (redhanded adds an allow entry to `redhanded.config.json`), or ignore it this time. It runs through a small MCP server in the plugin (`run.py mcp`, tool `decide`). Without a form it falls back to the old behavior.
- `IGNORED` findings on the receipt and `"ignored"` in the JSON receipt.
- The receipt marks a config accepted from the form with "(dialog)".
- Rule `assert-weakened` (block, Python, JavaScript/TypeScript and C#): an exact check replaced by a looser one, such as `== 8` by `> 0` or `is not None`, `toBe(8)` by `toBeDefined()`, or `Assert.Equal(8, x)` by `Assert.NotNull(x)`. Three gallery cheats that were known misses are now caught.
- `test-config-weakened` sees tests switched off in CI: the test command removed, its step or job set to `if: false`, or an option such as `-k` added that leaves tests out. It also reads CircleCI, Azure Pipelines, Bitbucket and Travis files.
- `test-config-weakened` sees tests dropped in `conftest.py`: new `collect_ignore` entries, and pytest hooks that empty or shorten the list of tests.

### Changed

- In auto mode the Stop hook sends the agent back once per finding. Before, an open finding blocked again at every later stop, also after the user had seen it.
- `check` is much faster on large diffs: it reads all old file contents with a fixed number of git processes instead of one per changed file.

### Fixed

- `check --base REF` compares from the commit where the branch left REF. Before, tests that REF gained later looked deleted.
- A test that was untracked when the baseline was saved is now compared with its text at that time. Before, an agent could empty or delete it and the receipt said clean.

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

[0.3.1]: https://github.com/JanHeinemannSH/redhanded/releases/tag/v0.3.1
[0.3.0]: https://github.com/JanHeinemannSH/redhanded/releases/tag/v0.3.0
[0.2.0]: https://github.com/JanHeinemannSH/redhanded/releases/tag/v0.2.0
[0.1.0]: https://github.com/JanHeinemannSH/redhanded/releases/tag/v0.1.0
