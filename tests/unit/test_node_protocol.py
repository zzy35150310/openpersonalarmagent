import base64
import json
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from apps.server.opaa.main import app


def configure_state(tmp_path, monkeypatch):
    monkeypatch.setattr("apps.server.opaa.main.ROOT", tmp_path)
    monkeypatch.setattr("apps.server.opaa.main.DB_PATH", tmp_path / "state" / "opaa.db")
    monkeypatch.setattr("apps.server.opaa.main.WORKSPACE_ROOT", tmp_path / "workspaces")


def pair_node(client, node_type="local", capabilities=None):
    code = client.post("/api/nodes/pairing-codes").json()["pairing_code"]
    result = client.post("/api/nodes/pair", json={"pairing_code": code, "report": {"node_type": node_type, "operating_system": "linux", "architecture": "x86_64", "cpu": 8, "memory_mb": 16384, "capabilities": capabilities or ["agent_task", "sandbox"]}})
    assert result.status_code == 200
    return result.json()


def test_node_pairing_task_lifecycle_and_revocation(tmp_path, monkeypatch):
    configure_state(tmp_path, monkeypatch)
    with TestClient(app) as client:
        node = pair_node(client)
        agent = client.post("/api/agents", json={"name": "node-agent"}).json()
        task = client.post(f"/api/agents/{agent['id']}/node-tasks", json={"instruction": "执行一项工作区任务", "required_capabilities": ["agent_task"]})
        assert task.status_code == 200
        assert task.json()["node_id"] == node["node_id"]
        assert client.get(f"/api/nodes/{node['node_id']}/tasks/next").status_code == 401
        headers = {"X-Node-Token": node["node_token"]}
        claimed = client.get(f"/api/nodes/{node['node_id']}/tasks/next", headers=headers).json()
        assert claimed["task_id"] == task.json()["task_id"]
        assert claimed["status"] == "running"
        assert client.post(f"/api/nodes/{node['node_id']}/tasks/{claimed['task_id']}/events", headers=headers, json={"kind": "log", "payload": {"message": "开始"}}).status_code == 200
        completed = client.post(f"/api/nodes/{node['node_id']}/tasks/{claimed['task_id']}/result", headers=headers, json={"status": "completed", "result": {"ok": True}})
        assert completed.json()["status"] == "completed"
        listing = client.get("/api/nodes").json()
        assert len(listing) == 1
        assert "node_token" not in listing[0]
        assert client.post(f"/api/nodes/{node['node_id']}/revoke").status_code == 200
        assert client.post(f"/api/nodes/{node['node_id']}/heartbeat", headers=headers, json={}).status_code == 401


def test_disconnected_node_task_is_requeued(tmp_path, monkeypatch):
    configure_state(tmp_path, monkeypatch)
    with TestClient(app) as client:
        node = pair_node(client, "cloud")
        agent = client.post("/api/agents", json={"name": "recover-agent"}).json()
        task = client.post(f"/api/agents/{agent['id']}/node-tasks", json={"instruction": "恢复任务"}).json()
        with __import__("sqlite3").connect(tmp_path / "state" / "opaa.db") as db:
            stale = (datetime.now(timezone.utc) - timedelta(minutes=2)).isoformat()
            db.execute("UPDATE nodes SET updated_at=? WHERE id=?", (stale, node["node_id"]))
        client.get("/api/nodes")
        recovered = client.get(f"/api/agents/{agent['id']}/node-tasks").json()
        assert recovered[0]["task_id"] == task["task_id"]
        assert recovered[0]["status"] == "queued"
        assert recovered[0]["node_id"] is None


def test_command_task_requires_matching_workspace_capability(tmp_path, monkeypatch):
    configure_state(tmp_path, monkeypatch)
    with TestClient(app) as client:
        denied_agent = client.post("/api/agents", json={"name": "denied-agent", "node_preference": "local"}).json()
        denied = client.post(f"/api/agents/{denied_agent['id']}/node-tasks", json={"task_type": "command", "command": "id"})
        assert denied.status_code == 403
        agent = client.post("/api/agents", json={"name": "command-agent", "node_preference": "local", "permissions": {"workspace.read": True, "workspace.write": False, "terminal.run": True, "network.access": False}}).json()
        code = client.post("/api/nodes/pairing-codes").json()["pairing_code"]
        paired = client.post("/api/nodes/pair", json={"pairing_code": code, "report": {"node_type": "local", "operating_system": "darwin", "architecture": "arm64", "cpu": 8, "capabilities": ["sandbox.command"], "workspace_ids": [agent["workspace"]]}}).json()
        task = client.post(f"/api/agents/{agent['id']}/node-tasks", json={"task_type": "command", "command": "python -V", "workspace_id": agent["workspace"]})
        assert task.status_code == 200
        assert task.json()["task_type"] == "command"
        assert task.json()["required_capabilities"] == ["sandbox.command"]
        headers = {"X-Node-Token": paired["node_token"]}
        claim = client.get(f"/api/nodes/{paired['node_id']}/tasks/next", headers=headers).json()
        assert claim["workspace_id"] == agent["workspace"]
        assert claim["command"] == "python -V"


