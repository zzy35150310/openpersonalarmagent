import asyncio
import json
import sqlite3
import time

from fastapi.testclient import TestClient

from apps.server.opaa import main as opaa_main
from apps.server.opaa.main import app


def _patch_root(monkeypatch, tmp_path):
    monkeypatch.setattr(opaa_main, "ROOT", tmp_path)
    monkeypatch.setattr(opaa_main, "DB_PATH", tmp_path / "state" / "opaa.db")
    monkeypatch.setattr(opaa_main, "WORKSPACE_ROOT", tmp_path / "workspaces")


class _FakeResponse:
    def __init__(self, data):
        self.data = data

    def raise_for_status(self):
        return None

    def json(self):
        return self.data


def test_agent_policy_and_scope_defaults_and_updates(tmp_path, monkeypatch):
    _patch_root(monkeypatch, tmp_path)
    with TestClient(app) as client:
        agent = client.post("/api/agents", json={"name": "policy-agent"}).json()
        assert agent["approval_policy"] == "manual"
        assert agent["workspace_scope"] == "local_cloud"
        fetched = client.get(f"/api/agents/{agent['id']}").json()
        assert fetched["approval_policy"] == "manual"
        assert fetched["workspace_scope"] == "local_cloud"

        updated = client.put(f"/api/agents/{agent['id']}/approval-policy", json={"approval_policy": "auto"})
        assert updated.status_code == 200
        assert updated.json()["approval_policy"] == "auto"
        assert client.put(f"/api/agents/{agent['id']}/approval-policy", json={"approval_policy": "whatever"}).status_code == 422

        scoped = client.put(f"/api/agents/{agent['id']}/workspace-scope", json={"workspace_scope": "cloud"})
        assert scoped.status_code == 200
        assert scoped.json()["workspace_scope"] == "cloud"
        assert client.put(f"/api/agents/{agent['id']}/workspace-scope", json={"workspace_scope": "mars"}).status_code == 422
        listed = client.get("/api/agents").json()
        assert listed[0]["approval_policy"] == "auto"
        assert listed[0]["workspace_scope"] == "cloud"


