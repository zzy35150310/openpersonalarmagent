import json

from fastapi.testclient import TestClient

from apps.server.opaa.main import app
from core.agent.skills import discover_skills


def configure_state(tmp_path, monkeypatch):
    monkeypatch.setattr("apps.server.opaa.main.ROOT", tmp_path)
    monkeypatch.setattr("apps.server.opaa.main.DB_PATH", tmp_path / "state" / "opaa.db")
    monkeypatch.setattr("apps.server.opaa.main.WORKSPACE_ROOT", tmp_path / "workspaces")
    monkeypatch.setattr("apps.server.opaa.main.SKILLS_ROOT", tmp_path / "skills")


def test_discover_skills_rejects_symlinked_entries(tmp_path):
    root = tmp_path / "skills"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "skill.json").write_text(json.dumps({"id": "outside", "name": "outside", "description": "outside"}))
    (outside / "SKILL.md").write_text("not trusted")
    (root / "outside").symlink_to(outside, target_is_directory=True)
    skills, errors = discover_skills([(root, "用户")])
    assert skills == []
    assert any("符号链接" in error for error in errors)


def test_discover_skills_rejects_symlinked_instruction_file(tmp_path):
    root = tmp_path / "skills"
    skill_dir = root / "linked-entry"
    skill_dir.mkdir(parents=True)
    outside = tmp_path / "outside.md"
    outside.write_text("external instructions")
    (skill_dir / "skill.json").write_text(json.dumps({"id": "linked-entry", "name": "linked", "description": "linked"}))
    (skill_dir / "SKILL.md").symlink_to(outside)
    skills, errors = discover_skills([(root, "用户")])
    assert skills == []
    assert any("入口不能是符号链接" in error for error in errors)


def test_skill_enable_requires_permissions_and_is_injected_into_chat(tmp_path, monkeypatch):
    configure_state(tmp_path, monkeypatch)
    requests = []

    class FakeResponse:
        def raise_for_status(self):
            return None
        def json(self):
            return {"choices": [{"message": {"role": "assistant", "content": "已按工作区检查指引完成。"}}]}

    class FakeClient:
        def __init__(self, **_kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *_): return None
        async def post(self, _url, **kwargs):
            requests.append(kwargs["json"])
            return FakeResponse()

    monkeypatch.setattr("apps.server.opaa.main.httpx.AsyncClient", FakeClient)
    with TestClient(app) as client:
        denied = client.post("/api/agents", json={"name": "no-read", "permissions": {"workspace.read": False}}).json()
        blocked = client.put(f"/api/agents/{denied['id']}/skills", json={"skill_ids": ["workspace-review"]})
        assert blocked.status_code == 409
        assert blocked.json()["detail"]["missing_permissions"] == ["workspace.read"]

        agent = client.post("/api/agents", json={"name": "skill-agent", "permissions": {"workspace.read": True}}).json()
        listed = client.get(f"/api/agents/{agent['id']}/skills").json()
        assert any(skill["id"] == "workspace-review" and not skill["enabled"] for skill in listed["skills"])
        enabled = client.put(f"/api/agents/{agent['id']}/skills", json={"skill_ids": ["workspace-review"]})
        assert enabled.status_code == 200
        provider = client.post("/api/providers", json={"preset_id": "custom", "endpoint": "https://models.example/v1", "api_key": "test-key", "model": "test-model", "capabilities": ["chat"]}).json()
        client.post(f"/api/agents/{agent['id']}/lifecycle/start")
        reply = client.post(f"/api/agents/{agent['id']}/chat", json={"message": "检查工作区", "provider_id": provider["provider_id"]})
        assert reply.status_code == 200
        assert "工作区检查" in requests[0]["messages"][0]["content"]
        assert "工具调用通过执行层权限检查" in requests[0]["messages"][0]["content"]

