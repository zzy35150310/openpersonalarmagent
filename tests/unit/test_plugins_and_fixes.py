import io
import json
import zipfile

import httpx
import pytest
from fastapi.testclient import TestClient

from apps.server.opaa.main import app
from core.agent import plugins as plugin_lib
from core.agent.skills import discover_skills, parse_frontmatter
from runtime.nodes import desktop


def configure_state(tmp_path, monkeypatch):
    monkeypatch.setattr("apps.server.opaa.main.ROOT", tmp_path)
    monkeypatch.setattr("apps.server.opaa.main.DB_PATH", tmp_path / "state" / "opaa.db")
    monkeypatch.setattr("apps.server.opaa.main.WORKSPACE_ROOT", tmp_path / "workspaces")
    monkeypatch.setattr("apps.server.opaa.main.SKILLS_ROOT", tmp_path / "skills")


def make_zip(files):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return buffer.getvalue()


OPA_PLUGIN_ZIP = make_zip({
    "hello-plugin/plugin.json": json.dumps({"name": "旅行规划插件", "version": "1.2.0", "description": "帮你制定行程", "instructions": "回答旅行问题时先列出预算表。"}, ensure_ascii=False),
    "hello-plugin/skills/trip-planner/SKILL.md": "---\nname: trip-planner\ndescription: 规划旅行行程\n---\n\n# 行程规划\n先确认目的地、天数和预算。",
})

DSH_PLUGIN_ZIP = make_zip({
    "dsh-demo/package.json": json.dumps({"name": "dsh-demo-plugin", "version": "0.2.0", "description": "DSH 示例插件", "dsh": {"bundle": {"patch": "./cordis.patch.yml"}}}),
    "dsh-demo/cordis.patch.yml": "- insert:\n    - id: demo\n      name: dsh-demo-plugin",
    "dsh-demo/index.js": "export const name='demo'; export function apply(){}",
    "dsh-demo/skills/dsh-helper/SKILL.md": "---\nname: dsh-helper\ndescription: >\n  DSH 风格技能\n  用于说明\n---\n\n# 技能正文\n按步骤执行。",
})

DSH_JS_ONLY_ZIP = make_zip({
    "dsh-js/package.json": json.dumps({"name": "dsh-js-only", "version": "1.0.0", "dsh": {"bundle": {"patch": "./cordis.patch.yml"}}}),
    "dsh-js/index.js": "export function apply(){}",
    "dsh-js/cordis.patch.yml": "- insert: []",
})

TRAVERSAL_ZIP = make_zip({"../evil.md": "nope"})


def test_frontmatter_and_dsh_skill_discovery(tmp_path):
    meta, body = parse_frontmatter("---\nname: demo-skill\ndescription: >\n  line one\n  line two\nrequired_permissions: [workspace.read]\n---\n\nHello body")
    assert meta["name"] == "demo-skill"
    assert meta["description"] == "line one line two"
    assert meta["required_permissions"] == ["workspace.read"]
    assert body == "Hello body"

    root = tmp_path / "skills"
    skill_dir = root / "dsh-helper"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text("---\nname: dsh-helper\ndescription: 来自 DSH 的技能\n---\n\n按指引执行", encoding="utf-8")
    skills, errors = discover_skills([(root, "用户")])
    assert errors == []
    assert [skill.id for skill in skills] == ["dsh-helper"]
    assert skills[0].description == "来自 DSH 的技能"
    assert skills[0].instructions == "按指引执行"
    assert skills[0].required_permissions == ()


def test_install_opa_plugin_auto_enables_skill_and_injects_instructions(tmp_path, monkeypatch):
    configure_state(tmp_path, monkeypatch)

    async def fake_download(url):
        assert url == "https://example.com/hello-plugin.zip"
        return OPA_PLUGIN_ZIP, url, "application/zip"

    monkeypatch.setattr(plugin_lib, "download_plugin", fake_download)
    with TestClient(app) as client:
        agent = client.post("/api/agents", json={"name": "plugin-agent"}).json()
        installed = client.post("/api/plugins/install", json={"url": "https://example.com/hello-plugin.zip", "agent_id": agent["id"]})
        assert installed.status_code == 200, installed.text
        data = installed.json()
        assert data["format"] == "opa"
        assert data["skills"][0]["id"] == "trip-planner"
        assert data["enabled_skill_ids"] == ["trip-planner"]
        assert data["enabled"] is True and data["has_instructions"] is True

        skills = client.get(f"/api/agents/{agent['id']}/skills").json()["skills"]
        assert any(skill["id"] == "trip-planner" and skill["enabled"] for skill in skills)

        listed = client.get(f"/api/plugins?agent_id={agent['id']}").json()
        assert any(item["name"] == "旅行规划插件" for item in listed)
        assert [item["id"] for item in listed if item.get("builtin")] == ["builtin-github", "builtin-computer-use", "builtin-pi"]

        exported = client.get(f"/api/plugins/{data['id']}/export")
        assert exported.status_code == 200
        assert exported.headers["content-type"].startswith("application/zip")
        with zipfile.ZipFile(io.BytesIO(exported.content)) as archive:
            names = set(archive.namelist())
            assert "skills/trip-planner/SKILL.md" in names
            manifest = json.loads(archive.read("plugin.json"))
            assert manifest["skills"] == ["trip-planner"]
            exported_skill = archive.read("skills/trip-planner/SKILL.md").decode("utf-8")
            assert "name: trip-planner" in exported_skill and "先确认目的地" in exported_skill

        removed = client.delete(f"/api/plugins/{data['id']}")
        assert removed.status_code == 200
        assert removed.json()["removed_skills"] == ["trip-planner"]
        assert client.get(f"/api/agents/{agent['id']}/skills").json()["skills"] == [s for s in client.get(f"/api/agents/{agent['id']}/skills").json()["skills"] if s["id"] != "trip-planner"]


