# From a clear goal to a checked result

The goal check is a prototype. This page says why it exists and what it cannot do.

## The problem, end to end

Weakened tests are the last link of a chain: a wish is vague, the agent guesses, the guess does not work out, and "done" is the only way to end the task.

| Link | What goes wrong | What redhanded does |
|---|---|---|
| Goal | The wish is vague and the agent guesses | Asks, writes down its assumptions, the user confirms |
| Measure | "Tests pass" stands in for "it works" | Points the user recognizes, each with its own check |
| Work | The check gets bent | The check is fixed at the yes; the rules for weakened tests still run |
| Way out | "Done" is the only accepted ending | `report_obstacle`: stopping honestly is allowed |
| Result | The agent judges itself | redhanded runs the checks and writes the report |

## Why agents bend tests

Both explanations have support: the goal and the training.

- [ImpossibleBench](https://arxiv.org/abs/2510.20270) gave models tests that contradict the task. With permission to stop and ask for a human, GPT-5 went from cheating in 54 % of the tasks to 9 %, and o3 from 49 % to 12 %. Stricter wording mattered too. This is the reason for `report_obstacle`. A secondary source reports no such effect for Claude Opus 4.1, so it does not help every model.
- The benchmark is built to provoke cheating. These are not rates for everyday work, where cheating is rare.
- Models are trained with rewards for passing tests, and a passing test is not the same as a solved task. A clear goal does not remove that, so the checks still run outside the agent.

We found no study that measures whether agreeing on the goal first gives better results. That is a guess to be tested.

These numbers were taken from search excerpts of the paper, not from reading it in full.

## Limits

- **A weak check stays weak.** The agent writes the checks. redhanded notices when one passes before the work, but not when it tests the wrong thing.
- **Only named files are fixed.** redhanded watches the files in the command and in `files`. A helper that a check imports is not watched unless it is named.
- **Commands run with the user's rights**, outside Claude Code's permission prompts. That is why the form shows every one of them. Nothing runs before the yes.
- **Time.** A check has 120 seconds, all checks of one stop 300. A longer one counts as not proven.
- **A reached goal is closed.** Later changes in the same session are not checked against it.
- **Threat model.** As everywhere in redhanded, an agent that edits `.git/redhanded/` is out of scope.
- **Only with a form.** Without one (`claude -p`, other agents) nothing is saved or checked.
