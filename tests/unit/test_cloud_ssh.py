import json
import subprocess

import pytest
from fastapi.testclient import TestClient

from apps.server.opaa.main import app, cloud_config_path
from runtime.nodes import ssh_cloud as cloud_lib


def configure_state(tmp_path, monkeypatch):
    monkeypatch.setattr("apps.server.opaa.main.ROOT", tmp_path)
    monkeypatch.setattr("apps.server.opaa.main.DB_PATH", tmp_path / "state" / "opaa.db")
    monkeypatch.setattr("apps.server.opaa.main.WORKSPACE_ROOT", tmp_path / "workspaces")
    monkeypatch.setattr("apps.server.opaa.main.SKILLS_ROOT", tmp_path / "skills")


def test_validate_connection():
    config = cloud_lib.validate_connection(" s1.serv00.com ", 22, "alice", "pass123", None, "")
    assert config["host"] == "s1.serv00.com" and config["remote_dir"] == "~/opa-cloud"
    for kwargs in (
        {"host": "bad host", "port": 22, "username": "u", "password": "p"},
        {"host": "s1.serv00.com", "port": 0, "username": "u", "password": "p"},
        {"host": "s1.serv00.com", "port": 22, "username": "u", "password": None, "private_key": None},
        {"host": "s1.serv00.com", "port": 22, "username": "u", "password": "p", "private_key": None, "remote_dir": "../etc"},
    ):
        with pytest.raises(cloud_lib.CloudSSHError):
            cloud_lib.validate_connection(kwargs["host"], kwargs["port"], kwargs["username"], kwargs.get("password"), kwargs.get("private_key"), kwargs.get("remote_dir"))


def test_probe_uses_askpass_and_parses_remote_info(tmp_path, monkeypatch):
    captured = {}

    def fake_run(argv, **kwargs):
        captured["argv"] = argv
        captured["env"] = kwargs["env"]
        askpass = kwargs["env"]["SSH_ASKPASS"]
        captured["askpass_content"] = open(askpass, encoding="utf-8").read()
        captured["askpass_mode"] = oct(__import__("os").stat(askpass).st_mode & 0o777)
        return subprocess.CompletedProcess(argv, 0, b"OPA_CLOUD_OK\ns4.serv00.com\nFreeBSD 14.1-RELEASE\nHOME=/usr/home/alice\nPYTHON=/usr/local/bin/python3\nDOCKER=\nDIR_OK=~/opa-cloud\n", b"")

    monkeypatch.setattr(cloud_lib.subprocess, "run", fake_run)
    config = cloud_lib.validate_connection("s4.serv00.com", 22, "alice", "secret", None, "~/opa-cloud")
    info = cloud_lib.probe(config, tmp_path / "state")
    assert info["hostname"] == "s4.serv00.com" and info["os"] == "FreeBSD 14.1-RELEASE"
    assert info["has_python"] is True and info["has_docker"] is False and info["dir_ok"] is True
    assert "SSH_ASKPASS_REQUIRE" in captured["env"] and captured["env"]["SSH_ASKPASS_REQUIRE"] == "force"
    assert "OPA_SSH_PASSWORD" in captured["askpass_content"]
    assert captured["askpass_mode"] == "0o700"
    assert captured["argv"][-1].startswith("echo OPA_CLOUD_OK")
    assert captured["argv"][-2] == "alice@s4.serv00.com"
    # 退出码 255 时给出中文提示
    monkeypatch.setattr(cloud_lib.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a[0], 255, b"", b"alice@s4.serv00.com: Permission denied (password).\n"))
    with pytest.raises(cloud_lib.CloudSSHError) as exc:
        cloud_lib.probe(config, tmp_path / "state")
    assert "用户名或密码不正确" in str(exc.value)


def test_cloud_connect_status_disconnect_endpoints(tmp_path, monkeypatch):
    configure_state(tmp_path, monkeypatch)

    def fake_probe(config, state_dir=None):
        return {"hostname": "s4.serv00.com", "os": "FreeBSD 14.1-RELEASE", "home": "/usr/home/alice", "has_python": True, "has_docker": False, "dir_ok": True}

    monkeypatch.setattr(cloud_lib, "probe", fake_probe)
    deployed_calls = []

    def fake_deploy(config, worker_config, state_dir=None):
        deployed_calls.append({"config": config, "worker_config": worker_config})
        return {"deployed": True, "worker_running": True, "worker_pid": "123", "deployed_at": "2027-01-01T00:00:00+00:00", "message": "云端 OPA 已自动部署并启动"}

    monkeypatch.setattr("apps.server.opaa.main.cloud_deploy_lib.deploy_worker", fake_deploy)
    monkeypatch.setattr("apps.server.opaa.main.cloud_deploy_lib.stop_worker", lambda *a, **k: True)
    with TestClient(app) as client:
        status = client.get("/api/cloud/status").json()
        assert status["configured"] is False and status["connected"] is False
        bad = client.post("/api/cloud/connect", json={"host": "bad host", "username": "alice", "password": "p"})
        assert bad.status_code == 400 and "服务器地址格式不正确" in bad.json()["detail"]
        connected = client.post("/api/cloud/connect", json={"host": "s4.serv00.com", "username": "alice", "password": "secret", "remote_dir": "~/opa-cloud"})
        assert connected.status_code == 200, connected.text
        data = connected.json()
        assert data["connected"] is True and data["hostname"] == "s4.serv00.com" and data["has_python"] is True
        assert data["deploy"]["deployed"] is True and data["deploy"]["worker_running"] is True
        assert "password" not in data and "private_key" not in data
        assert deployed_calls and deployed_calls[0]["config"]["host"] == "s4.serv00.com"
        saved = cloud_config_path()
        assert saved.is_file()
        assert oct(saved.stat().st_mode & 0o777) == "0o600"
        assert json.loads(saved.read_text(encoding="utf-8"))["password"] == "secret"
        status = client.get("/api/cloud/status").json()
        assert status["configured"] is True and status["connected"] is True and status["host"] == "s4.serv00.com"
        assert status["deploy"]["worker_pid"] == "123"
        synced = client.post("/api/cloud/deploy")
        assert synced.status_code == 200 and synced.json()["deploy"]["deployed"] is True
        assert len(deployed_calls) == 2
        removed = client.delete("/api/cloud/connect")
        assert removed.status_code == 200
        assert not saved.exists()
        assert client.get("/api/cloud/status").json()["configured"] is False

    def failing_probe(config, state_dir=None):
        raise cloud_lib.CloudSSHError("连接超时，请检查网络、服务器地址或端口")

    monkeypatch.setattr(cloud_lib, "probe", failing_probe)
    monkeypatch.setattr("apps.server.opaa.main.cloud_deploy_lib.deploy_worker", lambda *a, **k: {"deployed": True, "worker_running": True})
    with TestClient(app) as client:
        failed = client.post("/api/cloud/connect", json={"host": "s4.serv00.com", "username": "alice", "password": "x"})
        assert failed.status_code == 400 and "连接超时" in failed.json()["detail"]


