import io
import json
import os
import shutil
import subprocess
import tarfile
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from apps.server.opaa.main import app
from runtime.nodes import cloud_deploy as deploy_lib


def _cp(cmd, code=0, out=b"", err=b""):
    return subprocess.CompletedProcess(cmd, code, out, err)


def test_bundle_contains_worker_and_dir_expr():
    bundle = deploy_lib.build_bundle()
    assert len(bundle) > 5000
    with tarfile.open(fileobj=io.BytesIO(bundle), mode="r:gz") as archive:
        names = set(archive.getnames())
    assert {"runtime/cloud/agent_daemon.py", "runtime/cloud/__init__.py", "runtime/channels/email_relay.py", "runtime/channels/__init__.py"} <= names
    assert deploy_lib.remote_dir_expr("~/opa-cloud") == '"$HOME"/opa-cloud'
    assert deploy_lib.remote_dir_expr("/opt/opa cloud") == "'/opt/opa cloud'"


def test_deploy_worker_uploads_bundle_config_and_starts_daemon(monkeypatch):
    calls = []

    def fake_run(config, command, timeout=45, state_dir=None, stdin_bytes=None):
        calls.append({"command": command, "stdin": stdin_bytes, "timeout": timeout})
        if "OPA_BUNDLE_OK" in command:
            return _cp(command, out=b"OPA_BUNDLE_OK\n")
        if "OPA_CONFIG_OK" in command:
            return _cp(command, out=b"OPA_CONFIG_OK\n")
        if "OPA_EXTRACT_OK" in command:
            return _cp(command, out=b"OPA_EXTRACT_OK\n")
        if "OPA_WORKER_STARTED" in command:
            return _cp(command, out=b"OPA_WORKER_STARTED\nPID=4321\n")
        if "cat worker.status.json" in command:
            return _cp(command, out='{"pid":4321,"email_configured":true,"message":"云端 OPA 已上线"}'.encode())
        raise AssertionError(command)

    monkeypatch.setattr(deploy_lib.cloud_lib, "run_ssh", fake_run)
    config = {"host": "s1.serv00.com", "port": 22, "username": "alice", "password": "pw", "remote_dir": "~/opa-cloud", "has_python": True}
    worker_config = {"email": {"address": "me@qq.com", "auth_code": "secret-code"}, "model": {"endpoint": "https://api.deepseek.com", "api_key": "sk-test", "model": "deepseek-chat"}, "workspace": "workspace"}
    result = deploy_lib.deploy_worker(config, worker_config, Path("/tmp/opa-deploy-test"))
    assert result["deployed"] is True and result["worker_running"] is True and result["worker_pid"] == "4321"
    assert result["email_configured"] is True

    bundle_calls = [c for c in calls if c["stdin"] and c["stdin"].startswith(b"\x1f\x8b")]
    assert len(bundle_calls) == 1
    config_calls = [c for c in calls if c["stdin"] and b"auth_code" in c["stdin"]]
    assert len(config_calls) == 1
    uploaded = json.loads(config_calls[0]["stdin"].decode("utf-8"))
    assert uploaded["email"]["auth_code"] == "secret-code" and uploaded["model"]["api_key"] == "sk-test"
    assert "umask 077" in config_calls[0]["command"] and "chmod 600" in config_calls[0]["command"]
    assert all("'~/opa-cloud'" not in c["command"] for c in calls)
    assert any("$HOME" in c["command"] for c in calls)
    start = next(c["command"] for c in calls if "nohup python3 runtime/cloud/agent_daemon.py --config config.json" in c["command"])
    assert "worker.pid" in start and "worker.status.json" in start


def test_deploy_requires_python_and_reports_start_failure(monkeypatch):
    config = {"host": "s1.serv00.com", "port": 22, "username": "alice", "password": "pw", "remote_dir": "~/opa-cloud", "has_python": False}
    with pytest.raises(deploy_lib.cloud_lib.CloudSSHError) as exc:
        deploy_lib.deploy_worker(config, {"email": None, "model": None})
    assert "python3" in str(exc.value)

    config["has_python"] = True

    def fake_run(cmd_config, command, timeout=45, state_dir=None, stdin_bytes=None):
        if "OPA_BUNDLE_OK" in command:
            return _cp(command, out=b"OPA_BUNDLE_OK\n")
        if "OPA_CONFIG_OK" in command:
            return _cp(command, out=b"OPA_CONFIG_OK\n")
        if "OPA_EXTRACT_OK" in command:
            return _cp(command, out=b"OPA_EXTRACT_OK\n")
        return _cp(command, out=b"OPA_WORKER_FAILED\nTraceback: boom\n")

    monkeypatch.setattr(deploy_lib.cloud_lib, "run_ssh", fake_run)
    with pytest.raises(deploy_lib.cloud_lib.CloudSSHError) as exc:
        deploy_lib.deploy_worker(config, {"email": None, "model": None})
    assert "启动失败" in str(exc.value) and "boom" in str(exc.value)


