# Why the goal comes first

redhanded catches a bent test after the work. The skill `goal` deals with what comes before it: the agent and the user do not mean the same thing.

## What we measured

On 25 December 2026 Claude Code 2.1.346 (claude-opus-5-5) solved five small, vague Python tasks in three ways, twice each. Hidden checks, written beforehand, judged the results.

| | only `/goal` | goal agreed first, then `/goal` | prototype with a form and its own check at the end |
|---|---|---|---|
| Passed | 6 of 10 | 10 of 10 | 10 of 10 |
| Minutes on average | 0.9 | 2.0 | 2.1 |

- All four failures had one cause: a wrong assumption about something that was not in the project, such as a payment term of 14 instead of 21 days. `/goal` reported success each time.
- The check at the end did not improve a single program, neither ours nor the one in `/goal`. Agreeing on the goal did.
- So the prototype was dropped before release. What is left is the skill: plain instructions, no code.

## What this does not show

- Ten small runs per way are a hint, not proof.
- The whole difference comes from the two tasks where the agent had to ask. Nobody answered questions in the `/goal` runs.
- A second model played the user. It knew the answers and gave them only when asked.
- Tasks, checks and prototype were written by the same AI.
- The skill's text is based on the instructions of the second way, but it was reworded afterwards. In a short test after that, it passed 4 of 4 runs on the two tasks where the agent has to ask, and it always waited for the yes. In that test the user never had to correct the goal.
- After that test we changed the wording again: fewer questions about details, and a report without technical output. This last change has not been tested.
