"""A minimal MCP server (JSON-RPC 2.0 over stdio, one message per line) with one tool: `decide`.

The Claude Code plugin starts it (`run.py mcp`). In ask mode the Stop hook asks the agent to call
`decide`; the tool sends the user a form through MCP elicitation and applies the answer itself.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Optional, TextIO

from . import __version__
from .ask import decide

TOOL = {
    "name": "decide",
    "description": ("Only call this when the redhanded Stop hook asks you to. It shows the user a form about "
                    "the blocking findings; the user answers, never you. Then do what its answer says."),
    "inputSchema": {"type": "object", "properties": {}},
}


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
            self.reply(ident, {"tools": [TOOL]})
        elif method == "tools/call":
            if params.get("name") != "decide":
                self.error(ident, -32602, "Unknown tool: {}".format(params.get("name")))
                return
            try:
                text = decide(self.cwd, self.elicit if self.forms else None)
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
