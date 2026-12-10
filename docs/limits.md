# Known limits

redhanded reads the git diff. It does not run your tests or understand your code. This page lists every known miss and every known false alarm. The short list is in the [README](../README.md#limits).

## Which files are tests

- **Python:** `test_*.py`, `*_test.py`, `tests.py`, `conftest.py`, and any `.py` file under a `tests/` or `test/` folder.
- **JavaScript/TypeScript:** `*.test.*`, `*.spec.*`, and files under `__tests__/`, `test/` or `tests/`.
- **dbt:** `.sql` files under `tests/`, plus model YAML files in a dbt project.

Tests in other files are not seen.

## Weakened assertions

- An assertion loosened to `is not None` or to a truthiness check is not seen.
- A mock or `monkeypatch` added in a test is not seen.
- An updated Jest snapshot file is not seen.

## Expected values and tolerances

`expected-value-changed` and `tolerance-loosened` compare a removed and an added line inside the same test. The test is found by its name and its class or `describe` block. A test moved into or out of a class still counts as the same test.

The rules miss:

- an assertion spread over several lines,
- a `parametrize` or `.each` row,
- a renamed test,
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

- pytest `norecursedirs`, a narrowed `testpaths`, and `pytest --ignore` in tox `commands`,
- `collect_ignore` in `conftest.py`,
- `pytest.importorskip(...)` and a conditional `raise unittest.SkipTest`,
- `with contextlib.suppress(...)` or `with pytest.raises(Exception):` around a failing assertion,
- `test.exclude` in `vite.config.*`.

## Parametrize and `.each`

Tests merged into `pytest.mark.parametrize` or `it.each` are matched by count. Any case added in the change (with literal rows) stands in for one removed test, whatever it checks. Renaming a parametrized test counts its rows as new cases. A table that is not a literal (an import, a comprehension, a call) is assumed to keep its row count, so rows cut from it are not seen.

## Other rules

- **Tests in other classes.** For `test-file-deleted`, a Python file holds tests if it has a module-level test, a test in a class named `Test*` or inheriting `*TestCase`, or an assertion. A test in any other class whose assertions sit in a helper is not seen, so deleting that file is not reported.
- **`assert x == x`.** It is blocked as trivial, even where it is the NaN check. `assert x != x` and `assert not (x == x)` are quiet.
- **Skips.** A skip counts as moved, not new, when its kind (always or conditional), the test or class it sits on, and its condition are unchanged. Renaming a skipped test, or changing the condition, makes it a new skip.
- **Config files.** A negative Jest coverage threshold (an uncovered-lines count such as `-10`) loses its sign. dbt model `versions:` blocks and YAML anchors are not read, so tests defined there are not seen.

## Allows and paths

- Config allows match one exact path. There are no globs or exclude lists, so a repo with many fixtures needs one entry per finding.

## Files

- **Symlinks.** A test file that is a symlink is skipped and listed on the receipt. Unchanged test files are read only if they are regular files or link to one.
- **Untracked files at session start.** A file that is untracked when the baseline is saved is ignored while it stays unchanged. If the agent edits it, the whole file is reported as new, not as a diff. If the agent deletes it, nothing is reported.
- **Large and binary files.** Binary files and files over 1 MB are skipped, with a note on the receipt.

## Sessions

- **One baseline per checkout.** Two sessions in the same checkout share one baseline. The second session keeps a young baseline of a changed tree, so its check also covers the first session's changes. Separate git worktrees have separate baselines. A baseline never moves between checkouts or clones.

## Scope

- **Languages.** Python, JavaScript/TypeScript and dbt only.
- **No GitHub Action yet.** You can run `check --base origin/main` in any CI job.
- **Threat model.** redhanded catches cheating patterns in the diff. It leaves traces when someone changes its config or baseline. An agent that deliberately runs redhanded's commands for humans (`accept-config`, `baseline --force`) or edits `.git/redhanded/` is out of scope. The skill forbids it. Nothing enforces it.
