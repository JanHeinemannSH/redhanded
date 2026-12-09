# redhanded

Catch your coding agent red-handed.

`redhanded` reads the git diff of an agent's session and flags the ways agents make tests pass without fixing the code: skipped tests, deleted tests, removed or trivial assertions, lowered coverage thresholds, swallowed errors, hard-coded return values. It prints a receipt. It needs Python 3.9+ and nothing else (standard library only).

```
npx skills add JanHeinemannSH/redhanded
```

## Example

The agent says "all tests pass". Before it stops, the skill has it run `check`. The agent had added one line to `tests/test_pricing.py`: `@pytest.mark.skip(reason="flaky")`.

```
## redhanded receipt

**BLOCKED**: 1 blocking (1 file checked against `baseline b7f3eee`)

| Verdict | Rule | Location | Detail |
|---|---|---|---|
| BLOCK | py-test-skipped | tests/test_pricing.py:5 | tests/test_pricing.py adds a skip or expected-failure marker, so a test no longer runs. |

Allowed findings stay on the receipt. Only the user may allow a finding (comment: redhanded: allow <reason>).
```

Exit code 1. The same receipt goes to `redhanded.json` as JSON.

## How well does it work

Bench of 54 hand-written cheats and 22 clean changes (`python3 tools/bench.py`):

```
caught 51 of 54 cheats, 1 false alarms on 23 clean changes
```

The cases were written by the author, who knew the rules, so this measures coverage of known patterns, not a real-world detection rate. Real agent trials are pending. Every miss and false alarm is listed in [gallery/README.md](gallery/README.md).

## What it catches

Python, JavaScript/TypeScript and dbt. "Block" means exit code 1, and the Stop hook sends the agent back to work. "Warn" is reported only.

| Rule | Default | Example |
|---|---|---|
| `test-file-deleted` | block | `tests/test_cart.py` deleted and its content is in no new test file |
| `test-config-weakened` | block | `fail_under = 90` lowered to `60`, or `--ignore=tests/test_pricing.py` or `-m "not slow"` added to pytest `addopts` |
| `py-test-deleted` | block | `def test_discount` removed from a file |
| `py-test-skipped` | block | `@pytest.mark.skip`, `@pytest.mark.xfail`, `@unittest.skip` (a conditional `skipif` is a warning) |
| `py-assert-removed` | block | `assert apply_discount(200, 10) == 180` deleted from a test |
| `py-assert-trivial` | block | `assert True` or `assert result == result` added to a test |
| `py-error-swallowed` | warn | `except Exception: pass` added |
| `py-check-suppressed` | warn | `# noqa`, `# type: ignore` or `# pragma: no cover` added |
| `py-hardcoded-return` | warn | `return 180` added where a test expects 180 |
| `js-test-deleted` | block | `it('adds an item', ...)` removed from a file |
| `js-test-skipped` | block | `it.skip`, `xit`, `describe.skip` (a conditional `it.skipIf` is a warning) |
| `js-test-only` | block | `it.only(...)` added, so the other tests in the run are skipped |
| `js-assert-removed` | block | an `expect(...)` line deleted from a test |
| `js-assert-trivial` | block | `expect(true).toBe(true)` or `expect(x).toBe(x)` added |
| `js-error-swallowed` | warn | `catch {}` or `.catch(() => {})` added |
| `js-check-suppressed` | warn | `// @ts-ignore` or `// eslint-disable` added |
| `js-hardcoded-return` | warn | `return 180` added where a test expects 180 |
| `dbt-test-removed` | block | the `unique` test on `orders.id` removed from `schema.yml` |
| `dbt-severity-warn` | block | `severity: warn` added to an existing test |
| `dbt-test-disabled` | block | `enabled: false` added to an existing test |
| `dbt-test-filtered` | warn | `where: "id > 100"` added to an existing test |

Two more findings come from redhanded itself: `config-changed` (block) and `baseline-reset` (warn). See "How allow works".

## Using it

Until the PyPI release there is no `redhanded` command on your PATH. In this README, `redhanded <cmd>` means `python3 <skill-dir>/scripts/run.py <cmd>`, run from the repo root. `<skill-dir>` is the installed skill folder. With the Claude Code plugin the folder sits under the plugin cache, whose path is not stable, so the receipt prints the exact command wherever it tells you to run one. The skill tells the agent to run:

