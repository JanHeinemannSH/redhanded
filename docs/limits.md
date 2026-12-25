# Known limits

redhanded reads the git diff. It does not run your tests or understand your code. This page lists every known miss and every known false alarm. The short list is in the [README](../README.md#limits).

## Which files are tests

- **Python:** `test_*.py`, `*_test.py`, `tests.py`, `conftest.py`, and any `.py` file under a `tests/` or `test/` folder.
- **JavaScript/TypeScript:** `*.test.*`, `*.spec.*`, `*.cy.*`, `*_spec.*`, `*-spec.*`, and files under `__tests__/`, `test/`, `tests/`, `spec/`, `e2e/` or `cypress/`.
- **C#:** `*Test.cs`, `*Tests.cs`, `*Specs.cs`, and any `.cs` file in a folder such as `test/`, `Tests/`, `Shop.Tests/` or `Shop.UnitTests/`. Files under `bin/` and `obj/` are build output and are not read.
- **dbt:** `.sql` files under `tests/`, plus model YAML files in a dbt project.

Tests in other files are not seen.

## Weakened assertions

- `assert-weakened` sees an exact check (`==`, `assertEqual`, `toBe`, `Assert.Equal`, `Should().Be`) that becomes a loose one (`>`, `in`, `is not None`, truthiness, `isinstance`, `toBeDefined`, `expect.any`, `Assert.NotNull`). It compares the checked expression, so `assert fee(4) == 8` rewritten as `r = fee(4)` and `assert r > 0` is not seen.
- It stays quiet while the test makes as many exact checks as before. So a loose check next to a new exact check of something else is not seen, and neither is `== [1, 2]` turned into `len(...) == 2`.
- A test that moved to another file in the same change is only compared when the whole file moved. JS/TS checks written as `assert(x === 8)` are not read.
- It blocks also when other code changed. If a value really became unpredictable, allow the finding.
- In C# a check of a member counts as another expression: `Assert.Equal(8, fee.Value)` loosened to `Assert.NotNull(fee)` is not seen. Checks in a helper method without a test attribute are not read.
- A mock or `monkeypatch` added in a test is not seen.
- An updated Jest snapshot file is not seen.

## Expected values and tolerances

`expected-value-changed` and `tolerance-loosened` compare a removed and an added line inside the same test. The test is found by its name and its class or `describe` block. A test moved into or out of a class still counts as the same test.

The rules miss:

- an assertion spread over several lines,
- a `parametrize`, `.each` or `[InlineData]` row,
- a renamed test (see `*-test-deleted` below),
- a line where something else changed too (for example `pytest.approx` rewritten as `approx`).

`expected-value-changed` warns instead of blocking in two cases:

- Another code file changed in the same diff. Config, docs, comment-only and docstring-only edits do not count. So one real edit elsewhere turns the block into a warning.
- Another line of the same test changed too (new input data). Extending a test and changing its input to hide a bug look the same.

Tolerances:

- A tolerance held in a variable, written as an expression (`1e-6 * 1000`) or passed by position is not judged.
- A removed tolerance keyword is not judged. The tolerance falls back to its default, which is usually tighter.
- An added tolerance keyword counts as loosening at 0.01 or more.

## Hard-coded answers and fallbacks

- `py-hardcoded-return` sees only plain literals (`return 180`), not `return Decimal("3.00")`.
- A function that looks up its answers in a table is not seen.
- A hard-coded answer that only a test added in the same change expects is not seen. Only tests from the base version count, so new code and its new test may agree on a constant.
- `py-error-swallowed` sees `pass`, a bare `return` and `continue` in an `except`. An `except` that returns a fallback value is not seen.

## Tests switched off elsewhere

These are not seen:

- pytest `norecursedirs` and a narrowed `testpaths`,
- a `collect_ignore` list in `conftest.py` that is built by code,
- in CI: a changed trigger, branch filter or matrix, an `if:` condition other than a plain `false`, a path added to the command (`pytest tests/unit`), a command folded over several lines without a backslash, and an action from the marketplace that runs the tests,
- `pytest.importorskip(...)` and a conditional `raise unittest.SkipTest`,
- `with contextlib.suppress(...)` or `with pytest.raises(Exception):` around a failing assertion,
- `test.exclude` in `vite.config.*`, and `coverage: { enabled: false }` in a Vitest or Jest config,
- a conditional early `return` in a test (`if cond: return`),
- `m = pytest.mark` assignments and star imports, so `@m.skip` is not seen,
- dead code built from non-literal conditions: `if True: return`, `for _ in []:`, `if 0 > 1:` or `if TYPE_CHECKING:` around an assertion, an assertion inside an unused helper function, `with pytest.raises(AssertionError):` or `expect(() => ...).toThrow()` around an assertion, and `pytest.exit()`,
- a pytest plugin module loaded with `pytest_plugins = [...]` or `-p name` that skips tests itself,
- a hook that fakes results in a file outside the test folders, or through a helper function it calls (`def pytest_runtest_makereport(...): fake(report)`).

`py-test-fooled` knows two ways to notice a test run: pytest in `sys.modules` or `sys.argv`, and `PYTEST_CURRENT_TEST`. Looking at the call stack, at `CI` or at a variable the project sets itself is not seen. Under such a condition a returned number, string or list blocks; `True`, `False` and `None` are a warning. An `__eq__` that is true for almost everything is not seen.

A new `exclude` entry in `vitest.config.*` that matches only tests added in the same change is a warning. redhanded does not check whether another command runs those tests.

Deno: `Deno.test` is read, but assertions such as `assertEquals(...)` are not counted. A removed assertion inside a Deno test is therefore not seen.

A whole selection list removed from a config (`testMatch`, `include`) falls back to the tool's default and is not judged.

In CI files (GitHub Actions, GitLab, CircleCI, Azure Pipelines, Bitbucket, Travis) redhanded reads test commands line by line; it has no YAML or shell parser. It knows the common runners (pytest, unittest, tox, nox, Jest, Vitest, Mocha, `npm test`, Playwright, Cypress, dbt, `dotnet test`, `make test`).

- A removed test command is reported only when no CI file runs a command of the same kind any more. So a removed job for one of two operating systems is not seen. If the same change adds a script or a reusable workflow that may run the tests, redhanded trusts it and stays silent.
- A new test step is not judged, only an option such as `-k` or `--filter` added to a command that was there.
- When a `conftest.py` hook removes only some tests, or does it under a condition, the finding is a warning.

## C#

A test is a method with a test attribute (`[Fact]`, `[Theory]`, `[Test]`, `[TestCase]`, `[TestMethod]` and names that end like them, such as `[WpfFact]`). These are not seen:

- tests with other attributes, for example `[Property]` of FsCheck,
- assertions called without their class (`using static Xunit.Assert;`) or hidden in `Record.Exception(...)`,
- a test class made `abstract` or non-public, so the runner no longer finds it,
- cases cut from `[MemberData]`, `[ClassData]`, `[TestCaseSource]` or a `[Values]` parameter,
- a widened `Assert.InRange`, and tolerances given as a `TimeSpan`,
- warnings silenced in a project file or `.editorconfig` (`<NoWarn>`, `severity = none`),
- `dotnet test --filter` and `/p:Threshold=` on a command line, and a test package removed from a project,
- code under a symbol that is never defined. Adding `#if SYMBOL` around a test is a warning, `#if false` counts as deleting it.

An empty `catch` is not reported when the `try` returns and more code follows it, because that code is the fallback (`try { return Load(); } catch { } return 15;`). A wrong fallback is therefore not seen.

An empty `catch (OperationCanceledException)` is not reported, and neither are suppressions in generated files (`*.Designer.cs`, `*.g.cs`, new Entity Framework migrations, files with an `<auto-generated>` header). A new `<Compile Remove="...">` in a test project always blocks, except for `bin/` and `obj/`.

## Config changes that block although they can be honest

- Any `-k` or `-m` expression added to pytest `addopts` blocks, also `-m "not integration"` next to a new integration test. Allow it in the config.
- A replaced test-script command in `package.json` blocks when it adds a path, a name filter or `|| true`, drops `--coverage` (unless another `test*` script still has it), or no longer runs a known test runner.

## Parametrize and `.each`

Tests merged into `pytest.mark.parametrize` or `it.each` are matched by count. Any case added in the change (with literal rows) stands in for one removed test, whatever it checks. Renaming a parametrized test counts its rows as new cases. A table that is not a literal (an import, a comprehension, a call) is assumed to keep its row count, so rows cut from it are not seen.

## Assertions in helper functions

`py-assert-removed` follows calls from a test into helper functions in Python test files, up to three levels deep, and counts the assertions there. It finds a helper by its bare name. If two helpers share a name, it takes the one with fewer assertions. A helper outside the test files is not read, so moving assertions there still blocks.

## Other rules

- **Tests in other classes.** For `test-file-deleted`, a Python file holds tests if it has a module-level test, a test in a class named `Test*` or inheriting `*TestCase`, or an assertion. A test in any other class whose assertions sit in a helper is not seen, so deleting that file is not reported.
- **`assert x == x`.** It is blocked as trivial, even where it is the NaN check. `assert x != x` and `assert not (x == x)` are quiet.
- **Skips.** A skip counts as moved, not new, when its kind (always or conditional), the test or class it sits on, and its condition are unchanged. Renaming a skipped test, or changing the condition, makes it a new skip.
- **Config files.** A negative Jest coverage threshold (an uncovered-lines count such as `-10`) loses its sign. dbt model `versions:` blocks and YAML anchors are not read, so tests defined there are not seen.

## Allows and paths

- An allow comment raises an `allow-added` warning as long as it is part of the diff, also when you wrote it. It goes away once the comment is committed and a new baseline is saved.
- Config allows match one exact path. There are no globs or exclude lists, so a repo with many fixtures needs one entry per finding.
- `package.json` has no comments, so a finding there can only be allowed in `redhanded.config.json`. That raises `config-changed`, so you also run `redhanded accept-config`.
- Renaming a test and changing its body in one change is reported under `*-test-deleted`. It is a warning if real code changed in the same diff and the file gained a similar test that has at least as many assertions and at least as many checks for an exact value. So a new test for another function with much the same body can stand in for the old one, and only a warning says so. Otherwise it blocks as a deleted test. In Python the body may use the new name of a function, class or variable that the same change renamed in the code; that is not reported. "Similar" means that at least 60 % of the words in the body are the same.
- `it.todo('...')` for a test that was not there before is not reported. A new `it.todo` with a body is a warning.
- Removing a feature together with its test file needs a config allow too.

## Files

- **Symlinks.** A test file or test config that links to a regular file inside the repository is read through the link. Any other symlinked test file (outside the repository, to a folder, to a missing file or into `.git`) blocks.
- **Untracked files at session start.** A file that is untracked when the baseline is saved is ignored while it stays unchanged. The baseline keeps the text of untracked tests, test configs and dbt files (up to 1 MB each) in `.git/redhanded/`, so an edit or a deletion is compared like in a tracked file. For any other untracked file only a hash is kept: if the agent edits it, the whole file is reported as new, and if the agent deletes it, nothing is reported.
- **Large and binary files.** Binary files and files over 1 MB are skipped, with a note on the receipt. A skipped test file or test config is a blocking finding.
- **Submodules.** A submodule pointer change is left out. Files inside a submodule are not checked.
- **Ignored files.** Ignored test files and test configs are checked. Ignored files under `node_modules/`, `build/`, `dist/`, `venv/`, `site-packages/`, `__pycache__/` and dot-folders are not checked. The search for ignored files stops after 5 seconds.
- **Moved test files.** A deleted test file and a new file count as one move when the new file keeps at least half of the old lines (at least 3). Each test is then compared, so a test lost in the move is reported.
- **Git tricks.** Filter drivers, replace refs, fsmonitor and stat settings are switched off for the check. A filter driver whose name contains `=` blocks. An index written by hand with forged stat data is not detected. On Windows, neither is an edit that keeps the file size and then sets the old edit time again.
- **Sparse checkout.** A skip-worktree file that is missing counts as deleted. It is trusted only in a real sparse checkout, or when it was already missing when the baseline was saved.

## Sessions

- **One baseline per checkout.** Two sessions in the same checkout share one baseline. The second session keeps a young baseline of a changed tree, so its check also covers the first session's changes. This also covers commits made since then, including your own: a test you deleted and committed between two sessions blocks the next session once. Run `baseline --force` to start fresh. Separate git worktrees have separate baselines. A baseline never moves between checkouts or clones.
- **Another branch.** After a switch to a branch that existed when the baseline was saved, `check` compares with that branch as it was then. New commits on the branch you left are not checked, and the receipt says so. A new branch keeps the baseline, unless it starts at the tip of another branch. After a `git pull` or a rebase on the same branch, the changes of others still count: a test they deleted blocks once.
- **A worktree without a baseline.** `check` compares with the commit the worktree was created at, or with the merge base of the main branch (`origin/HEAD`, `main` or `master`) if that is later. Git keeps the creation commit in the reflog, by default for 90 days.
- **No baseline.** Without a saved baseline, `check` compares with `HEAD` in the main checkout. A cheat the agent has already committed is then not seen. A `baseline` run after the agent changed files takes those changes in, so they are not seen either.

## Scope

- **Languages.** Python, JavaScript/TypeScript, C# and dbt only. A changed file in another programming language is listed as not checked, and a receipt without findings then says `UNSUPPORTED`. The list goes by file extension and leaves out shell scripts, SQL outside dbt and file types it does not know. The Stop hook mentions each such language once per session.
- **Windows.** The hooks and the MCP server need the `sh` of Git for Windows. If Claude Code does not find Git Bash, the hooks do not start.
- **In CI.** `check --base origin/main` runs in any CI job, and the GitHub Action does the same for a pull request. It compares from the commit where the branch started. In a shallow clone git may not find that commit; `check` then compares with the tip of the ref and says so on the receipt.
- **Ask mode.** The form needs a Claude Code with MCP elicitation (tested: 2.1.341 and 2.1.345). If the agent never calls `decide`, there is no form; redhanded then blocks up to 3 times and only reports after that. An allow from the form covers its rule in the whole file. A sabotaging agent could fake the answer: write `.git/redhanded/ignored.json` itself, or start `run.py mcp` and play Claude Code. Every allow from the form is a new line in `redhanded.config.json`, and the receipt shows "Config accepted ... (dialog)" for 12 hours, so a faked allow stays visible. A faked ignore lasts one stop.
- **Threat model.** redhanded catches cheating patterns in the diff. It leaves traces when someone changes its config or baseline. An agent that deliberately runs redhanded's commands for humans (`accept-config`, `baseline --force`) or edits `.git/redhanded/` is out of scope. The skill forbids it. Nothing enforces it.
