import io
import json
import sys
from pathlib import Path

import pytest

from conftest import write
from redhanded import cli, mcp

ROOT = Path(__file__).resolve().parent.parent
TEST_A = "def test_login():\n    assert login('a') is True\n"
SKIPPED = "import pytest\n\n\n@pytest.mark.skip\ndef test_login():\n    assert login('a') is True\n"
FORMS = {"elicitation": {"form": {}, "url": {}}}


@pytest.fixture
def repo(monkeypatch, capsys, make_repo):
    r = make_repo({"tests/test_a.py": TEST_A})
    monkeypatch.chdir(r)
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    cli.main(["baseline"])
    capsys.readouterr()
    write(r, {"tests/test_a.py": SKIPPED})
    return r


def init(caps=FORMS, version="2025-11-25"):
    return {"jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": version, "capabilities": caps,
                       "clientInfo": {"name": "test", "version": "0"}}}


CALL = {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "decide", "arguments": {}}}
INITIALIZED = {"jsonrpc": "2.0", "method": "notifications/initialized"}


def talk(cwd, *messages):
    out = io.StringIO()
    stdin = io.StringIO("".join(json.dumps(m) + "\n" for m in messages))
    assert mcp.serve(stdin, out, Path(cwd)) == 0
    return [json.loads(line) for line in out.getvalue().splitlines()]


def by_id(replies, ident):
    return [r for r in replies if r.get("id") == ident and "method" not in r][0]


def test_handshake_and_tools_list(tmp_path):
    replies = talk(tmp_path, init(), INITIALIZED, {"jsonrpc": "2.0", "id": 3, "method": "tools/list"},
                   {"jsonrpc": "2.0", "id": 4, "method": "ping"})
    first = by_id(replies, 1)["result"]
    assert first["protocolVersion"] == "2025-11-25" and first["capabilities"] == {"tools": {}}
    assert first["serverInfo"]["name"] == "redhanded"
    tools = by_id(replies, 3)["result"]["tools"]
    assert [t["name"] for t in tools] == ["decide", "propose_goal", "report_obstacle"]
    assert tools[0]["inputSchema"] == {"type": "object", "properties": {}}
    assert "Stop hook" in tools[0]["description"]
    assert by_id(replies, 4)["result"] == {}
    assert len(replies) == 3  # notifications get no answer


def test_server_discover_gets_method_not_found(tmp_path):
    replies = talk(tmp_path, {"jsonrpc": "2.0", "id": "d", "method": "server/discover", "params": {}})
    assert replies == [{"jsonrpc": "2.0", "id": "d", "error": {"code": -32601, "message": "Method not found"}}]


def test_bad_json_line_gets_parse_error(tmp_path):
    out = io.StringIO()
    mcp.serve(io.StringIO("{nope\n"), out, tmp_path)
    assert json.loads(out.getvalue())["error"]["code"] == -32700


def test_decide_round_trip_accept_allow(repo):
    elicit_reply = {"jsonrpc": "2.0", "id": "redhanded-elicit-1",
                    "result": {"action": "accept", "content": {"f0": "allow"}}}
    replies = talk(repo, init(), INITIALIZED, CALL, elicit_reply)
    request = [r for r in replies if r.get("method") == "elicitation/create"][0]
    assert request["id"] == "redhanded-elicit-1"
    assert request["params"]["requestedSchema"]["properties"]["f0"]["oneOf"][1]["const"] == "allow"
    result = by_id(replies, 2)["result"]
    assert result["content"][0]["type"] == "text" and "Allowed by the user" in result["content"][0]["text"]
    assert not result.get("isError")
    assert json.loads((repo / "redhanded.config.json").read_text(encoding="utf-8"))["allow"]


def test_decide_client_without_elicitation(repo):
    replies = talk(repo, init(caps={}), CALL)
    assert not [r for r in replies if r.get("method") == "elicitation/create"]
    assert "no decision" in by_id(replies, 2)["result"]["content"][0]["text"].lower()


def test_empty_elicitation_capability_allows_forms(repo):
    replies = talk(repo, init(caps={"elicitation": {}}), CALL)
    assert [r for r in replies if r.get("method") == "elicitation/create"]


def test_url_only_elicitation_has_no_forms(repo):
    replies = talk(repo, init(caps={"elicitation": {"url": {}}}), CALL)
    assert not [r for r in replies if r.get("method") == "elicitation/create"]


def test_eof_during_elicitation_counts_as_cancel(repo):
    from redhanded.git import ask_unavailable
    replies = talk(repo, init(), CALL)
    assert [r for r in replies if r.get("method") == "elicitation/create"]
    assert "no decision" in by_id(replies, 2)["result"]["content"][0]["text"].lower()
    assert ask_unavailable(repo)


def test_error_inside_decide_is_a_tool_error(tmp_path):
    replies = talk(tmp_path, init(), CALL)  # not a git repo
    result = by_id(replies, 2)["result"]
    assert result["isError"] is True and result["content"][0]["text"].startswith("redhanded: ")


def test_unknown_tool_is_an_error(tmp_path):
    replies = talk(tmp_path, init(), {"jsonrpc": "2.0", "id": 9, "method": "tools/call",
                                      "params": {"name": "nope", "arguments": {}}})
    assert by_id(replies, 9)["error"]["code"] == -32602


def test_plugin_json_declares_the_server():
    data = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
    server = data["mcpServers"]["redhanded"]
    # git is on PATH wherever redhanded works and brings its own `sh`; there may be no python3 (Windows)
    assert server["command"] == "git" and server["args"][-1] == "mcp"
    assert server["env"] == {"REDHANDED_RUN": "${CLAUDE_PLUGIN_ROOT}/skills/redhanded/scripts/run.sh"}
    skill = (ROOT / "skills" / "mode" / "SKILL.md").read_text(encoding="utf-8")
    assert "disable-model-invocation: true" in skill and "run.sh\" mode $ARGUMENTS" in skill


def test_run_py_mcp_subprocess(tmp_path):
    import subprocess
    run_py = ROOT / "skills" / "redhanded" / "scripts" / "run.py"
    proc = subprocess.run([sys.executable, str(run_py), "mcp"], input=json.dumps(init()) + "\n",
                          capture_output=True, text=True, cwd=str(tmp_path), timeout=30)
    assert proc.returncode == 0
    assert json.loads(proc.stdout.splitlines()[0])["result"]["serverInfo"]["name"] == "redhanded"