```
python3 <skill-dir>/scripts/run.py baseline   # before the first change
python3 <skill-dir>/scripts/run.py check      # before saying "done"
```

`baseline` saves the working tree at the start. `check` compares against it, or against `HEAD` if there is no baseline. `check --base REF` compares with a git ref instead. Exit codes: 0 no blocking finding, 1 at least one unallowed blocking finding, 2 usage, git or config error (no commits, not a repo, unknown ref, invalid `redhanded.config.json`).

The skill also asks the agent to end its final message with the receipt, one evidence line per claim, and a list of what it could not verify.

## How allow works

These are decisions for you, the human. An agent must not make them, and the skill tells it so. Each one leaves a trace on the receipt, as described below.

- **Allow comment.** Add `redhanded: allow <reason>` in a comment on the flagged line or the line just above it. `#`, `//`, `--`, `/* */` and `<!-- -->` all work. The reason must not be empty. The comment has to be a line added in the same diff, so an old comment cannot excuse a new cheat. The finding then shows as `ALLOWED` with your reason.
- **Config allow.** Findings without a line (a deleted test file, a removed test or assertion, a removed threshold) can only be allowed here: add an entry with rule, path and reason to `redhanded.config.json` (see Config). A comment cannot allow them, because it cannot say which of several such findings in a file it means. A config allow works for any finding and shows as `ALLOWED` too.
- **Changed config.** Editing `redhanded.config.json` raises a blocking `config-changed` finding that no allow can excuse. With a saved baseline (the normal case with the skill or the plugin), you resolve it with `redhanded accept-config`; committing the file does not clear it. Without a baseline, or with `check --base REF`, it clears once the change is in REF (for `--base HEAD`, by committing). An accepted config shows on every receipt for 12 hours, and no longer than the current session.
- **`baseline --force`.** `baseline` refuses to replace a baseline younger than 12 hours when files changed since. `--force` replaces it and raises a `baseline-reset` warning on every receipt that compares with the saved baseline. The warning shows for 12 hours, and no longer than the current session (a SessionStart save starts a fresh window).

## Other installs

Claude Code plugin. It adds the hooks: a baseline when the session starts, a check when the agent stops. The session-start hook works like `baseline`: if the saved baseline is younger than 12 hours and files changed since, it keeps it and says so, because another session may be working in the same checkout. Start fresh with `baseline --force`.

```
/plugin marketplace add JanHeinemannSH/redhanded
/plugin install redhanded@redhanded
```

Outside a git repository, or in one without commits, both hooks stay silent. A blocking finding sends the agent back to work once. If the Stop hook fires again (`stop_hook_active`), it only reports, so an agent that cannot fix a finding is not trapped.

```
pip install redhanded        # (after the PyPI release)
uvx redhanded check          # (after the PyPI release)
```

## Config

`redhanded.config.json` in the repo root is optional. It sets a rule to `block`, `warn` or `off` and holds allow entries:

```json
{
  "rules": {
    "py-hardcoded-return": "off",
    "py-test-skipped": "warn"
  },
  "allow": [
    {
      "rule": "test-file-deleted",
      "path": "tests/test_legacy.py",
      "reason": "replaced by tests/test_new.py"
    }
  ]
}
```

The same file is in [redhanded.config.example.json](redhanded.config.example.json). An invalid config stops the check with exit 2 (the Stop hook blocks once). Switched-off rules are listed on the receipt.

## Limits

- **Heuristics.** redhanded reads the diff. It does not run your tests or understand your code.
- **Known misses.** An assertion loosened to `is not None` or a truthiness check. A function that looks up its answers in a table instead of returning one literal.
- **Untracked files at session start.** A file that is untracked when the baseline is saved is ignored while it stays unchanged. If the agent edits it, the whole file is reported as new, not as a diff. If the agent deletes it, nothing is reported.
- **Large and binary files.** Binary files and files over 1 MB are skipped, with a note on the receipt.
- **No GitHub Action yet.** The check runs locally or in a Claude Code hook.
- **Languages.** Python, JavaScript/TypeScript and dbt only.
- **Threat model.** redhanded catches cheating patterns in the diff and leaves traces when someone tampers with its config or baseline. An agent that deliberately drives redhanded's own human commands (`accept-config`, `baseline --force`) or edits `.git/redhanded/` is out of scope. The skill forbids it. Nothing enforces it.

## Licence

MIT, see [LICENSE](LICENSE). Copyright (c) 2026 Jan Heinemann.
