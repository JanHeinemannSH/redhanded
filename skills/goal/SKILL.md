---
name: goal
description: Use before a task whose result the user will judge, such as a new feature, a script or a report, when the wish leaves something open. Asks what only the user can know, shows the assumptions, and agrees on what will be true at the end before any code changes. Not for questions, tiny edits or tasks that are already specified.
argument-hint: "[what you want]"
---

# Agree on the goal first

Most wrong results come from an assumption nobody corrected. The user can correct it only if they see it before the work, not in the final report. Do not change the program until step 4.

1. **Look.** Read the project and its data. Work out what the user wants to be able to do afterwards.
2. **Ask what only the user can know.** Rules, deadlines, shares, exceptions, who will use it. At most three short questions, in plain words and in the user's language, in one message. Do not ask what the project already answers. Then wait.
3. **Show the goal and wait for a yes.** Skip the questions if nothing is open, but not this step. In one short message:
   - **Done means:** one to five results the user can recognize without reading code, including the case most likely to go wrong. "The file opens in Excel and holds every customer", not "export returns 0".
   - **I assume:** everything you decided because the user did not say it, with the concrete value. "Invoices are due after 14 days", not "usual payment terms".
   - **Not included:** what one might expect but will not get.
   - **You check:** what only a person can judge, such as looks, and where to look.
   If the user corrects something, show the changed goal again.
4. **Work.** If you find that an assumption was wrong or a point cannot be reached, say so and ask. Do not quietly change the goal.
5. **Report against the goal.** Go through the points one by one: reached or not reached, and how you checked it by running the result. A true "not reached" is a good answer. A bent check is not.

## If the user wants it to run on its own

Claude Code's `/goal` keeps working until a condition is met. Only the user can start it. After the yes, offer a line to paste: `/goal` and the points, each with a command that proves it. Put in only what you can run yourself inside the project folder. A point you cannot prove, such as opening Excel, keeps the loop going for nothing. End the line with "or stop after 20 turns".

If nobody can answer (`claude -p`, CI), do not wait. Name the assumptions at the top of the final message, and do not call the goal agreed.
