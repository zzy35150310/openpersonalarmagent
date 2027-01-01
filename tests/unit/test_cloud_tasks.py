import base64
import json
from datetime import datetime, timedelta, timezone

from runtime.cloud import agent_daemon as daemon
from runtime.cloud import tasks


def message(text="检查任务", message_id="<m1@example.com>"):
    return {
        "message_id": message_id,
        "uid": "1",
        "from_addr": "phone@qq.com",
        "subject": "OPA " + text,
        "instruction": text,
        "body": text,
        "attachments": [{"filename": "a.txt", "content_type": "text/plain", "data": b"hello"}],
    }


def heartbeat(base_dir, accepting=True, age=0):
    tasks.atomic_write(base_dir / "state" / "local_heartbeat.json", {
        "online": True,
        "accepting_tasks": accepting,
        "at": datetime.fromtimestamp(datetime.now().timestamp() - age, timezone.utc).isoformat(),
    })


def test_task_inbox_deduplicates_and_roundtrips_attachments(tmp_path):
    task, created = tasks.enqueue(tmp_path, message())
    assert created is True and len(task["task_id"]) == 24
    again, created_again = tasks.enqueue(tmp_path, message())
    assert created_again is False and again["task_id"] == task["task_id"]
    assert tasks.find_task(tmp_path, task["task_id"])["status"] == "pending"
    item = tasks.decode_task_item(task)
    assert item["attachments"][0]["data"] == b"hello"
    assert base64.b64decode(item["attachments"][0]["data_base64"]) == b"hello"


def test_atomic_claim_has_only_one_owner_and_completes_once(tmp_path):
    task, _ = tasks.enqueue(tmp_path, message())
    claimed = tasks.claim_task(tmp_path, task["task_id"], "cloud")
    assert claimed and claimed["owner"] == "cloud" and claimed["status"] == "running"
    assert tasks.claim_task(tmp_path, task["task_id"], "local") is None
    result = tasks.complete(tmp_path, claimed, "已完成", ok=True, owner="cloud")
    assert result["status"] == "done" and result["notified"] is False
    assert tasks.find_task(tmp_path, task["task_id"])["status"] == "done"
    assert tasks.list_tasks(tmp_path, "inbox") == [] and tasks.list_tasks(tmp_path, "running") == []
    assert tasks.mark_notified(tmp_path, task["task_id"])["notified"] is True


def test_local_heartbeat_holds_execution_and_stale_lease_recovers(tmp_path):
    task, _ = tasks.enqueue(tmp_path, message())
    heartbeat(tmp_path)
    assert tasks.local_is_online(tmp_path) is True
    assert tasks.claim_next(tmp_path, "cloud") is None
    claimed = tasks.claim_task(tmp_path, task["task_id"], "local")
    claimed["lease_until"] = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()
    tasks.atomic_write(tasks.task_path(tmp_path, "running", task["task_id"]), claimed)
    assert tasks.recover_stale(tmp_path) == 0, "本地仍在线时不能抢回任务"
    heartbeat(tmp_path, age=100)
    assert tasks.local_is_online(tmp_path) is False
    assert tasks.recover_stale(tmp_path) == 1
    recovered = tasks.find_task(tmp_path, task["task_id"])
    assert recovered["status"] == "pending" and recovered["recovery_count"] == 1
    assert tasks.claim_next(tmp_path, "cloud")["owner"] == "cloud"


def test_local_not_accepting_tasks_lets_cloud_work(tmp_path):
    tasks.enqueue(tmp_path, message())
    heartbeat(tmp_path, accepting=False)
    assert tasks.local_is_online(tmp_path) is False
    assert tasks.claim_next(tmp_path, "cloud") is not None


def test_cloud_waits_for_local_then_processes_and_replies(tmp_path, monkeypatch):
    config_path = tmp_path / "config.json"
    config_path.write_text(json.dumps({
        "email": {"address": "me@qq.com", "auth_code": "code", "enabled": True},
        "model": {"endpoint": "https://api.example/v1", "model": "m"},
        "workspace": "workspace",
    }), encoding="utf-8")
    monkeypatch.setattr(daemon.email_relay, "fetch_pending", lambda *a, **k: [message()])
    calls = []
    sent = []
    monkeypatch.setattr(daemon, "call_model", lambda *a, **k: calls.append(1) or {"content": "云端完成"})
    monkeypatch.setattr(daemon.email_relay, "send_email", lambda *a, **k: sent.append(a) or {"ok": True})

    heartbeat(tmp_path)
    status = {}
    assert daemon.process_pending(config_path, status) == 0
    assert calls == [] and sent == [] and status["pending_tasks"] == 1
    assert "本地接管" in status["message"]

    heartbeat(tmp_path, age=100)
    assert daemon.process_pending(config_path, status) == 1
    assert calls == [1] and len(sent) == 1
    result = tasks.list_tasks(tmp_path, "results")[0]
    assert result["executor"] == "cloud" and result["notified"] is True
    assert status["processed_total"] == 1 and status["pending_tasks"] == 0


def test_shared_memory_and_history_are_merged_without_duplicate_turn(tmp_path):
    tasks.atomic_write(tmp_path / "state" / "shared_context.json", {
        "memories": [{"content": "项目叫 OPA"}],
        "history": [{"role": "user", "content": "旧问题"}, {"role": "assistant", "content": "旧回答"}],
    })
    daemon.record_interaction(tmp_path, "旧问题", "旧回答")
    daemon.record_interaction(tmp_path, "新问题", "新回答")
    history = daemon.merged_history(tmp_path)
    assert history[-2:] == [{"role": "user", "content": "新问题"}, {"role": "assistant", "content": "新回答"}]
    assert history.count({"role": "user", "content": "旧问题"}) == 1
