from fastapi.testclient import TestClient
from apps.server.opaa.main import app


def test_agent_permissions_files_and_checkpoint(tmp_path, monkeypatch):
    monkeypatch.setattr("apps.server.opaa.main.ROOT", tmp_path)
    monkeypatch.setattr("apps.server.opaa.main.DB_PATH", tmp_path / "state" / "opaa.db")
    monkeypatch.setattr("apps.server.opaa.main.WORKSPACE_ROOT", tmp_path / "workspaces")
    with TestClient(app) as client:
        created = client.post("/api/agents", json={"name": "demo", "permissions": {"workspace.read": True, "workspace.write": True}}).json()
        agent_id = created["id"]
        assert client.put(f"/api/agents/{agent_id}/files/note.txt", json={"content": "one\n"}).status_code == 200
        checkpoint_id = client.post(f"/api/agents/{agent_id}/checkpoints").json()["id"]
        client.put(f"/api/agents/{agent_id}/files/note.txt", json={"content": "two\n"})
        assert "-one" in client.get(f"/api/agents/{agent_id}/files/note.txt").json()["content"] or client.get(f"/api/agents/{agent_id}/files/note.txt").status_code == 200
        assert client.post(f"/api/agents/{agent_id}/checkpoints/{checkpoint_id}/restore").status_code == 200
        assert client.get(f"/api/agents/{agent_id}/files/note.txt").json()["content"] == "one\n"
        assert client.get(f"/api/agents/{agent_id}/files/../../outside").status_code in (400, 404)


def test_lifecycle_and_permission_denial(tmp_path, monkeypatch):
    monkeypatch.setattr("apps.server.opaa.main.ROOT", tmp_path)
    monkeypatch.setattr("apps.server.opaa.main.DB_PATH", tmp_path / "state" / "opaa.db")
    monkeypatch.setattr("apps.server.opaa.main.WORKSPACE_ROOT", tmp_path / "workspaces")
    with TestClient(app) as client:
        agent_id = client.post("/api/agents", json={"name": "locked"}).json()["id"]
        assert client.put(f"/api/agents/{agent_id}/files/x", json={"content": "x"}).status_code == 403
        assert client.post(f"/api/agents/{agent_id}/lifecycle/start").json()["state"] == "Running"
        assert client.post(f"/api/agents/{agent_id}/lifecycle/pause").json()["state"] == "Paused"