def test_install_dsh_plugin_imports_skills_and_reports_js_unsupported(tmp_path, monkeypatch):
    configure_state(tmp_path, monkeypatch)

    async def fake_download(url):
        return DSH_PLUGIN_ZIP, url, "application/zip"

    monkeypatch.setattr(plugin_lib, "download_plugin", fake_download)
    with TestClient(app) as client:
        agent = client.post("/api/agents", json={"name": "dsh-agent"}).json()
        installed = client.post("/api/plugins/install", json={"url": "https://github.com/demo/dsh-demo", "agent_id": agent["id"]})
        assert installed.status_code == 200, installed.text
        data = installed.json()
        assert data["format"] == "dsh"
        assert data["skills"][0]["id"] == "dsh-helper"
        assert data["skills"][0]["description"] == "DSH 风格技能 用于说明"
        assert data["enabled_skill_ids"] == ["dsh-helper"]
        assert data["unsupported"] and "DSH" in data["unsupported"][0]
        assert data["has_instructions"] is False

        # 同名再装一份时自动分配不冲突的 Skill ID
        again = client.post("/api/plugins/install", json={"url": "https://github.com/demo/dsh-demo"})
        assert again.status_code == 200
        second_id = again.json()["skills"][0]["id"]
        assert second_id != "dsh-helper" and second_id.endswith("dsh-helper")


def test_install_rejects_js_only_dsh_and_traversal(tmp_path, monkeypatch):
    configure_state(tmp_path, monkeypatch)

    async def fake_download(url):
        if "js-only" in url:
            return DSH_JS_ONLY_ZIP, url, "application/zip"
        return TRAVERSAL_ZIP, url, "application/zip"

    monkeypatch.setattr(plugin_lib, "download_plugin", fake_download)
    with TestClient(app) as client:
        js_only = client.post("/api/plugins/install", json={"url": "https://example.com/js-only.zip"})
        assert js_only.status_code == 422
        assert "JS" in js_only.json()["detail"]
        traversal = client.post("/api/plugins/install", json={"url": "https://example.com/bad.zip"})
        assert traversal.status_code == 422
        assert "越界" in traversal.json()["detail"]
        assert [item for item in client.get("/api/plugins").json() if not item.get("builtin")] == []
        assert all(item.get("builtin") for item in client.get("/api/plugins").json())


def test_plugin_url_normalization():
    assert plugin_lib.normalize_plugin_url("https://github.com/owner/repo") == "https://github.com/owner/repo/archive/HEAD.zip"
    assert plugin_lib.normalize_plugin_url("github:owner/repo") == "https://github.com/owner/repo/archive/HEAD.zip"
    assert plugin_lib.normalize_plugin_url("owner/repo") == "https://github.com/owner/repo/archive/HEAD.zip"
    assert plugin_lib.normalize_plugin_url("npm:dsh-demo-plugin") == "https://registry.npmjs.org/dsh-demo-plugin/latest"
    assert plugin_lib.normalize_plugin_url("https://www.npmjs.com/package/@scope/pkg") == "https://registry.npmjs.org/@scope%2Fpkg/latest"
    with pytest.raises(plugin_lib.PluginError):
        plugin_lib.normalize_plugin_url("file:///etc/passwd")


