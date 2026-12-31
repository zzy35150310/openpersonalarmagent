import json
import sqlite3

import pytest
from fastapi.testclient import TestClient

from core.agent.tools import ToolExecutor
from core.model_gateway.catalog import PROVIDER_CATALOG, public_catalog
from apps.server.opaa.main import app


def test_catalog_has_common_providers_and_declares_capabilities():
    catalog = {item["id"]: item for item in public_catalog()}
    assert {"openai", "deepseek", "kimi", "glm", "custom"} <= catalog.keys()
    assert "tool_calls" in catalog["deepseek"]["capabilities"]
    assert catalog["custom"]["capabilities"] == ["chat"]


def test_tool_executor_enforces_workspace_permission(tmp_path):
    denied = ToolExecutor(tmp_path, lambda _: (_ for _ in ()).throw(PermissionError("Permission denied")))
    with pytest.raises(PermissionError):
        denied.execute("workspace_write", {"path": "note.txt", "content": "blocked"})
    assert not (tmp_path / "note.txt").exists()


def test_tool_executor_rejects_path_escape(tmp_path):
    allowed = ToolExecutor(tmp_path / "workspace", lambda _: None)
    with pytest.raises(ValueError, match="escapes"):
        allowed.execute("workspace_write", {"path": "../outside.txt", "content": "blocked"})


