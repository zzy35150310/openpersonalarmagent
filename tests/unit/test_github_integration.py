import json
import stat

from fastapi.testclient import TestClient

from apps.server.opaa.main import app
from runtime.integrations import github as github_lib


class FakeResponse:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code
        self.content = json.dumps(payload).encode("utf-8")

    def json(self):
        return self._payload


class FakeClient:
    calls = []

    def __init__(self, timeout=None, headers=None):
        self.headers = headers or {}

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def request(self, method, url, params=None, json=None):
        FakeClient.calls.append((method, url, params, json, dict(self.headers)))
        if url.endswith("/user"):
            return FakeResponse({"login": "octo-test", "name": "Octo Test", "avatar_url": "https://example.com/a.png"})
        if url.endswith("/user/repos"):
            return FakeResponse([{"full_name": "owner/demo", "private": False, "description": "demo", "html_url": "https://github.com/owner/demo", "updated_at": "2027-01-01T00:00:00Z"}])
        if url.endswith("/user/codespaces") and method == "GET":
            return FakeResponse({"codespaces": [{"name": "demo-space", "state": "Available", "repository": {"full_name": "owner/demo"}, "web_url": "https://github.com/codespaces/demo-space", "machine": {"display_name": "2-core"}}]})
        if url.endswith("/user/codespaces") and method == "POST":
            return FakeResponse({"name": "new-space", "state": "Queued", "repository": {"full_name": "owner/demo"}})
        if "/user/codespaces/" in url and url.endswith("/start"):
            return FakeResponse({"name": "demo-space", "state": "Starting"})
        if "/user/codespaces/" in url and url.endswith("/stop"):
            return FakeResponse({"name": "demo-space", "state": "ShuttingDown"})
        if url.endswith("/repos/owner/demo"):
            return FakeResponse({"id": 123, "full_name": "owner/demo", "private": False, "default_branch": "main", "html_url": "https://github.com/owner/demo", "stargazers_count": 7, "open_issues_count": 2, "pushed_at": "2027-01-01T00:00:00Z"})
        if url.endswith("/repos/owner/demo/issues") and method == "GET":
            return FakeResponse([{"number": 3, "title": "Bug", "state": "open", "html_url": "https://github.com/owner/demo/issues/3", "user": {"login": "octo-test"}}])
        if url.endswith("/repos/owner/demo/issues") and method == "POST":
            return FakeResponse({"number": 4, "title": "New issue", "state": "open", "html_url": "https://github.com/owner/demo/issues/4"})
        raise AssertionError(f"unexpected request: {method} {url}")


def configure_state(tmp_path, monkeypatch):
    monkeypatch.setattr("apps.server.opaa.main.ROOT", tmp_path)
    monkeypatch.setattr("apps.server.opaa.main.DB_PATH", tmp_path / "state" / "opaa.db")
    monkeypatch.setattr("apps.server.opaa.main.WORKSPACE_ROOT", tmp_path / "workspaces")
    monkeypatch.setattr("apps.server.opaa.main.SKILLS_ROOT", tmp_path / "skills")


def test_github_binding_builtin_plugins_and_codespaces(tmp_path, monkeypatch):
    configure_state(tmp_path, monkeypatch)
    FakeClient.calls = []
    monkeypatch.setattr(github_lib.httpx, "Client", FakeClient)

    with TestClient(app) as client:
        assert client.get("/api/github/status").json()["connected"] is False
        connected = client.post("/api/github/connect", json={"token": "ghp_test_token_only", "default_repo": "owner/demo"})
        assert connected.status_code == 200, connected.text
        assert connected.json()["login"] == "octo-test"
        assert connected.json()["default_repo"] == "owner/demo"

        state_file = tmp_path / "state" / "github.json"
        assert state_file.is_file()
        assert stat.S_IMODE(state_file.stat().st_mode) == 0o600
        assert "ghp_test_token_only" not in json.dumps(client.get("/api/github/status").json())

        agent = client.post("/api/agents", json={"name": "github-agent"}).json()
        plugins = client.get(f"/api/plugins?agent_id={agent['id']}").json()
        builtins = {item["id"]: item for item in plugins if item.get("builtin")}
        assert set(builtins) == {"builtin-github", "builtin-computer-use", "builtin-pi"}
        assert all(item["enabled"] for item in builtins.values())
        assert builtins["builtin-github"]["requires_binding"] == "github"
        assert "GitHub" in builtins["builtin-github"]["instructions_preview"]
        assert "Pi" in builtins["builtin-pi"]["instructions_preview"]
        assert "陪伴" not in builtins["builtin-pi"]["name"] + builtins["builtin-pi"]["instructions_preview"]
        assert builtins["builtin-pi"]["name"] == "Pi 提示词优化"
        assert client.delete("/api/plugins/builtin-github").status_code == 400

        config = github_lib.load_config(state_file)
        assert github_lib.run_action(config, "list_repos", {})["repos"][0]["full_name"] == "owner/demo"
        assert github_lib.run_action(config, "list_codespaces", {})["codespaces"][0]["name"] == "demo-space"
        started = github_lib.run_action(config, "start_codespace", {"name": "demo-space"})
        assert started["codespace"]["state"] == "Starting"
        created = github_lib.run_action(config, "create_codespace", {})
        assert created["codespace"]["name"] == "new-space"
        issue = github_lib.run_action(config, "create_issue", {"title": "New issue", "body": "hello"})
        assert issue["number"] == 4

        assert client.delete("/api/github").status_code == 200
        assert client.get("/api/github/status").json()["connected"] is False
        assert not state_file.exists()
