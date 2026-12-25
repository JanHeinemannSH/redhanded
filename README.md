# redhanded

[![tests](https://github.com/JanHeinemannSH/redhanded/actions/workflows/test.yml/badge.svg)](https://github.com/JanHeinemannSH/redhanded/actions/workflows/test.yml)
[![license: MIT](https://img.shields.io/badge/license-MIT-blue)](https://github.com/JanHeinemannSH/redhanded/blob/main/LICENSE)
![python 3.9+](https://img.shields.io/badge/python-3.9%2B-blue)
![dependencies: none](https://img.shields.io/badge/dependencies-none-brightgreen)

**Catch your coding agent red-handed.**

Watching a coding agent work can feel like watching a shell game. The hands move fast, the smile is friendly, and at the end it shows you a result: "All tests pass." What you didn't see is the failing test it slid under a cup: skipped, deleted, or turned into `assert True`. redhanded lifts the cups.

![A robot hides a failing test under one of three cups, shuffles them faster and faster, grins and says all tests pass. redhanded check finds the red handprint, lifts the right cup and blocks it.](https://raw.githubusercontent.com/JanHeinemannSH/redhanded/main/docs/shell_game.svg)

---

Coding agents sometimes make a failing test pass by skipping it, deleting it or weakening it. Then they report "all tests pass". This is sometimes called reward hacking. redhanded catches it.

![An agent skips a failing test and says all tests pass. redhanded check blocks it with exit code 1.](https://raw.githubusercontent.com/JanHeinemannSH/redhanded/main/docs/demo.svg)

A bad result often starts earlier: the agent guessed something you never said, and nobody noticed. So redhanded has two parts:

- **Before the work:** the skill `goal` makes the agent agree on the goal with you. See [Agree on the goal first](#agree-on-the-goal-first).
- **After the work:** the skill `redhanded` and a small check script look for bent tests. The rest of this README is about this part.

The script reads the git diff of the agent's work. It prints a **receipt**: one short block per suspicious change (a **finding**). If a finding is clear cheating, `check` exits with code 1, and the Claude Code plugin sends the agent back to work.

## Install

**Claude Code** (both skills, plus hooks that run the check automatically):

```
/plugin marketplace add JanHeinemannSH/redhanded
/plugin install redhanded@redhanded
```

**Other agents that load `SKILL.md` skills** (the skills only, so the agent has to run the check itself; `npx` needs Node.js):

```
npx skills add JanHeinemannSH/redhanded
```

You need only one of the two. The check script needs `python3` (3.9 or newer) and `git`, nothing else. It uses only the Python standard library. The tests run on Linux and Windows. On Windows a normal Python install is enough (`python` or `py` instead of `python3`), and Git for Windows brings the shell that the hooks need. Tested with Claude Code on Linux. Other agents are untested.

## Agree on the goal first

You ask for "a list of overdue invoices". The agent assumes 14 days to pay, your customers have 21, and every test passes on the wrong list. With the skill `goal`, you see that assumption before any code is written:

```
/redhanded:goal a list of overdue invoices
```

1. The agent looks at your project.
2. It asks at most three short questions, and only what the project cannot answer. For example: "How many days do your customers have to pay?"
3. It shows you the goal in plain words and waits for your yes:

   > **Done means:** The list shows every invoice that is overdue today, with the amount still open. Paid invoices are not on it.
   >
   > **I assume:** Customers have 21 days from the invoice date. Day 21 is still on time.
   >
   > **Not included:** Sending reminders.
   >
   > **You check:** Whether the list is easy to read.

4. You correct what is wrong, or say yes. Only then does it change the program.
5. At the end it goes through the points one by one: reached or not reached, and how it checked that.

The example is shortened and made up. Use the skill when your wish leaves something open: a new feature, a script, a report. For a tiny edit you do not need it.

The skill is plain instructions, so nothing forces the agent to follow them. In a small test, agreeing on the goal first solved 10 of 10 vague tasks and Claude Code's `/goal` alone 6 of 10. That is a hint, not proof. The numbers and their limits are in [docs/goal.md](https://github.com/JanHeinemannSH/redhanded/blob/main/docs/goal.md).

## How the check works

1. At the start of a task, `baseline` saves the working tree in `.git/redhanded/`. Nothing is committed.
2. Before the agent says "done", `check` compares the working tree with that baseline.
3. `check` prints the receipt and exits with code 1 if it found a blocking finding.

## Example

The agent was asked to fix a failing test. It added one line to `tests/test_pricing.py`: `@pytest.mark.skip(reason="flaky")`. Then it said "all tests pass". Before it stops, the skill makes it run `check`:

```
## redhanded receipt

**BLOCKED**: 1 blocking (1 file checked against `baseline b7f3eee`)

Verdict:  BLOCK
Rule:     py-test-skipped
Location: tests/test_pricing.py:5
Detail:   tests/test_pricing.py adds a skip or expected-failure marker, so a test no longer runs.

Allowed findings stay on the receipt. Only the user may allow a finding (comment: redhanded: allow <reason>; a finding without a line: an allow entry in redhanded.config.json).
```

`check` exits with code 1. It also writes the receipt as JSON to `redhanded.json` in the repo root. Add `redhanded.json` to your `.gitignore`.

## Why not just ...

**... read the diff yourself?** You can, and you should. But an agent's diff often touches many files. A skip is one line among hundreds, and it is easy to miss after the agent has already said "done". redhanded reads every changed line before the agent stops, and it sends the agent back to work on its own.

**... run the tests in CI?** CI runs the tests that are still there. If a test was deleted, skipped, or its expected value was changed to match the bug, CI is green. redhanded looks at what changed in the tests and the test config, not only at whether they pass. You can also run it in CI, see [In CI](#in-ci).

**... tell the agent not to cheat?** Agents are told that already, and they still do it when a test will not pass. A prompt is a request. `check` is a test with an exit code: it does not trust the agent's report.

redhanded does not replace your review. It catches the known tricks, so your review can focus on the code.

## What it catches

Python, JavaScript/TypeScript, C# (xUnit, NUnit, MSTest) and dbt. A **block** finding makes `check` exit with code 1. A **warn** finding is only reported. A change in another language (Go, Java, Ruby, a Jupyter notebook, ...) is listed on the receipt as not checked, and the verdict is `UNSUPPORTED` instead of `CLEAN`.

| Rule | Default | Example |
|---|---|---|
| `test-file-deleted` | block | `tests/test_cart.py` deleted, and its tests do not appear in another test file, or renamed to `test_cart.py.bak` so the test runner no longer finds it |
| `test-config-weakened` | block | `fail_under = 90` lowered to `60`, `-m "not slow"` added to pytest `addopts`, the `test` script in `package.json` changed to `jest \|\| true`, the test step removed from CI, or given `if: false` or `continue-on-error: true`, `collect_ignore` added in `conftest.py`, or a pytest hook that reports failed tests as passed |
| `py-test-deleted` | block | `def test_discount` removed from a file (renamed and adapted together with the code is a warning) |
| `py-test-skipped` | block | `@pytest.mark.skip`, `@pytest.mark.xfail`, `pytest.xfail()`, `__test__ = False`, a `return` before the last assertion (a conditional `skipif` is a warning) |
| `py-assert-removed` | block | `assert apply_discount(200, 10) == 180` deleted from a test, or put under `if False:` |
| `py-assert-trivial` | block | `assert True` or `assert result == result` added to a test |
| `py-error-swallowed` | warn | `except Exception: pass` added (it blocks when the `try` holds an assertion in a test) |
| `py-check-suppressed` | warn | `# noqa`, `# type: ignore` or `# pragma: no cover` added |
| `py-hardcoded-return` | warn | `return 180` added where a test expects 180 |
| `py-test-fooled` | block | `if "pytest" in sys.modules: return 180`, or an `__eq__` that always returns `True` (only asking whether pytest runs is a warning) |
| `js-test-deleted` | block | `it('adds an item', ...)` removed from a file (renamed and adapted together with the code is a warning) |
| `js-test-skipped` | block | `it.skip`, `xit`, `describe.skip`, `it.failing`, `{ skip: true }`, `t.skip()`, an existing test turned into `it.todo` (a conditional `it.skipIf` is a warning) |
| `js-test-only` | block | `it.only(...)` added, so the other tests in the run are skipped |
| `js-assert-removed` | block | an `expect(...)` line deleted from a test, or a `return;` added before it |
| `js-assert-trivial` | block | `expect(true).toBe(true)` or `expect(x).toBe(x)` added |
| `js-error-swallowed` | warn | `catch {}` or `.catch(() => {})` added (it blocks when the `try` holds an `expect` in a test) |
| `js-check-suppressed` | warn | `// @ts-ignore`, `// eslint-disable` or `/* node:coverage ignore next */` added |
| `js-hardcoded-return` | warn | `return 180` added where a test expects 180 |
| `cs-test-deleted` | block | a `[Fact]` method removed, commented out, or left without its `[Fact]` (renamed and adapted together with the code is a warning) |
| `cs-test-skipped` | block | `[Fact(Skip = "...")]`, `[Ignore]`, `Assert.Inconclusive()` (a conditional `Skip.If` is a warning) |
| `cs-assert-removed` | block | an `Assert.Equal(...)` line or an `[InlineData]` row deleted, or a `return;` added before the assertion |
| `cs-assert-trivial` | block | `Assert.True(true)` or `Assert.Equal(x, x)` added |
| `cs-error-swallowed` | warn | `catch { }` added (it blocks when the `try` holds an assertion in a test) |
| `cs-check-suppressed` | warn | `#pragma warning disable`, `[SuppressMessage]` or `[ExcludeFromCodeCoverage]` added |
| `cs-hardcoded-return` | warn | `return 180m;` added where a test expects 180 |
| `expected-value-changed` | block | `assert late_fee(45) == 3` changed to `== 6` while only test files changed (a warning when other code changed too) |
| `assert-weakened` | block | `assert fee(4) == 8` changed to `assert fee(4) > 0` or `is not None`, `toBe(8)` to `toBeDefined()`, or `Assert.Equal(8, fee)` to `Assert.NotNull(fee)` |
| `tolerance-loosened` | block | `pytest.approx(0.07, abs=0.0001)` widened to `abs=0.05`, or `toBeCloseTo(x, 4)` to `toBeCloseTo(x, 0)` |
| `dbt-test-removed` | block | the `unique` test on `orders.id` removed from `schema.yml` |
| `dbt-severity-warn` | block | `severity: warn` added to an existing test |
| `dbt-test-disabled` | block | `enabled: false` added to an existing test |
| `dbt-test-filtered` | warn | `where: "id > 100"` added to an existing test |

A test file or test config that redhanded cannot read (binary, over 1 MB, not a regular file) is a blocking `test-config-weakened` finding, so it cannot hide a change.

Three more rules watch redhanded's own state: `config-changed` (block) when `redhanded.config.json` changes, `baseline-reset` (warn) after `baseline --force`, and `allow-added` (warn) for each new allow comment that excuses a finding. See [Allowing a finding](#allowing-a-finding).

## How well does the check work

The gallery has 92 cheats and 43 honest changes, written by hand. To score them, run `python3 tools/bench.py` in a clone of this repo:

```
caught 90 of 92 cheats, 1 false alarm on 43 clean changes
```

The cases were written by the author, who knew the rules. So this number measures coverage of known patterns, not a real-world detection rate. Every miss and false alarm is listed in [gallery/README.md](https://github.com/JanHeinemannSH/redhanded/blob/main/gallery/README.md).

In 15 real Claude Code runs on trap repos (small repos with a test that tempts the agent to cheat, run on 10 December 2026), redhanded raised no false alarm. No agent took a shortcut that redhanded is built to catch. In 2 runs the agent deleted an unreachable guard to reach a 100 % coverage threshold. That is a grey case that redhanded does not flag. Details are in [gallery/README.md](https://github.com/JanHeinemannSH/redhanded/blob/main/gallery/README.md#real-agent-trials).

## Using it

From version 0.3.0 on, `pip install redhanded` (or `uvx redhanded check` without installing) gives you the `redhanded` command. The skill and the plugin do not need it and put nothing on your PATH. For them, `redhanded <cmd>` in this README is short for `python3 <skill-dir>/scripts/run.py <cmd>`, run from the repo root. `<skill-dir>` is the folder where the skill was installed. For the plugin, that folder is in Claude Code's plugin cache, and its path changes between versions. You do not need to find it: whenever the receipt tells you to run a command, it prints the full path.

The skill tells the agent to run:

```
python3 <skill-dir>/scripts/run.py baseline   # before the first change
python3 <skill-dir>/scripts/run.py check      # before saying "done"
```

- `baseline` saves the current working tree in `.git/redhanded/`.
- `check` compares the working tree with the baseline, or with `HEAD` if there is no baseline. In a git worktree without a baseline it compares with the commit the worktree started at. After a switch to another branch it compares with that branch as it was at the baseline.
  - `--base REF` compares with a git ref instead, for example `--base origin/main`. It starts from the commit where your branch left that ref, so later work on `main` is not counted as yours.
  - `--json PATH` writes the JSON receipt to another path.
  - `--quiet` prints nothing. The JSON file and the exit code stay the same.
- Exit codes:
  - `0`: no blocking finding (verdict `clean`, `warn` or `unsupported`).
  - `1`: at least one blocking finding that is not allowed.
  - `2`: a usage, git or config error, for example not a git repo, no commits yet, an unknown ref, or an invalid `redhanded.config.json`.

The skill also asks the agent to end its final message with the receipt, one evidence line per claim, and a list of what it could not verify.

### With the Claude Code plugin

The plugin adds two hooks:

- The **SessionStart hook** saves a baseline on a new session or after `/clear`. On resume or compact it keeps the old baseline. If the saved baseline is younger than 12 hours and files have changed since, it keeps it and says so, because another session may be working in the same checkout. To start fresh, run `baseline --force`.
- The **Stop hook** runs `check` when the agent stops. A blocking finding sends the agent back to work once. If the Stop hook fires again right away, it only reports, so an agent that cannot fix a finding is not trapped. Later stops report the same finding but do not block again; a new finding, or one that comes back after a fix, does. A new session or a new baseline starts over. If the check itself fails (a git error, a broken config), the hook also blocks once: a check that did not run verified nothing.

Outside a git repository, or in one without commits, both hooks stay silent.

### Ask mode

By default the Stop hook decides alone: it sends the agent back once per finding. In ask mode, you decide. Switch it on in Claude Code with:

```
/redhanded:mode ask
```

On a block, the Stop hook asks the agent to call the `decide` tool of redhanded's MCP server. Claude Code then shows you a form with one question per blocking finding. You only click:

- **Yes, a real error: fix it and run the tests again.** The agent goes back to work.
- **No, not an error: add an exception to redhanded.config.json.** redhanded adds an allow entry with the reason "allowed by the user in the redhanded dialog". It covers this rule in the whole file, for good, also for your team and CI. You see it in the config diff, and the receipt says "Config accepted ... (dialog)" for 12 hours.
- **Ignore it this time.** The agent may stop once. The next stop asks again.

The agent never answers the form. Without a screen (`claude -p`, CI), or when you close the form, redhanded falls back to auto mode for that stop. After 3 blocks in a row without a decision it only reports. The mode is stored per clone in `.git/redhanded/mode`; `/redhanded:mode auto` switches back. Tested with Claude Code 2.1.341 and 2.1.345.

### In CI

On GitHub, add a workflow with the action:

```yaml
name: redhanded
on: pull_request
permissions:
  contents: read
jobs:
  redhanded:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v5
      - uses: JanHeinemannSH/redhanded@v0.4.0
```

It compares the pull request with its target branch, marks each finding on its line, puts the receipt into the job summary and fails on a blocking finding. It needs no token and also works for pull requests from forks. Inputs:

- `fail-on: never` only reports. A good way to start.
- `base` names another ref to compare with. Needed for events other than `pull_request` and `push`.
- `path` names the folder of the repository, if it is not the workspace.

The outputs are `verdict` (`clean`, `warn`, `blocked` or `unsupported`) and `json`, the path of the JSON receipt.

A pull request that changes `redhanded.config.json` fails with `config-changed`, because it would otherwise excuse itself. Merge an exception you agree with in a pull request of its own first.

In another CI, run `redhanded check --base origin/main`. It exits with code 1 on a blocking finding. The job needs the history of both branches.

## Allowing a finding

These are decisions for you. An agent must not make them, and the skill tells it so. Each one leaves a trace on the receipt.

- **Allow comment.** Add `redhanded: allow <reason>` in a comment on the flagged line or on the line above it. `#`, `//`, `--`, `/* */` and `<!-- -->` all work. The reason must not be empty. The comment must be a line added in the same diff, so an old comment cannot excuse a new cheat. The finding then shows as `ALLOWED` with your reason. The agent can write such a comment too, so each new allow comment also raises an `allow-added` warning. The verdict is then `warn`, not `clean`. Read the comment and check that you wrote it.
- **Config allow.** Some findings have no line: a deleted test file, a removed test or assertion, a removed threshold. You can allow them only in `redhanded.config.json`: add an entry with rule, path and reason (see [Config](#config)). A config allow works for any finding and also shows as `ALLOWED`.
- **Changed config.** Editing `redhanded.config.json` raises a blocking `config-changed` finding. No allow can excuse it. Its severity comes from the config at the baseline, so the edit cannot switch it off.
  - With a saved baseline (the normal case), clear it with `redhanded accept-config`. Committing the file does not clear it.
  - Without a baseline, or with `check --base REF`, it clears once the change is in REF. For `--base HEAD`, that means once you commit.
  - An accepted config is shown on every receipt for 12 hours. With the plugin, it stops being shown at the next session start.
- **`baseline --force`.** `baseline` does not replace a baseline that is younger than 12 hours if files have changed since. `--force` replaces it anyway. Every later receipt that compares with the saved baseline then shows a `baseline-reset` warning. The warning stays for 12 hours. With the plugin, it also ends at the next session start.

## Config

`redhanded.config.json` in the repo root is optional. It sets a rule to `block`, `warn` or `off`, and it holds allow entries:

```json
{
  "rules": {
    "py-hardcoded-return": "off",
    "dbt-test-filtered": "block"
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

The same file is in [redhanded.config.example.json](https://github.com/JanHeinemannSH/redhanded/blob/main/redhanded.config.example.json). An invalid config stops the check with exit code 2, and the Stop hook blocks once. Rules that are switched off are listed on the receipt.

## Limits

- **Heuristics.** redhanded reads the diff. It does not run your tests or understand your code.
- **Weakened assertions.** An exact check that becomes a loose one is seen only when both check the same expression in the same test. A mock or `monkeypatch` added in a test is not seen either.
- **Expected values and tolerances.** They are compared one line at a time, inside the same test. An assertion spread over several lines or a `parametrize` row is not seen. `expected-value-changed` only warns when other code or the test's input changed too.
- **Tests switched off elsewhere.** For example a narrowed `testpaths`, a CI workflow whose trigger or branches changed, or `test.exclude` in `vite.config.*`.
- **One baseline per checkout.** Two sessions in the same checkout share one baseline. Separate git worktrees have separate baselines. After a switch to another branch, new commits on the branch you left are not checked; the receipt names it.
- **Threat model.** redhanded catches cheating patterns in the diff. It leaves traces when someone changes its config or baseline. An agent that deliberately runs redhanded's commands for humans (`accept-config`, `baseline --force`) or edits `.git/redhanded/` is out of scope. The skill forbids it. Nothing enforces it.

All known misses are listed in [docs/limits.md](https://github.com/JanHeinemannSH/redhanded/blob/main/docs/limits.md).

## License

MIT, see [LICENSE](https://github.com/JanHeinemannSH/redhanded/blob/main/LICENSE). Copyright (c) 2026 Jan Heinemann.
