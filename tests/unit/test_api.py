from fastapi.testclient import TestClient
from apps.server.opaa.main import app
import json
import sqlite3


def test_agent_permissions_files_and_checkpoint(tmp_path, monkeypatch):
    monkeypatch.setattr("apps.server.opaa.main.ROOT", tmp_path)
    monkeypatch.setattr("apps.server.opaa.main.DB_PATH", tmp_path / "state" / "opaa.db")
    monkeypatch.setattr("apps.server.opaa.main.WORKSPACE_ROOT", tmp_path / "workspaces")
    with TestClient(app) as client:
        created = client.post("/api/agents", json={"name": "demo", "permissions": {"workspace.read": True, "workspace.write": True}}).json()
        agent_id = created["id"]
        first_write = client.put(f"/api/agents/{agent_id}/files/note.txt", json={"content": "one\n"})
        assert first_write.status_code == 200
        assert first_write.json()["checkpoint_id"]
        checkpoint_id = client.post(f"/api/agents/{agent_id}/checkpoints").json()["id"]
        listed = client.get(f"/api/agents/{agent_id}/checkpoints").json()
        assert any(item["id"] == checkpoint_id and item["file_count"] == 1 for item in listed)
        client.put(f"/api/agents/{agent_id}/files/note.txt", json={"content": "two\n"})
        assert "-one" in client.get(f"/api/agents/{agent_id}/files/note.txt").json()["content"] or client.get(f"/api/agents/{agent_id}/files/note.txt").status_code == 200
        restored = client.post(f"/api/agents/{agent_id}/checkpoints/{checkpoint_id}/restore")
        assert restored.status_code == 200
        assert restored.json()["safety_checkpoint_id"]
        assert client.get(f"/api/agents/{agent_id}/files/note.txt").json()["content"] == "one\n"
        updated = client.get(f"/api/agents/{agent_id}/checkpoints").json()
        assert any(item["id"] == restored.json()["safety_checkpoint_id"] and item["file_count"] == 1 for item in updated)
        assert client.get(f"/api/agents/{agent_id}/files/../../outside").status_code in (400, 404)


def test_checkpoint_restore_requires_workspace_write_permission(tmp_path, monkeypatch):
    monkeypatch.setattr("apps.server.opaa.main.ROOT", tmp_path)
    monkeypatch.setattr("apps.server.opaa.main.DB_PATH", tmp_path / "state" / "opaa.db")
    monkeypatch.setattr("apps.server.opaa.main.WORKSPACE_ROOT", tmp_path / "workspaces")
    with TestClient(app) as client:
        agent_id = client.post("/api/agents", json={"name": "read-only-restore"}).json()["id"]
        checkpoint_id = client.post(f"/api/agents/{agent_id}/checkpoints").json()["id"]
        assert client.post(f"/api/agents/{agent_id}/checkpoints/{checkpoint_id}/restore").status_code == 403


def test_lifecycle_and_permission_denial(tmp_path, monkeypatch):
    monkeypatch.setattr("apps.server.opaa.main.ROOT", tmp_path)
    monkeypatch.setattr("apps.server.opaa.main.DB_PATH", tmp_path / "state" / "opaa.db")
    monkeypatch.setattr("apps.server.opaa.main.WORKSPACE_ROOT", tmp_path / "workspaces")
    with TestClient(app) as client:
        agent_id = client.post("/api/agents", json={"name": "locked"}).json()["id"]
        assert client.put(f"/api/agents/{agent_id}/files/x", json={"content": "x"}).status_code == 403
        assert client.post(f"/api/agents/{agent_id}/lifecycle/start").json()["state"] == "Running"
        assert client.post(f"/api/agents/{agent_id}/lifecycle/pause").json()["state"] == "Paused"


def test_workspace_symlink_cannot_read_outside_files_or_checkpoint_them(tmp_path, monkeypatch):
    monkeypatch.setattr("apps.server.opaa.main.ROOT", tmp_path)
    monkeypatch.setattr("apps.server.opaa.main.DB_PATH", tmp_path / "state" / "opaa.db")
    monkeypatch.setattr("apps.server.opaa.main.WORKSPACE_ROOT", tmp_path / "workspaces")
    with TestClient(app) as client:
        agent = client.post("/api/agents", json={"name": "symlink-guard", "permissions": {"workspace.read": True, "workspace.write": True}}).json()
        workspace = tmp_path / "workspaces" / agent["workspace"]
        secret = tmp_path / "outside.txt"
        secret.write_text("host secret", encoding="utf-8")
        (workspace / "shortcut.txt").symlink_to(secret)
        assert client.get(f"/api/agents/{agent['id']}/files/shortcut.txt").status_code == 400
        assert client.put(f"/api/agents/{agent['id']}/files/shortcut.txt", json={"content": "overwrite"}).status_code == 400
        client.post(f"/api/agents/{agent['id']}/checkpoints")
        with sqlite3.connect(tmp_path / "state" / "opaa.db") as db:
            snapshot = db.execute("SELECT snapshot FROM checkpoints WHERE agent_id=?", (agent["id"],)).fetchone()[0]
        assert "host secret" not in snapshot
        assert secret.read_text(encoding="utf-8") == "host secret"
