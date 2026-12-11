---
name: mode
description: Switch redhanded between ask mode (on a block, the user decides in a form) and auto mode (default). Only the user starts this.
argument-hint: "[ask|auto]"
disable-model-invocation: true
---

Run this one command with the Bash tool and nothing else:

python3 "${CLAUDE_PLUGIN_ROOT}/skills/redhanded/scripts/run.py" mode $ARGUMENTS

Then report its output line to the user, word for word. Do not change any file.