def test_cloud_connect_auto_deploys_with_email_and_online_model(tmp_path, monkeypatch):
    monkeypatch.setattr("apps.server.opaa.main.ROOT", tmp_path)
    monkeypatch.setattr("apps.server.opaa.main.DB_PATH", tmp_path / "state" / "opaa.db")
    monkeypatch.setattr("apps.server.opaa.main.WORKSPACE_ROOT", tmp_path / "workspaces")
    monkeypatch.setattr("apps.server.opaa.main.SKILLS_ROOT", tmp_path / "skills")
    monkeypatch.setattr("apps.server.opaa.main.cloud_lib.probe", lambda config, state_dir=None: {"hostname": "s1.serv00.com", "os": "FreeBSD", "home": "/home/a", "has_python": True, "has_docker": False, "dir_ok": True})
    deployed = []

    def fake_deploy(config, worker_config, state_dir=None):
        deployed.append(worker_config)
        return {"deployed": True, "worker_running": True, "worker_pid": "777", "deployed_at": "2027-01-01T00:00:00+00:00", "message": "云端 OPA 已自动部署并启动"}

    monkeypatch.setattr("apps.server.opaa.main.cloud_deploy_lib.deploy_worker", fake_deploy)
    monkeypatch.setattr("apps.server.opaa.main.cloud_deploy_lib.stop_worker", lambda *a, **k: True)
    monkeypatch.setattr("runtime.channels.email_relay.test_connection", lambda cfg: {"ok": True, "unseen": 0, "checked_at": "2027-01-01T00:00:00+00:00"})
    with TestClient(app) as client:
        # 本地模型不应被同步到云端
        client.post("/api/providers", json={"preset_id": "custom", "endpoint": "http://127.0.0.1:11434/v1", "api_key": "x", "model": "qwen3:0.6b", "capabilities": ["chat"]})
        client.post("/api/providers", json={"preset_id": "deepseek", "endpoint": "https://api.deepseek.com", "api_key": "k-cloud", "model": "deepseek-chat", "capabilities": ["chat", "tool_calls"]})
        connected = client.post("/api/email/connect", json={"address": "me@qq.com", "auth_code": "mail-code", "enabled": False})
        assert connected.status_code == 200, connected.text
        assert deployed == []  # 云电脑还没绑定
        res = client.post("/api/cloud/connect", json={"host": "s1.serv00.com", "username": "alice", "password": "pw"})
        assert res.status_code == 200, res.text
        assert res.json()["deploy"]["deployed"] is True
        assert len(deployed) == 1
        worker = deployed[0]
        assert worker["email"]["address"] == "me@qq.com" and worker["email"]["imap_host"] == "imap.qq.com"
        assert worker["model"]["endpoint"] == "https://api.deepseek.com" and worker["model"]["api_key"] == "k-cloud"
        # 清掉全局 providers，避免污染后续测试
        client.delete("/api/providers/" + client.get("/api/providers").json()[0]["provider_id"])
        client.delete("/api/providers/" + client.get("/api/providers").json()[0]["provider_id"])


@pytest.mark.skipif(not shutil.which("python3"), reason="需要本机 python3 模拟远程服务器")
def test_real_deploy_commands_and_daemon_start_stop_in_local_shell(tmp_path, monkeypatch):
    """用本地 shell + 临时 HOME 模拟云服务器，真实执行部署、启动、状态检查、停止。"""
    home = tmp_path / "remote-home"
    home.mkdir()
    seen_commands = []

    def local_ssh(config, command, timeout=45, state_dir=None, stdin_bytes=None):
        seen_commands.append(command)
        env = os.environ.copy()
        env["HOME"] = str(home)
        return subprocess.run(
            ["/bin/sh", "-c", command],
            input=stdin_bytes,
            capture_output=True,
            timeout=timeout,
            env=env,
        )

    monkeypatch.setattr(deploy_lib.cloud_lib, "run_ssh", local_ssh)
    config = {"host": "local-sim", "port": 22, "username": "alice", "password": "pw", "remote_dir": "~/opa-cloud", "has_python": True}
    pid = None
    try:
        result = deploy_lib.deploy_worker(config, {"email": None, "model": None, "workspace": "workspace"}, tmp_path / "state")
        assert result["deployed"] is True and result["worker_running"] is True
        pid = int(result["worker_pid"])
        root = home / "opa-cloud"
        assert (root / "runtime/cloud/agent_daemon.py").is_file()
        assert (root / "runtime/channels/email_relay.py").is_file()
        assert oct((root / "config.json").stat().st_mode & 0o777) == "0o600"
        assert not (home / "~").exists(), "~/opa-cloud 必须展开到 $HOME，不能生成字面量 ~ 目录"

        fetched = deploy_lib.fetch_worker_status(config, tmp_path / "state")
        assert fetched["ok"] is True and fetched["worker_running"] is True
        assert fetched["status"].get("worker_online") is True
        assert "等待" in fetched["status"].get("message", "")
        os.kill(pid, 0)

        assert deploy_lib.stop_worker(config, tmp_path / "state") is True
        deadline = time.time() + 3
        alive = True
        while time.time() < deadline:
            try:
                os.kill(pid, 0)
                time.sleep(0.1)
            except ProcessLookupError:
                alive = False
                break
        assert alive is False
        pid = None
    finally:
        if pid:
            try:
                os.kill(pid, 9)
            except ProcessLookupError:
                pass
