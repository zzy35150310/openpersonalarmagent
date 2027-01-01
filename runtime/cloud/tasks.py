"""OPA 云端统一任务收件箱：原子认领、执行租约、故障恢复与结果回传。

只使用同一云服务器文件系统里的原子 rename，本地通过 SSH 执行等价 mv。
任务从 inbox 到 running 再到 results；任何时刻只有一个执行者持有任务。
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

TASK_ID_RE = re.compile(r"^[a-f0-9]{24}$")
DEFAULT_LEASE_SECONDS = 300
LOCAL_HEARTBEAT_TTL = 75


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def parse_time(value: Any) -> float:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except (ValueError, TypeError):
        return 0.0


def atomic_write(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + f".{os.getpid()}.tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        temporary.chmod(0o600)
    except OSError:
        pass
    os.replace(temporary, path)


def read_json(path: Path) -> dict[str, Any] | None:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def task_id_for(item: dict[str, Any]) -> str:
    identity = str(item.get("message_id") or "").strip()
    if not identity:
        identity = "|".join(str(item.get(key) or "") for key in ("uid", "from_addr", "subject", "instruction", "body"))
    return hashlib.sha256(identity.encode("utf-8", "replace")).hexdigest()[:24]


def encode_attachments(item: dict[str, Any]) -> list[dict[str, Any]]:
    attachments: list[dict[str, Any]] = []
    for attachment in item.get("attachments") or []:
        data = attachment.get("data") or b""
        if not isinstance(data, bytes):
            data = bytes(data)
        attachments.append({
            "filename": str(attachment.get("filename") or "附件.bin"),
            "content_type": str(attachment.get("content_type") or "application/octet-stream"),
            "data_base64": base64.b64encode(data).decode("ascii"),
        })
    return attachments


def decode_task_item(task: dict[str, Any]) -> dict[str, Any]:
    item = dict(task.get("item") or {})
    attachments: list[dict[str, Any]] = []
    for attachment in item.get("attachments") or []:
        try:
            data = base64.b64decode(str(attachment.get("data_base64") or ""), validate=True)
        except (ValueError, TypeError):
            data = b""
        attachments.append({**attachment, "data": data})
    item["attachments"] = attachments
    return item


def task_path(base_dir: Path, bucket: str, task_id: str) -> Path:
    if bucket not in {"inbox", "running", "results"} or not TASK_ID_RE.fullmatch(task_id):
        raise ValueError("非法任务标识")
    return base_dir / "tasks" / bucket / f"{task_id}.json"


def find_task(base_dir: Path, task_id: str) -> dict[str, Any] | None:
    for bucket in ("results", "running", "inbox"):
        task = read_json(task_path(base_dir, bucket, task_id))
        if task:
            return task
    return None


def enqueue(base_dir: Path, item: dict[str, Any], source: str = "email") -> tuple[dict[str, Any], bool]:
    """按 Message-ID 去重；已存在任务返回 created=False，不会重复执行。"""
    task_id = task_id_for(item)
    existing = find_task(base_dir, task_id)
    if existing:
        return existing, False
    created_at = now()
    task = {
        "task_id": task_id,
        "source": source,
        "status": "pending",
        "owner": "",
        "created_at": created_at,
        "updated_at": created_at,
        "lease_until": "",
        "recovery_count": 0,
        "reply_to": str(item.get("from_addr") or ""),
        "subject": str(item.get("subject") or "OPA 指令"),
        "instruction": str(item.get("instruction") or item.get("body") or "")[:16000],
        "item": {
            "message_id": item.get("message_id") or "",
            "from_addr": item.get("from_addr") or "",
            "subject": item.get("subject") or "OPA 指令",
            "instruction": item.get("instruction") or item.get("body") or "",
            "body": item.get("body") or "",
            "attachments": encode_attachments(item),
        },
    }
    atomic_write(task_path(base_dir, "inbox", task_id), task)
    return task, True


def list_tasks(base_dir: Path, bucket: str, limit: int = 50) -> list[dict[str, Any]]:
    directory = base_dir / "tasks" / bucket
    try:
        paths = sorted(directory.glob("*.json"), key=lambda path: path.stat().st_mtime, reverse=True)[:limit]
    except OSError:
        return []
    result: list[dict[str, Any]] = []
    for path in paths:
        task = read_json(path)
        if task and TASK_ID_RE.fullmatch(str(task.get("task_id") or "")):
            result.append(task)
    return result


def local_is_online(base_dir: Path) -> bool:
    """只有近期心跳明确声明可接任务时，云端才把执行权留给本地。"""
    heartbeat = read_json(base_dir / "state" / "local_heartbeat.json") or {}
    if not heartbeat.get("online") or not heartbeat.get("accepting_tasks"):
        return False
    at = parse_time(heartbeat.get("at"))
    return at > 0 and 0 <= time.time() - at <= LOCAL_HEARTBEAT_TTL


def recover_stale(base_dir: Path) -> int:
    """租约到期后把任务放回收件箱；本地仍在线时不抢回本地任务。"""
    recovered = 0
    online = local_is_online(base_dir)
    for task in list_tasks(base_dir, "running"):
        owner = str(task.get("owner") or "")
        if owner == "local" and online:
            continue
        lease = parse_time(task.get("lease_until"))
        task_id = str(task["task_id"])
        running_path = task_path(base_dir, "running", task_id)
        if task_path(base_dir, "results", task_id).is_file():
            running_path.unlink(missing_ok=True)
            continue
        if not lease:
            try:
                lease = running_path.stat().st_mtime + DEFAULT_LEASE_SECONDS
            except OSError:
                continue
        if lease > time.time():
            continue
        task.update({
            "status": "pending",
            "owner": "",
            "lease_until": "",
            "updated_at": now(),
            "recovery_count": int(task.get("recovery_count") or 0) + 1,
            "last_recovery_reason": "执行者离线或租约到期",
        })
        try:
            # 先写回 inbox，再删除 running；崩溃时最多留下可去重的同 ID 副本。
            atomic_write(task_path(base_dir, "inbox", task_id), task)
            running_path.unlink(missing_ok=True)
            recovered += 1
        except OSError:
            continue
    return recovered


def claim_task(base_dir: Path, task_id: str, owner: str, lease_seconds: int = DEFAULT_LEASE_SECONDS) -> dict[str, Any] | None:
    inbox = task_path(base_dir, "inbox", task_id)
    running = task_path(base_dir, "running", task_id)
    if task_path(base_dir, "results", task_id).is_file():
        inbox.unlink(missing_ok=True)
        return None
    task = read_json(inbox)
    if not task:
        return None
    running.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.replace(inbox, running)
    except OSError:
        return None
    claimed = dict(task)
    claimed.update({
        "status": "running",
        "owner": owner,
        "updated_at": now(),
        "lease_until": datetime.fromtimestamp(time.time() + lease_seconds, timezone.utc).isoformat(),
    })
    atomic_write(running, claimed)
    return claimed


def claim_next(base_dir: Path, owner: str = "cloud") -> dict[str, Any] | None:
    if owner == "cloud" and local_is_online(base_dir):
        return None
    for task in reversed(list_tasks(base_dir, "inbox")):
        claimed = claim_task(base_dir, str(task["task_id"]), owner)
        if claimed:
            return claimed
    return None


def complete(base_dir: Path, task: dict[str, Any], response: str, *, ok: bool, owner: str, error: str = "", local_saved: bool = False) -> dict[str, Any]:
    task_id = str(task["task_id"])
    completed_at = now()
    result = {
        **{key: value for key, value in task.items() if key not in {"item", "lease_until"}},
        "status": "done" if ok else "failed",
        "owner": owner,
        "executor": owner,
        "response": str(response or "")[:24000],
        "error": str(error or "")[:1000],
        "updated_at": completed_at,
        "completed_at": completed_at,
        "notified": False,
        "local_saved": bool(local_saved),
    }
    atomic_write(task_path(base_dir, "results", task_id), result)
    try:
        task_path(base_dir, "running", task_id).unlink(missing_ok=True)
    except OSError:
        pass
    return result


def mark_notified(base_dir: Path, task_id: str, notified: bool = True) -> dict[str, Any] | None:
    path = task_path(base_dir, "results", task_id)
    result = read_json(path)
    if not result:
        return None
    result["notified"] = bool(notified)
    result["notified_at"] = now() if notified else ""
    atomic_write(path, result)
    return result
