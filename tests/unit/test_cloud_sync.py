import asyncio
import json
import os
import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from apps.server.opaa import main
from runtime.cloud import tasks
from runtime.nodes import cloud_sync


def local_remote(home: Path):
    def run(config, command, timeout=45, state_dir=None, stdin_bytes=None):
        env = os.environ.copy()
        env["HOME"] = str(home)
        return subprocess.run(["/bin/sh", "-c", command], input=stdin_bytes, capture_output=True, timeout=timeout, env=env)
    return run


def test_real_local_shell_sync_claim_result_and_ack(tmp_path, monkeypatch):
    home = tmp_path / "home"
    root = home / "opa-cloud"
    root.mkdir(parents=True)
    monkeypatch.setattr(cloud_sync.cloud_lib, "run_ssh", local_remote(home))
    config = {"host": "local-sim", "port": 22, "username": "a", "password": "p", "remote_dir": "~/opa-cloud"}
    task, _ = tasks.enqueue(root, {"message_id": "<sync@example>", "uid": "1", "from_addr": "phone@qq.com", "subject": "OPA 同步", "instruction": "同步任务", "body": "同步任务"})

    snapshot = cloud_sync.sync_round(config, {"online": True, "accepting_tasks": True, "at": tasks.now()}, {"memories": [{"content": "记忆"}], "history": []}, tmp_path / "state")
    assert [item["task_id"] for item in snapshot["pending"]] == [task["task_id"]]
    assert json.loads((root / "state/local_heartbeat.json").read_text())["accepting_tasks"] is True
    assert json.loads((root / "state/shared_context.json").read_text())["memories"][0]["content"] == "记忆"

    claimed = cloud_sync.claim_remote_task(config, task, tmp_path / "state")
    assert claimed and claimed["owner"] == "local"
    assert tasks.claim_next(root, "cloud") is None
    result = cloud_sync.finish_local_task(config, claimed, "本地完成", ok=True, agent_id="agent-1", error="", state_dir=tmp_path / "state")
    assert result["local_saved"] is True and result["executor"] == "local"
    assert tasks.list_tasks(root, "running") == []
    tasks.mark_notified(root, task["task_id"])
    snapshot = cloud_sync.sync_round(config, {"online": True, "accepting_tasks": True, "at": tasks.now()}, {}, tmp_path / "state")
    assert snapshot["results"][0]["response"] == "本地完成"
    cloud_sync.acknowledge_result(config, task["task_id"], tmp_path / "state")
    assert tasks.list_tasks(root, "results") == []


def test_cloud_result_mirrors_into_same_agent_only_once(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "ROOT", tmp_path)
    monkeypatch.setattr(main, "DB_PATH", tmp_path / "state/opaa.db")
    monkeypatch.setattr(main, "WORKSPACE_ROOT", tmp_path / "workspaces")
    monkeypatch.setattr(main, "SKILLS_ROOT", tmp_path / "skills")
    with TestClient(main.app) as client:
        agent = client.post("/api/agents", json={"name": "个人 Agent"}).json()
        result = {
            "task_id": "a" * 24, "source": "email", "instruction": "云端问题", "response": "云端答案",
            "status": "done", "executor": "cloud", "created_at": main.now(), "updated_at": main.now(),
            "notified": True, "local_saved": False,
        }
        assert main.mirror_cloud_result(result) is True
        assert main.mirror_cloud_result(result) is False
        rows = client.get(f"/api/agents/{agent['id']}/messages").json()
        assert [(row["role"], row["content"]) for row in rows[-2:]] == [("user", "云端问题"), ("assistant", "云端答案")]
        listed = client.get("/api/cloud/tasks").json()["tasks"]
        assert listed[0]["mirrored"] is True and listed[0]["owner"] == "cloud"


def test_local_loop_claims_and_finishes_pending_cloud_task(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "ROOT", tmp_path)
    monkeypatch.setattr(main, "DB_PATH", tmp_path / "state/opaa.db")
    monkeypatch.setattr(main, "WORKSPACE_ROOT", tmp_path / "workspaces")
    monkeypatch.setattr(main, "SKILLS_ROOT", tmp_path / "skills")
    with TestClient(main.app) as client:
        agent = client.post("/api/agents", json={"name": "接力 Agent"}).json()
        monkeypatch.setattr(main, "remote_execution_target", lambda: (agent["id"], "provider-1"))
        task = {"task_id": "b" * 24, "source": "email", "instruction": "接管任务", "status": "pending", "created_at": main.now(), "updated_at": main.now()}
        monkeypatch.setattr(main.cloud_sync_lib, "sync_round", lambda *a: {"pending": [task], "results": []})
        monkeypatch.setattr(main.cloud_sync_lib, "claim_remote_task", lambda *a: {**task, "status": "running", "owner": "local"})
        monkeypatch.setattr(main, "execute_shared_task_locally", lambda current: asyncio.sleep(0, result=(True, "本地接力完成", agent["id"], "provider-1")))
        def finish(config, current, response, **kwargs):
            return {**current, "status": "done", "owner": "local", "executor": "local", "response": response, "agent_id": agent["id"], "local_saved": True, "updated_at": main.now()}
        monkeypatch.setattr(main.cloud_sync_lib, "finish_local_task", finish)
        config = {"host": "s1.example.com", "username": "a", "password": "p", "connected": True, "deploy": {"deployed": True}}
        main.cloud_lib.save_config(main.cloud_config_path(), config)
        result = asyncio.run(main.run_cloud_sync_once(manual=True))
        assert result["completed_local"] == 1
        saved = client.get("/api/cloud/tasks").json()["tasks"][0]
        assert saved["status"] == "done" and saved["response"] == "本地接力完成" and saved["owner"] == "local"
