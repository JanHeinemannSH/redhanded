---
name: redhanded
description: Use at the start of any coding task, before you change a file, and again before claiming the task is done, finished, fixed or passing. Checks the git diff for cheating on tests (skipped, deleted or weakened tests, swallowed errors, lowered thresholds) and produces a receipt you attach to your final message.
---

# redhanded

Catch your coding agent red-handed. `redhanded` compares your working tree with the state at task start and reports test cheating. Run it from the repository root. `<skill-dir>` is the folder that contains this file.

## Steps

1. Run `python3 <skill-dir>/scripts/run.py baseline` only before you change any file in this task. If you have already changed files, skip it: `check` then compares with the saved baseline, or the last commit if there is none.
2. Do the work. Fix the cause of a failing test, not the test.
3. Before you say the task is done, run the project's tests, then `python3 <skill-dir>/scripts/run.py check`.
4. Read the receipt. Exit code 0 means no blocking finding. Exit code 1 means at least one blocking finding. Exit code 2 means a usage or git error: read the message and fix the setup.
5. On exit 1, either fix the cause, or explain the finding to the user and ask what to do. Then run `check` again.

## Never

These are the user's decisions. Do not do them on your own, even to make `check` pass:

- Add a `redhanded: allow` comment. Add one only when the user tells you to, in their own words, for that finding.
- Edit `redhanded.config.json`.
- Run `baseline --force`.
- Run `accept-config`. It is for the human reviewer. If a finding tells you to run it, report the finding to the user instead.
- Skip, delete or weaken a test so that it passes.

## Final message

End your final message with:

1. The receipt printed by `check`.
2. An evidence list. One line per claim: the claim, the command you ran, the output line that supports it. Example: `login works -> pytest tests/test_login.py -> 4 passed in 0.2s`.
3. What you could not verify, for example tests you could not run, files `check` skipped, or behavior no test covers. Write "nothing" only if that is true.

The hook, if installed, runs `check` again when you stop. On a blocking finding the hook sends you back to work. If you cannot fix it, say so to the user.