def test_running_command_is_not_replayed_after_node_disconnect(tmp_path, monkeypatch):
    configure_state(tmp_path, monkeypatch)
    with TestClient(app) as client:
        agent = client.post("/api/agents", json={"name": "interrupt-agent", "node_preference": "local", "permissions": {"terminal.run": True}}).json()
        code = client.post("/api/nodes/pairing-codes").json()["pairing_code"]
        paired = client.post("/api/nodes/pair", json={"pairing_code": code, "report": {"node_type": "local", "operating_system": "darwin", "architecture": "arm64", "capabilities": ["sandbox.command"], "workspace_ids": [agent["workspace"]]}}).json()
        task = client.post(f"/api/agents/{agent['id']}/node-tasks", json={"task_type": "command", "command": "write-side-effect"}).json()
        headers = {"X-Node-Token": paired["node_token"]}
        claimed = client.get(f"/api/nodes/{paired['node_id']}/tasks/next", headers=headers).json()
        assert claimed["status"] == "running"
        with __import__("sqlite3").connect(tmp_path / "state" / "opaa.db") as db:
            stale = (datetime.now(timezone.utc) - timedelta(minutes=2)).isoformat()
            db.execute("UPDATE nodes SET updated_at=? WHERE id=?", (stale, paired["node_id"]))
        client.get("/api/nodes")
        recovered = client.get(f"/api/agents/{agent['id']}/node-tasks").json()[0]
        assert recovered["task_id"] == task["task_id"]
        assert recovered["status"] == "interrupted"
        assert recovered["result"]["error"] == "execution_outcome_unknown"
        assert client.get(f"/api/nodes/{paired['node_id']}/tasks/next", headers=headers).json() is None


def test_completed_node_command_can_restore_on_the_same_authorized_node(tmp_path, monkeypatch):
    configure_state(tmp_path, monkeypatch)
    with TestClient(app) as client:
        agent = client.post("/api/agents", json={"name": "restore-agent", "node_preference": "local", "permissions": {"workspace.read": True, "workspace.write": True, "terminal.run": True}}).json()
        code = client.post("/api/nodes/pairing-codes").json()["pairing_code"]
        paired = client.post("/api/nodes/pair", json={"pairing_code": code, "report": {"node_type": "local", "operating_system": "darwin", "architecture": "arm64", "capabilities": ["sandbox.command", "workspace.restore"], "workspace_ids": [agent["workspace"]]}}).json()
        command = client.post(f"/api/agents/{agent['id']}/node-tasks", json={"task_type": "command", "command": "write file"}).json()
        headers = {"X-Node-Token": paired["node_token"]}
        claimed = client.get(f"/api/nodes/{paired['node_id']}/tasks/next", headers=headers).json()
        checkpoint_id = "01234567-89ab-cdef-0123-456789abcdef"
        result = client.post(f"/api/nodes/{paired['node_id']}/tasks/{claimed['task_id']}/result", headers=headers, json={"status": "completed", "result": {"checkpoint_id": checkpoint_id, "file_changes": [{"path": "note.txt", "diff": "+changed", "checkpoint_id": checkpoint_id}]}})
        assert result.status_code == 200
        restore = client.post(f"/api/agents/{agent['id']}/node-tasks/{command['task_id']}/restore")
        assert restore.status_code == 200
        assert restore.json()["task_type"] == "restore"
        assert restore.json()["node_id"] == paired["node_id"]
        assert restore.json()["required_capabilities"] == ["workspace.restore"]
        restore_task = client.get(f"/api/nodes/{paired['node_id']}/tasks/next", headers=headers).json()
        assert restore_task["instruction"] == checkpoint_id


def test_node_checkpoint_restore_requires_workspace_write(tmp_path, monkeypatch):
    configure_state(tmp_path, monkeypatch)
    with TestClient(app) as client:
        agent = client.post("/api/agents", json={"name": "read-only-node"}).json()
        assert client.post(f"/api/agents/{agent['id']}/node-tasks/missing/restore").status_code == 403


def test_node_result_limit_accepts_maximum_screenshot_payload(tmp_path, monkeypatch):
    configure_state(tmp_path, monkeypatch)
    with TestClient(app) as client:
        agent = client.post("/api/agents", json={"name": "screenshot-agent", "permissions": {"workspace.read": True, "desktop.view": True}}).json()
        code = client.post("/api/nodes/pairing-codes").json()["pairing_code"]
        paired = client.post("/api/nodes/pair", json={"pairing_code": code, "report": {"node_type": "local", "operating_system": "darwin", "architecture": "arm64", "capabilities": ["desktop.view"], "workspace_ids": [agent["workspace"]]}}).json()
        task = client.post(f"/api/agents/{agent['id']}/node-tasks", json={"task_type": "desktop", "instruction": json.dumps({"action": "screenshot"})}).json()
        headers = {"X-Node-Token": paired["node_token"]}
        claimed = client.get(f"/api/nodes/{paired['node_id']}/tasks/next", headers=headers).json()
        assert claimed["task_id"] == task["task_id"]
        image_bytes = b"\x89PNG\r\n\x1a\n" + bytes(8 * 1024 * 1024 - 8)
        encoded = base64.b64encode(image_bytes).decode("ascii")
        result = client.post(f"/api/nodes/{paired['node_id']}/tasks/{task['task_id']}/result", headers=headers, json={"status": "completed", "result": {"mime_type": "image/png", "width": 4096, "height": 2160, "image_base64": encoded}})
        assert result.status_code == 200
        listed = client.get(f"/api/agents/{agent['id']}/node-tasks").json()[0]["result"]
        assert listed["screenshot_available"] is True
        assert "image_base64" not in listed
        screenshot = client.get(f"/api/agents/{agent['id']}/node-tasks/{task['task_id']}/screenshot")
        assert screenshot.status_code == 200
        assert screenshot.content == image_bytes
        other = client.post("/api/agents", json={"name": "no-screen-permission"}).json()
        denied = client.get(f"/api/agents/{other['id']}/node-tasks/{task['task_id']}/screenshot")
        assert denied.status_code == 403