def test_chat_tool_loop_writes_file_then_returns_model_answer(tmp_path, monkeypatch):
    monkeypatch.setattr("apps.server.opaa.main.ROOT", tmp_path)
    monkeypatch.setattr("apps.server.opaa.main.DB_PATH", tmp_path / "state" / "opaa.db")
    monkeypatch.setattr("apps.server.opaa.main.WORKSPACE_ROOT", tmp_path / "workspaces")
    calls = []

    class FakeResponse:
        def __init__(self, data):
            self.data = data

        def raise_for_status(self):
            return None

        def json(self):
            return self.data

    class FakeClient:
        def __init__(self, **_kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return None

        async def post(self, _url, **kwargs):
            calls.append(kwargs["json"])
            if len(calls) == 1:
                return FakeResponse({"choices": [{"message": {"role": "assistant", "content": None, "tool_calls": [{"id": "call-1", "type": "function", "function": {"name": "workspace_write", "arguments": json.dumps({"path": "hello.txt", "content": "hello from tool"})}}]}}]})
            return FakeResponse({"choices": [{"message": {"role": "assistant", "content": "文件已创建。"}}]})

    monkeypatch.setattr("apps.server.opaa.main.httpx.AsyncClient", FakeClient)
    with TestClient(app) as client:
        agent = client.post("/api/agents", json={"name": "tool-agent", "approval_policy": "full", "permissions": {"workspace.read": True, "workspace.write": True}}).json()
        provider = client.post("/api/providers", json={"preset_id": "custom", "endpoint": "https://models.example/v1", "api_key": "test-key", "model": "test-model", "capabilities": ["chat", "tool_calls"]}).json()
        client.post(f"/api/agents/{agent['id']}/lifecycle/start")
        reply = client.post(f"/api/agents/{agent['id']}/chat", json={"message": "创建 hello.txt", "provider_id": provider["provider_id"]})
        assert reply.status_code == 200
        assert reply.json()["content"] == "文件已创建。"
        assert (tmp_path / "workspaces" / agent["workspace"] / "hello.txt").read_text() == "hello from tool"
        assert len(calls) == 2
        listed = client.get("/api/providers").json()
        assert listed[0]["provider_name"] == "自定义 OpenAI-compatible"
        assert "api_key" not in listed[0]
        assert calls[0]["tools"]
        assert any(message["role"] == "tool" for message in calls[1]["messages"])
        with sqlite3.connect(tmp_path / "state" / "opaa.db") as db:
            event_kinds = {row[0] for row in db.execute("SELECT kind FROM events WHERE agent_id=?", (agent["id"],))}
            checkpoint_count = db.execute("SELECT COUNT(*) FROM checkpoints WHERE agent_id=?", (agent["id"],)).fetchone()[0]
        assert "workspace.file_changed" in event_kinds
        assert checkpoint_count == 1


def test_chat_passes_local_screenshot_as_visual_input(tmp_path, monkeypatch):
    monkeypatch.setattr("apps.server.opaa.main.ROOT", tmp_path)
    monkeypatch.setattr("apps.server.opaa.main.DB_PATH", tmp_path / "state" / "opaa.db")
    monkeypatch.setattr("apps.server.opaa.main.WORKSPACE_ROOT", tmp_path / "workspaces")
    async def fake_desktop(*_):
        return {"mime_type": "image/png", "width": 2, "height": 2, "image_base64": "cG5n"}
    monkeypatch.setattr("apps.server.opaa.main.execute_desktop_action", fake_desktop)
    requests = []

    class FakeResponse:
        def __init__(self, data): self.data = data
        def raise_for_status(self): return None
        def json(self): return self.data

    class FakeClient:
        def __init__(self, **_kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *_): return None
        async def post(self, _url, **kwargs):
            requests.append(kwargs["json"])
            if len(requests) == 1:
                data = {"choices": [{"message": {"role": "assistant", "content": None, "tool_calls": [{"id": "screen-1", "type": "function", "function": {"name": "local_desktop", "arguments": json.dumps({"action": "screenshot"})}}]}}]}
            else:
                data = {"choices": [{"message": {"role": "assistant", "content": "屏幕内容已识别。"}}]}
            return FakeResponse(data)

    monkeypatch.setattr("apps.server.opaa.main.httpx.AsyncClient", FakeClient)
    with TestClient(app) as client:
        agent = client.post("/api/agents", json={"name": "visual-agent", "approval_policy": "full", "permissions": {"desktop.view": True}}).json()
        provider = client.post("/api/providers", json={"preset_id": "custom", "endpoint": "https://models.example/v1", "api_key": "test-key", "model": "vision-model", "capabilities": ["chat", "tool_calls", "vision"]}).json()
        client.post(f"/api/agents/{agent['id']}/lifecycle/start")
        reply = client.post(f"/api/agents/{agent['id']}/chat", json={"message": "看看屏幕", "provider_id": provider["provider_id"]})
        assert reply.status_code == 200
        sent = requests[1]["messages"]
        image_message = next(message for message in sent if message.get("role") == "user" and isinstance(message.get("content"), list))
        assert image_message["content"][-1]["image_url"]["url"].endswith("cG5n")
        tool_message = next(message for message in sent if message.get("role") == "tool")
        assert "image_available_to_model" in tool_message["content"]


def test_chat_does_not_send_screenshot_base64_to_nonvision_model(tmp_path, monkeypatch):
    monkeypatch.setattr("apps.server.opaa.main.ROOT", tmp_path)
    monkeypatch.setattr("apps.server.opaa.main.DB_PATH", tmp_path / "state" / "opaa.db")
    monkeypatch.setattr("apps.server.opaa.main.WORKSPACE_ROOT", tmp_path / "workspaces")

    screenshots = []

    async def fake_screenshot(*_):
        screenshots.append(True)
        return {"mime_type": "image/png", "width": 2, "height": 2, "image_base64": "screen-pixels"}

    monkeypatch.setattr("apps.server.opaa.main.execute_desktop_action", fake_screenshot)
    requests = []

    class FakeResponse:
        def __init__(self, data): self.data = data
        def raise_for_status(self): return None
        def json(self): return self.data

    class FakeClient:
        def __init__(self, **_kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *_): return None
        async def post(self, _url, **kwargs):
            requests.append(kwargs["json"])
            if len(requests) == 1:
                data = {"choices": [{"message": {"role": "assistant", "content": None, "tool_calls": [{"id": "screen-no-vision", "type": "function", "function": {"name": "local_desktop", "arguments": json.dumps({"action": "screenshot"})}}]}}]}
            else:
                data = {"choices": [{"message": {"role": "assistant", "content": "当前模型不能识别屏幕。"}}]}
            return FakeResponse(data)

    monkeypatch.setattr("apps.server.opaa.main.httpx.AsyncClient", FakeClient)
    with TestClient(app) as client:
        agent = client.post("/api/agents", json={"name": "text-only-agent", "approval_policy": "full", "permissions": {"desktop.view": True}}).json()
        provider = client.post("/api/providers", json={"preset_id": "custom", "endpoint": "https://models.example/v1", "api_key": "test-key", "model": "text-model", "capabilities": ["chat", "tool_calls"]}).json()
        client.post(f"/api/agents/{agent['id']}/lifecycle/start")
        reply = client.post(f"/api/agents/{agent['id']}/chat", json={"message": "看看屏幕", "provider_id": provider["provider_id"]})
        assert reply.status_code == 200
        assert screenshots == [True]
        tool_message = next(message for message in requests[1]["messages"] if message.get("role") == "tool")
        assert "read_screen" in tool_message["content"]
        assert "next_action" in tool_message["content"]
        assert "image_base64" not in tool_message["content"]
        assert "screen-pixels" not in tool_message["content"]


def test_mcp_server_permissions_and_tool_call_flow(tmp_path, monkeypatch):
    monkeypatch.setattr("apps.server.opaa.main.ROOT", tmp_path)
    monkeypatch.setattr("apps.server.opaa.main.DB_PATH", tmp_path / "state" / "opaa.db")
    monkeypatch.setattr("apps.server.opaa.main.WORKSPACE_ROOT", tmp_path / "workspaces")

    async def fake_list(_server):
        return [{"name": "lookup", "description": "Search the test index", "inputSchema": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}}]

    async def fake_call(_server, name, arguments):
        assert name == "lookup"
        return {"content": [{"type": "text", "text": f"found: {arguments['query']}"}]}

    class FakeMCP:
        def __init__(self, _server): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *_): return None
        async def request(self, method, params):
            if method == "tools/list":
                return {"tools": [{"name": "lookup", "description": "Search the test index", "inputSchema": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}}]}
            return await fake_call(None, params["name"], params["arguments"])

    monkeypatch.setattr("apps.server.opaa.main.list_mcp_tools", fake_list)
    monkeypatch.setattr("apps.server.opaa.main.MCPStdioSession", FakeMCP)
    requests = []

    class FakeResponse:
        def __init__(self, data): self.data = data
        def raise_for_status(self): return None
        def json(self): return self.data

    class FakeClient:
        def __init__(self, **_kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *_): return None
        async def post(self, _url, **kwargs):
            requests.append(kwargs["json"])
            mcp_tools = [tool for tool in requests[-1].get("tools", []) if tool["function"]["name"].startswith("mcp_")]
            if mcp_tools and not any(message.get("role") == "tool" for message in requests[-1].get("messages", [])):
                tool_name = mcp_tools[0]["function"]["name"]
                data = {"choices": [{"message": {"role": "assistant", "content": None, "tool_calls": [{"id": "mcp-call", "type": "function", "function": {"name": tool_name, "arguments": json.dumps({"query": "weather"})}}]}}]}
            else:
                data = {"choices": [{"message": {"role": "assistant", "content": "找到结果。"}}]}
            return FakeResponse(data)

    monkeypatch.setattr("apps.server.opaa.main.httpx.AsyncClient", FakeClient)
    with TestClient(app) as client:
        denied = client.post("/api/agents", json={"name": "mcp-denied"}).json()
        assert client.get(f"/api/agents/{denied['id']}/mcp/servers").status_code == 403

        agent = client.post("/api/agents", json={"name": "mcp-agent", "approval_policy": "full", "permissions": {"workspace.read": True, "mcp.configure": True, "mcp.call": True}}).json()
        configured = client.post(f"/api/agents/{agent['id']}/mcp/servers", json={"name": "Test tools", "command": "python", "args": ["-c", "server"], "env_refs": {"API_KEY": "OPAA_TEST_API_KEY"}})
        assert configured.status_code == 200
        assert configured.json()["tool_names"] == ["lookup"]
        listed = client.get(f"/api/agents/{agent['id']}/mcp/servers").json()
        assert listed[0]["environment_keys"] == ["API_KEY"]
        assert "OPAA_TEST_API_KEY" not in json.dumps(listed)

        provider = client.post("/api/providers", json={"preset_id": "custom", "endpoint": "https://models.example/v1", "api_key": "test-key", "model": "test-model", "capabilities": ["chat", "tool_calls"]}).json()
        client.post(f"/api/agents/{agent['id']}/lifecycle/start")
        reply = client.post(f"/api/agents/{agent['id']}/chat", json={"message": "查找天气", "provider_id": provider["provider_id"]})
        assert reply.status_code == 200
        assert reply.json()["content"] == "找到结果。"
        tool_result = next(message for message in requests[1]["messages"] if message.get("role") == "tool")
        assert "found: weather" in tool_result["content"]

        no_call = client.post("/api/agents", json={"name": "mcp-config-only", "permissions": {"workspace.read": True, "mcp.configure": True, "mcp.call": False}}).json()
        added = client.post(f"/api/agents/{no_call['id']}/mcp/servers", json={"name": "Test tools", "command": "python", "args": ["-c", "server"]})
        assert added.status_code == 200
        client.post(f"/api/agents/{no_call['id']}/lifecycle/start")
        denied_call = client.post(f"/api/agents/{no_call['id']}/chat", json={"message": "查找天气", "provider_id": provider["provider_id"]})
        assert denied_call.status_code == 200
        assert not any(tool["function"]["name"].startswith("mcp_") for tool in requests[-1].get("tools", []))
