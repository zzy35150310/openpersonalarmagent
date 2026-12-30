import asyncio
import sys

from core.agent.mcp import MCPServer, call_tool, child_environment, list_tools, model_tool_name


SERVER_PROGRAM = r'''
import json, sys
for line in sys.stdin:
    message = json.loads(line)
    method = message.get("method")
    if method == "initialize":
        result = {"protocolVersion": "2025-11-25", "capabilities": {"tools": {}}, "serverInfo": {"name": "test", "version": "1"}}
    elif method == "tools/list":
        result = {"tools": [{"name": "echo", "description": "Return the input", "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"], "additionalProperties": False}}]}
    elif method == "tools/call":
        result = {"content": [{"type": "text", "text": message["params"]["arguments"]["text"]}]}
    else:
        continue
    print(json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": result}), flush=True)
'''


def test_stdio_mcp_tool_discovery_and_invocation():
    server = MCPServer("12345678-0000", "测试 MCP", sys.executable, ("-u", "-c", SERVER_PROGRAM), {})
    async def run():
        tools = await list_tools(server)
        result = await call_tool(server, "echo", {"text": "hello"})
        return tools, result
    tools, result = asyncio.run(run())
    assert tools[0]["name"] == "echo"
    assert result["content"][0]["text"] == "hello"
    assert model_tool_name(server.id, "echo").endswith("_echo")


def test_mcp_model_tool_names_are_safe_and_bounded():
    alias = model_tool_name("12345678-0000", "unsafe tool/名称" + "x" * 100)
    assert len(alias) <= 58
    assert alias.startswith("mcp_12345678-000_")
    assert " " not in alias and "/" not in alias


def test_mcp_child_environment_is_minimal(monkeypatch):
    monkeypatch.setenv("OPAA_TEST_MCP_SECRET", "secret-value")
    monkeypatch.setenv("UNRELATED_SECRET", "not-forwarded")
    env = child_environment(MCPServer("id", "test", sys.executable, (), {"API_KEY": "OPAA_TEST_MCP_SECRET"}))
    assert env["API_KEY"] == "secret-value"
    assert "UNRELATED_SECRET" not in env