def test_deny_policy_blocks_tools_without_creating_approval(tmp_path, monkeypatch):
    _patch_root(monkeypatch, tmp_path)
    calls = []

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
                return _FakeResponse({"choices": [{"message": {"role": "assistant", "content": None, "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "workspace_write", "arguments": json.dumps({"path": "blocked.txt", "content": "no"})}}]}}]})
            return _FakeResponse({"choices": [{"message": {"role": "assistant", "content": "已被策略拒绝。"}}]})

    monkeypatch.setattr(opaa_main.httpx, "AsyncClient", FakeClient)
    with TestClient(app) as client:
        agent = client.post("/api/agents", json={"name": "deny-agent", "approval_policy": "deny", "permissions": {"workspace.read": True, "workspace.write": True}}).json()
        provider = client.post("/api/providers", json={"preset_id": "custom", "endpoint": "https://models.example/v1", "api_key": "k", "model": "m", "capabilities": ["chat", "tool_calls"]}).json()
        client.post(f"/api/agents/{agent['id']}/lifecycle/start")
        reply = client.post(f"/api/agents/{agent['id']}/chat", json={"message": "写文件", "provider_id": provider["provider_id"]})
        assert reply.status_code == 200
        assert not (tmp_path / "workspaces" / agent["workspace"] / "blocked.txt").exists()
        tool_message = next(message for message in calls[1]["messages"] if message.get("role") == "tool")
        assert "approval_policy_denied" in tool_message["content"]
        assert client.get(f"/api/agents/{agent['id']}/approvals").json() == []


def test_manual_policy_requires_approval_and_remember_grants_tool(tmp_path, monkeypatch):
    _patch_root(monkeypatch, tmp_path)
    with TestClient(app) as client:
        agent = client.post("/api/agents", json={"name": "manual-agent"}).json()

        async def scenario():
            task = asyncio.create_task(opaa_main.authorize_tool_call(agent["id"], "workspace_write", {"path": "a.txt", "content": "x"}))
            approvals = []
            for _ in range(100):
                approvals = opaa_main.list_approvals(agent["id"])
                if approvals:
                    break
                await asyncio.sleep(0.05)
            assert approvals and approvals[0]["status"] == "pending"
            assert approvals[0]["tool_name"] == "workspace_write"
            approval_id = approvals[0]["approval_id"]
            decision = await opaa_main.decide_approval(approval_id, opaa_main.ApprovalDecision(decision="allow", remember=True))
            assert decision["status"] == "allowed"
            first = await task
            second = await opaa_main.authorize_tool_call(agent["id"], "workspace_write", {"path": "b.txt", "content": "y"})
            return approval_id, first, second

        approval_id, first, second = asyncio.run(scenario())
        assert first is None
        assert second is None
        assert len(opaa_main.list_approvals(agent["id"])) == 1
        detail = client.get(f"/api/agents/{agent['id']}").json()
        assert detail["permissions"]["workspace.write"] is True
        assert [item["tool_name"] for item in client.get(f"/api/agents/{agent['id']}/tool-grants").json()] == ["workspace_write"]
        assert client.post(f"/api/approvals/{approval_id}/decision", json={"decision": "allow"}).status_code == 409
        assert client.delete(f"/api/agents/{agent['id']}/tool-grants/workspace_write").status_code == 200
        assert client.get(f"/api/agents/{agent['id']}/tool-grants").json() == []


def test_manual_policy_denial_returns_error_and_keeps_capability_off(tmp_path, monkeypatch):
    _patch_root(monkeypatch, tmp_path)
    with TestClient(app) as client:
        agent = client.post("/api/agents", json={"name": "deny-user-agent"}).json()

        async def scenario():
            task = asyncio.create_task(opaa_main.authorize_tool_call(agent["id"], "sandbox_command", {"command": "id"}))
            approval = None
            for _ in range(100):
                rows = opaa_main.list_approvals(agent["id"])
                if rows:
                    approval = rows[0]
                    break
                await asyncio.sleep(0.05)
            assert approval and approval["status"] == "pending"
            await opaa_main.decide_approval(approval["approval_id"], opaa_main.ApprovalDecision(decision="deny"))
            return await task

        result = asyncio.run(scenario())
        assert result is not None
        assert result["error"] == "approval_denied"
        assert client.get(f"/api/agents/{agent['id']}").json()["permissions"].get("terminal.run") is not True
        assert client.get(f"/api/agents/{agent['id']}/tool-grants").json() == []


def test_auto_policy_allows_safe_tool_and_asks_for_dangerous_one(tmp_path, monkeypatch):
    _patch_root(monkeypatch, tmp_path)
    monkeypatch.setattr(opaa_main, "APPROVAL_TIMEOUT_SECONDS", 0.4)
    with TestClient(app) as client:
        agent = client.post("/api/agents", json={"name": "auto-agent", "approval_policy": "auto"}).json()

        async def scenario():
            safe = await opaa_main.authorize_tool_call(agent["id"], "workspace_read", {"path": "a.txt"})
            approvals_after_safe = opaa_main.list_approvals(agent["id"])
            dangerous = await opaa_main.authorize_tool_call(agent["id"], "workspace_write", {"path": "a.txt", "content": "x"})
            return safe, approvals_after_safe, dangerous

        safe, approvals_after_safe, dangerous = asyncio.run(scenario())
        assert safe is None
        assert approvals_after_safe == []
        assert dangerous["error"] == "approval_denied"
        approvals = client.get(f"/api/agents/{agent['id']}/approvals").json()
        assert approvals[0]["status"] == "expired"
        assert client.get(f"/api/agents/{agent['id']}").json()["permissions"].get("workspace.write") is not True


def test_full_policy_grants_missing_capability_and_runs_without_approval(tmp_path, monkeypatch):
    _patch_root(monkeypatch, tmp_path)
    with TestClient(app) as client:
        agent = client.post("/api/agents", json={"name": "full-agent", "approval_policy": "full"}).json()

        async def scenario():
            return await opaa_main.authorize_tool_call(agent["id"], "workspace_write", {"path": "a.txt", "content": "x"})

        assert asyncio.run(scenario()) is None
        assert client.get(f"/api/agents/{agent['id']}/approvals").json() == []
        assert client.get(f"/api/agents/{agent['id']}").json()["permissions"]["workspace.write"] is True


def test_workspace_scope_limits_node_kind_for_tasks(tmp_path, monkeypatch):
    _patch_root(monkeypatch, tmp_path)
    with TestClient(app) as client:
        cloud = client.post("/api/nodes/pairing-codes").json()["pairing_code"]
        cloud_node = client.post("/api/nodes/pair", json={"pairing_code": cloud, "report": {"node_type": "cloud", "operating_system": "linux", "architecture": "x86_64", "cpu": 8, "memory_mb": 16384, "capabilities": ["agent_task"]}}).json()
        local = client.post("/api/nodes/pairing-codes").json()["pairing_code"]
        local_node = client.post("/api/nodes/pair", json={"pairing_code": local, "report": {"node_type": "local", "operating_system": "darwin", "architecture": "arm64", "cpu": 8, "memory_mb": 16384, "capabilities": ["agent_task"]}}).json()

        agent = client.post("/api/agents", json={"name": "scope-agent", "workspace_scope": "local"}).json()
        local_task = client.post(f"/api/agents/{agent['id']}/node-tasks", json={"instruction": "本地任务"}).json()
        assert local_task["node_id"] == local_node["node_id"]

        client.put(f"/api/agents/{agent['id']}/workspace-scope", json={"workspace_scope": "cloud"})
        cloud_task = client.post(f"/api/agents/{agent['id']}/node-tasks", json={"instruction": "云端任务"}).json()
        assert cloud_task["node_id"] == cloud_node["node_id"]

        client.put(f"/api/agents/{agent['id']}/workspace-scope", json={"workspace_scope": "local_cloud"})
        combined_task = client.post(f"/api/agents/{agent['id']}/node-tasks", json={"instruction": "任一任务"}).json()
        assert combined_task["node_id"] in {cloud_node["node_id"], local_node["node_id"]}

        client.put(f"/api/agents/{agent['id']}/workspace-scope", json={"workspace_scope": "all"})
        all_task = client.post(f"/api/agents/{agent['id']}/node-tasks", json={"instruction": "全部任务"}).json()
        assert all_task["node_id"] in {cloud_node["node_id"], local_node["node_id"]}
