---
name: goal
description: Use before a task whose result the user will judge, such as a new feature, a fix or a script, and whenever the user says what they want but not how to tell that it is done. Turns the wish into a goal the user confirms, which redhanded then checks itself before the agent may finish. Not for questions, tiny edits or pure research.
argument-hint: "[what you want]"
---

# Agree on the goal first

An unclear goal gets an answer to the wrong question. A goal without an honest way to fail invites bending the tests. So settle both before you change code.

1. **Understand.** Read the code the wish touches. Work out what the user wants to be able to do afterwards, not which files change.
2. **Ask only what changes the result.** At most three short questions, in plain words, in one message. Decide the rest yourself and list it under `assumptions`.
3. **Write the points.** One to five results the user can recognize without reading code. "The file opens in Excel and holds every customer", not "export_csv returns 200". Include the case most likely to go wrong, such as empty input. Name what you leave out under `excluded`.
4. **Write the checks.** For each point a small check that exits with 0 only if the point is true. Test the result from the outside, not the inside of your solution. Run it: it must fail now, for the right reason. If only a person can judge a point (looks, wording), use `look` and say where to look. Never dress up a matter of taste as a command.
5. **Propose.** Call the `propose_goal` tool of the `redhanded` MCP server, with `language` set to the user's language if offered. The user answers the form, never you. Revise until they agree.
6. **Work.** Do not change the check files afterwards. If a check turns out to be wrong, propose the goal again.
7. **Finish honestly.** When you stop, redhanded runs the checks and reports. If a point cannot be reached or you need the user, call `report_obstacle` with the reason. A true "not reached" is a good result. A bent check is not.

If the tool is missing or says that no form is available, show the goal in your message and ask the user to confirm it there. Say that redhanded will not check it.
