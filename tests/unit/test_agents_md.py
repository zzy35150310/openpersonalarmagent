from fastapi.testclient import TestClient

from apps.server.opaa.main import app, agents_md_path, read_agents_md, read_workspace_agents_md


def configure_state(tmp_path, monkeypatch):
    monkeypatch.setattr("apps.server.opaa.main.ROOT", tmp_path)
    monkeypatch.setattr("apps.server.opaa.main.DB_PATH", tmp_path / "state" / "opaa.db")
    monkeypatch.setattr("apps.server.opaa.main.WORKSPACE_ROOT", tmp_path / "workspaces")
    monkeypatch.setattr("apps.server.opaa.main.SKILLS_ROOT", tmp_path / "skills")


def test_agents_md_default_edit_and_workspace_read(tmp_path, monkeypatch):
    configure_state(tmp_path, monkeypatch)
    with TestClient(app) as client:
        info = client.get("/api/agents-md")
        assert info.status_code == 200
        data = info.json()
        assert "用中文回答" in data["content"]
        assert data["max_length"] == 20000
        assert agents_md_path().is_file()

        updated = client.put("/api/agents-md", json={"content": "# 我的规则\n- 回答不超过三句。\n"})
        assert updated.status_code == 200, updated.text
        assert updated.json()["saved"] is True
        assert agents_md_path().read_text(encoding="utf-8") == "# 我的规则\n- 回答不超过三句。\n"
        assert read_agents_md() == "# 我的规则\n- 回答不超过三句。\n"

        too_long = client.put("/api/agents-md", json={"content": "x" * 20001})
        assert too_long.status_code == 422

        agent = client.post("/api/agents", json={"name": "agents-md-agent"}).json()
        workspace = tmp_path / "workspaces" / agent["workspace"]
        workspace.mkdir(parents=True, exist_ok=True)
        (workspace / "AGENTS.md").write_text("# 工作区规则\n- 只改文档。\n", encoding="utf-8")
        assert read_workspace_agents_md(agent["id"]) == "# 工作区规则\n- 只改文档。\n"
