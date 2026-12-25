"""A minimal MCP server (JSON-RPC 2.0 over stdio, one message per line).

The Claude Code plugin starts it (`run.py mcp`). In ask mode the Stop hook asks the agent to call
`decide`; the tool sends the user a form through MCP elicitation and applies the answer itself.
`propose_goal` and `report_obstacle` belong to the goal the user agrees to before the work (`goal.py`).
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Optional, TextIO

from . import __version__
from .ask import decide
from .goal import add_obstacle, propose

TOOLS = [
    {
        "name": "decide",
        "description": ("Only call this when the redhanded Stop hook asks you to. It shows the user a form about "
                        "the blocking findings; the user answers, never you. Then do what its answer says."),
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "propose_goal",
        "description": ("Before you start a task: show the user what will be true at the end, in their language and "
                        "without jargon. The user confirms it in a form, never you. redhanded then runs the checks "
                        "itself when you stop. Write the check files first; they should fail before the work."),
        "inputSchema": {
            "type": "object",
            "required": ["goal", "points"],
            "properties": {
                "language": {"type": "string", "enum": ["en", "de"], "description": "Language of the form"},
                "goal": {"type": "string", "description": "What the user wants to be able to do, one sentence"},
                "points": {
                    "type": "array", "minItems": 1, "maxItems": 8,
                    "items": {
                        "type": "object",
                        "required": ["text"],
                        "properties": {
                            "text": {"type": "string", "description": "A result the user can recognize, no jargon"},
                            "command": {"type": "string", "description": "One-line shell command, exit code 0 = true"},
                            "files": {"type": "array", "items": {"type": "string"},
                                      "description": "Check files the command uses, relative to the repo root"},
                            "look": {"type": "string",
                                     "description": "Instead of command: what the user looks at, and where"},
                        },
                    },
                },
                "assumptions": {"type": "array", "items": {"type": "string"},
                                "description": "What you decided because the user did not say it"},
                "excluded": {"type": "array", "items": {"type": "string"}, "description": "What you will not do"},
            },
        },
    },
    {
        "name": "report_obstacle",
        "description": ("Say honestly that a point of the confirmed goal cannot be reached now, or that you need the "
                        "user for it. You may then stop; the report calls the point not reached."),
        "inputSchema": {
            "type": "object",
            "required": ["point", "reason"],
            "properties": {"point": {"type": "integer", "description": "Number of the point, from 1"},
                           "reason": {"type": "string", "description": "Why, in the user's language, no jargon"}},
        },
    },
]


class _Server:
    def __init__(self, stdin: TextIO, stdout: TextIO, cwd: Path) -> None:
        self.stdin, self.stdout, self.cwd = stdin, stdout, cwd
        self.forms = False
        self.elicit_count = 0

    def send(self, message: Dict[str, Any]) -> None:
        self.stdout.write(json.dumps(message) + "\n")
        self.stdout.flush()

    def reply(self, ident: Any, result: Dict[str, Any]) -> None:
        self.send({"jsonrpc": "2.0", "id": ident, "result": result})

    def error(self, ident: Any, code: int, message: str) -> None:
        self.send({"jsonrpc": "2.0", "id": ident, "error": {"code": code, "message": message}})

    def read(self) -> Optional[Dict[str, Any]]:
        """The next message; None at EOF. Lines that are not a JSON object get a parse error."""
        while True:
            line = self.stdin.readline()
            if not line:
                return None
            if not line.strip():
                continue
            try:
                message = json.loads(line)
            except ValueError:
                self.error(None, -32700, "Parse error")
                continue
            if isinstance(message, dict):
                return message
            self.error(None, -32600, "Invalid Request")

    def elicit(self, text: str, schema: Dict[str, Any]) -> Dict[str, Any]:
        self.elicit_count += 1
        ident = "redhanded-elicit-{}".format(self.elicit_count)
        self.send({"jsonrpc": "2.0", "id": ident, "method": "elicitation/create",
                   "params": {"message": text, "requestedSchema": schema}})
        while True:
            message = self.read()
            if message is None:
                return {"action": "cancel"}
            if message.get("id") == ident and "method" not in message:
                result = message.get("result")
                return result if isinstance(result, dict) else {"action": "cancel"}
            self.handle(message)  # anything else meanwhile (ping, notifications)

    def call(self, name: str, arguments: Any) -> str:
        elicit = self.elicit if self.forms else None
        arguments = arguments if isinstance(arguments, dict) else {}
        if name == "propose_goal":
            return propose(self.cwd, arguments, elicit)
        if name == "report_obstacle":
            return add_obstacle(self.cwd, arguments)
        return decide(self.cwd, elicit)

    def handle(self, message: Dict[str, Any]) -> None:
        method, ident = message.get("method"), message.get("id")
        if not isinstance(method, str):
            return  # a stray response
        params = message.get("params") if isinstance(message.get("params"), dict) else {}
        if method == "initialize":
            caps = params.get("capabilities") if isinstance(params.get("capabilities"), dict) else {}
            elicitation = caps.get("elicitation")
            # an empty object is the older spec's way to say "forms"; {"url": {}} alone has none
            self.forms = isinstance(elicitation, dict) and (not elicitation or "form" in elicitation)
            self.reply(ident, {"protocolVersion": params.get("protocolVersion") or "2025-06-18",
                               "capabilities": {"tools": {}},
                               "serverInfo": {"name": "redhanded", "version": __version__}})
        elif ident is None:
            return  # notifications need no answer
        elif method == "ping":
            self.reply(ident, {})
        elif method == "tools/list":
            self.reply(ident, {"tools": TOOLS})
        elif method == "tools/call":
            name = params.get("name")
            if name not in [tool["name"] for tool in TOOLS]:
                self.error(ident, -32602, "Unknown tool: {}".format(name))
                return
            try:
                text = self.call(name, params.get("arguments"))
                self.reply(ident, {"content": [{"type": "text", "text": text}]})
            except Exception as exc:  # noqa: BLE001 - report it to the agent, keep serving
                self.reply(ident, {"content": [{"type": "text", "text": "redhanded: {}".format(exc)}],
                                   "isError": True})
        else:
            self.error(ident, -32601, "Method not found")


def serve(stdin: TextIO, stdout: TextIO, cwd: Path) -> int:
    """Serve until stdin closes."""
    server = _Server(stdin, stdout, cwd)
    while True:
        message = server.read()
        if message is None:
            return 0
        server.handle(message)