def test_chat_error_reports_http_status_and_persists_error_message(tmp_path, monkeypatch):
    configure_state(tmp_path, monkeypatch)
    requests = []

    class FakeResponse:
        def __init__(self):
            self.status_code = 401
            self.request = httpx.Request("POST", "https://models.example/v1/chat/completions")
            self._response = httpx.Response(401, json={"error": {"message": "Invalid API key provided"}}, request=self.request)

        def raise_for_status(self):
            raise httpx.HTTPStatusError("401", request=self.request, response=self._response)

    class FakeClient:
        def __init__(self, **_kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *_): return None
        async def post(self, _url, **kwargs):
            requests.append(kwargs["json"])
            return FakeResponse()

    monkeypatch.setattr("apps.server.opaa.main.httpx.AsyncClient", FakeClient)
    with TestClient(app) as client:
        agent = client.post("/api/agents", json={"name": "error-agent"}).json()
        provider = client.post("/api/providers", json={"preset_id": "custom", "endpoint": "https://models.example/v1", "api_key": "bad", "model": "m", "capabilities": ["chat"]}).json()
        # 新建的 Agent 不需要手动启动也能直接对话
        reply = client.post(f"/api/agents/{agent['id']}/chat", json={"message": "你好", "provider_id": provider["provider_id"]})
        assert reply.status_code == 502
        detail = reply.json()["detail"]
        assert "HTTP 401" in detail and "Invalid API key provided" in detail
        messages = client.get(f"/api/agents/{agent['id']}/messages").json()
        assert messages[-1]["role"] == "assistant" and messages[-1]["extra"].get("error") is True
        assert "HTTP 401" in messages[-1]["content"]
        assert client.get(f"/api/agents/{agent['id']}").json()["state"] == "Running"
        # 错误消息不会污染下一轮模型上下文
        client.post(f"/api/agents/{agent['id']}/chat", json={"message": "再试一次", "provider_id": provider["provider_id"]})
        roles = [m["role"] for m in requests[-1]["messages"]]
        contents = [m.get("content") for m in requests[-1]["messages"]]
        assert not any(isinstance(c, str) and "HTTP 401" in c for c in contents)


def test_auto_policy_runs_when_capability_already_granted(tmp_path, monkeypatch):
    configure_state(tmp_path, monkeypatch)

    class FakeResponse:
        def raise_for_status(self): return None
        def json(self):
            return {"choices": [{"message": {"role": "assistant", "content": "写好了。"}}]}

    class FakeClient:
        def __init__(self, **_kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *_): return None
        async def post(self, _url, **kwargs):
            messages = kwargs["json"]["messages"]
            if not any(m.get("role") == "tool" for m in messages):
                return FakeResponseWithTool()
            return FakeResponse()

    class FakeResponseWithTool:
        def raise_for_status(self): return None
        def json(self):
            return {"choices": [{"message": {"role": "assistant", "content": None, "tool_calls": [{"id": "call1", "type": "function", "function": {"name": "workspace_write", "arguments": json.dumps({"path": "a.txt", "content": "hello"})}}]}}]}

    monkeypatch.setattr("apps.server.opaa.main.httpx.AsyncClient", FakeClient)
    with TestClient(app) as client:
        agent = client.post("/api/agents", json={"name": "auto-agent", "approval_policy": "auto", "permissions": {"workspace.write": True}}).json()
        provider = client.post("/api/providers", json={"preset_id": "custom", "endpoint": "https://models.example/v1", "api_key": "k", "model": "m", "capabilities": ["chat", "tool_calls"]}).json()
        reply = client.post(f"/api/agents/{agent['id']}/chat", json={"message": "写文件", "provider_id": provider["provider_id"]})
        assert reply.status_code == 200, reply.text
        assert (tmp_path / "workspaces" / agent["id"] / "a.txt").read_text(encoding="utf-8") == "hello"
        assert client.get(f"/api/agents/{agent['id']}/approvals").json() == []


def test_builtin_local_desktop_screenshot_without_node(tmp_path, monkeypatch):
    configure_state(tmp_path, monkeypatch)
    png = b"\x89PNG\r\n\x1a\n" + b"fake-png-body"

    def fake_perform(action):
        assert action == {"action": "screenshot"}
        return {"mime_type": "image/png", "width": 640, "height": 480, "image_base64": __import__("base64").b64encode(png).decode()}

    monkeypatch.setattr(desktop, "perform_desktop_action", fake_perform)
    with TestClient(app) as client:
        agent = client.post("/api/agents", json={"name": "desktop-agent", "permissions": {"desktop.view": True}}).json()
        result = client.post(f"/api/agents/{agent['id']}/desktop/screenshot")
        assert result.status_code == 200, result.text
        task_id = result.json()["task_id"]
        assert task_id
        image = client.get(f"/api/agents/{agent['id']}/node-tasks/{task_id}/screenshot")
        assert image.status_code == 200 and image.content == png
        tasks = client.get(f"/api/agents/{agent['id']}/node-tasks").json()
        assert tasks[0]["status"] == "completed" and tasks[0]["result"]["screenshot_available"] is True

    def unavailable(_action):
        raise desktop.DesktopUnavailable("未授予「屏幕录制」权限：请到系统设置授权")

    monkeypatch.setattr(desktop, "perform_desktop_action", unavailable)
    with TestClient(app) as client:
        agent = client.post("/api/agents", json={"name": "desktop-agent-2", "permissions": {"desktop.view": True}}).json()
        failed = client.post(f"/api/agents/{agent['id']}/desktop/screenshot")
        assert failed.status_code == 502
        assert "屏幕录制" in failed.json()["detail"]