def test_cloud_command_tool_runs_on_server_when_connected(tmp_path, monkeypatch):
    configure_state(tmp_path, monkeypatch)
    cloud_lib.save_config(tmp_path / "state" / "cloud_ssh.json", {
        "host": "s4.serv00.com", "port": 22, "username": "alice", "password": "secret",
        "remote_dir": "~/opa-cloud", "connected": True, "hostname": "s4.serv00.com", "os": "FreeBSD 14.1-RELEASE",
    })
    calls = []

    def fake_execute(config, command, timeout=60, state_dir=None):
        calls.append((config["host"], command, timeout))
        return {"exit_code": 0, "stdout": "opa-cloud\n", "stderr": ""}

    monkeypatch.setattr(cloud_lib, "execute_command", fake_execute)
    requests = []

    class FakeResponse:
        def raise_for_status(self): return None
        def json(self):
            messages = requests[-1]["messages"]
            if not any(m.get("role") == "tool" for m in messages):
                return {"choices": [{"message": {"role": "assistant", "content": None, "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "cloud_command", "arguments": json.dumps({"command": "ls ~/opa-cloud"})}}]}}]}
            return {"choices": [{"message": {"role": "assistant", "content": "云服务器目录里是空的。"}}]}

    class FakeClient:
        def __init__(self, **_kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *_): return None
        async def post(self, _url, **kwargs):
            requests.append(kwargs["json"])
            return FakeResponse()

    monkeypatch.setattr("apps.server.opaa.main.httpx.AsyncClient", FakeClient)
    with TestClient(app) as client:
        agent = client.post("/api/agents", json={"name": "cloud-agent", "approval_policy": "auto", "permissions": {"terminal.run": True}}).json()
        provider = client.post("/api/providers", json={"preset_id": "custom", "endpoint": "https://models.example/v1", "api_key": "k", "model": "m", "capabilities": ["chat", "tool_calls"]}).json()
        reply = client.post(f"/api/agents/{agent['id']}/chat", json={"message": "看看云服务器目录", "provider_id": provider["provider_id"]})
        assert reply.status_code == 200, reply.text
        assert reply.json()["content"] == "云服务器目录里是空的。"
        assert calls == [("s4.serv00.com", "ls ~/opa-cloud", 60.0)]
        tool_names = [tool["function"]["name"] for tool in requests[0]["tools"]]
        assert "cloud_command" in tool_names
        assert "已连接的云服务器" in requests[0]["messages"][0]["content"]
        assert any(m.get("role") == "tool" and "opa-cloud" in m.get("content", "") for m in requests[-1]["messages"])


def test_cloud_command_reports_not_connected(tmp_path, monkeypatch):
    configure_state(tmp_path, monkeypatch)
    requests = []

    class FakeResponse:
        def raise_for_status(self): return None
        def json(self):
            if not any(m.get("role") == "tool" for m in requests[-1]["messages"]):
                return {"choices": [{"message": {"role": "assistant", "content": None, "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "cloud_command", "arguments": "{\"command\":\"ls\"}"}}]}}]}
            return {"choices": [{"message": {"role": "assistant", "content": "还没有连接云服务器。"}}]}

    class FakeClient:
        def __init__(self, **_kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *_): return None
        async def post(self, _url, **kwargs):
            requests.append(kwargs["json"])
            return FakeResponse()

    monkeypatch.setattr("apps.server.opaa.main.httpx.AsyncClient", FakeClient)
    with TestClient(app) as client:
        agent = client.post("/api/agents", json={"name": "no-cloud", "approval_policy": "full"}).json()
        provider = client.post("/api/providers", json={"preset_id": "custom", "endpoint": "https://models.example/v1", "api_key": "k", "model": "m", "capabilities": ["chat", "tool_calls"]}).json()
        # 没连接云服务器时工具不会出现在模型工具列表中
        client.post(f"/api/agents/{agent['id']}/chat", json={"message": "测试", "provider_id": provider["provider_id"]})
        tool_names = [tool["function"]["name"] for tool in requests[0]["tools"]]
        assert "cloud_command" not in tool_names
