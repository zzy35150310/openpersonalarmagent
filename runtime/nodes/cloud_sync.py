"""本地与云端之间的轻量接力同步：一次 SSH 交换心跳、记忆、收件箱和结果。"""

from __future__ import annotations

import io
import json
import tarfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from runtime.nodes import ssh_cloud as cloud_lib

MAX_SYNC_ARCHIVE_BYTES = 20 * 1024 * 1024
MAX_TASK_FILE_BYTES = 12 * 1024 * 1024
LEASE_SECONDS = 300


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _directory(config: dict[str, Any]) -> str:
    from runtime.nodes.cloud_deploy import remote_dir_expr
    return remote_dir_expr(config.get("remote_dir"))


def _upload_archive(heartbeat: dict[str, Any], shared_context: dict[str, Any]) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for name, payload in (("local_heartbeat.json", heartbeat), ("shared_context.json", shared_context)):
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = 0o600
            info.mtime = int(time.time())
            archive.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def _read_task_archive(data: bytes) -> dict[str, list[dict[str, Any]]]:
    result: dict[str, list[dict[str, Any]]] = {"pending": [], "results": []}
    if not data:
        return result
    if len(data) > MAX_SYNC_ARCHIVE_BYTES:
        raise cloud_lib.CloudSSHError("云端接力同步包过大，请先在服务器清理已完成任务")
    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
            for member in archive.getmembers():
                if not member.isfile() or member.size > MAX_TASK_FILE_BYTES:
                    continue
                normalized = member.name.removeprefix("./")
                parts = normalized.split("/")
                if len(parts) != 2 or parts[0] not in {"inbox", "results"} or not parts[1].endswith(".json"):
                    continue
                basename = parts[1][:-5]
                if len(basename) != 24 or any(ch not in "0123456789abcdef" for ch in basename):
                    continue  # 跳过 macOS tar 的 ._ AppleDouble 元数据文件
                stream = archive.extractfile(member)
                if not stream:
                    continue
                payload = json.loads(stream.read().decode("utf-8"))
                if not isinstance(payload, dict):
                    continue
                if parts[0] == "inbox":
                    result["pending"].append(payload)
                else:
                    result["results"].append(payload)
    except (tarfile.TarError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise cloud_lib.CloudSSHError("云端接力数据格式不完整，将在下次同步重试") from exc
    result["pending"].sort(key=lambda item: str(item.get("created_at") or ""))
    result["results"].sort(key=lambda item: str(item.get("created_at") or ""))
    return result


def sync_round(config: dict[str, Any], heartbeat: dict[str, Any], shared_context: dict[str, Any], state_dir: Path) -> dict[str, list[dict[str, Any]]]:
    """上传本地在线状态与共享上下文，同时下载待办和结果；不把云端缓存当心跳。"""
    directory = _directory(config)
    command = (
        f"cd {directory} && mkdir -p state tasks/inbox tasks/running tasks/results && "
        "rm -rf .sync-in && mkdir .sync-in && tar -xzf - -C .sync-in && "
        "mv .sync-in/local_heartbeat.json state/local_heartbeat.json && "
        "mv .sync-in/shared_context.json state/shared_context.json && rm -rf .sync-in && "
        "COPYFILE_DISABLE=1 tar -czf - -C tasks inbox results"
    )
    proc = cloud_lib.run_ssh(config, command, timeout=45, state_dir=state_dir, stdin_bytes=_upload_archive(heartbeat, shared_context))
    if proc.returncode != 0:
        detail = proc.stderr.decode("utf-8", "replace").strip()[-240:]
        raise cloud_lib.CloudSSHError("接力同步失败：" + (detail or f"远程命令退出码 {proc.returncode}"))
    return _read_task_archive(proc.stdout)


def write_remote_json(config: dict[str, Any], relative_path: str, payload: dict[str, Any], state_dir: Path) -> None:
    if relative_path.startswith(("/", "../")) or ".." in Path(relative_path).parts:
        raise cloud_lib.CloudSSHError("云端接力路径不安全")
    data = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
    directory = _directory(config)
    proc = cloud_lib.run_ssh(
        config,
        f"cd {directory} && umask 077 && cat > {relative_path}.tmp && chmod 600 {relative_path}.tmp && mv {relative_path}.tmp {relative_path} && echo OPA_TASK_WRITE_OK",
        timeout=45,
        state_dir=state_dir,
        stdin_bytes=data,
    )
    if proc.returncode != 0 or b"OPA_TASK_WRITE_OK" not in proc.stdout:
        detail = proc.stderr.decode("utf-8", "replace").strip()[-240:]
        raise cloud_lib.CloudSSHError("写入云端接力任务失败：" + detail)


def claim_remote_task(config: dict[str, Any], task: dict[str, Any], state_dir: Path) -> dict[str, Any] | None:
    """用远程原子 mv 与云端争抢同一文件；只有一个执行者能成功。"""
    task_id = str(task.get("task_id") or "")
    if len(task_id) != 24 or any(ch not in "0123456789abcdef" for ch in task_id):
        raise cloud_lib.CloudSSHError("云端任务编号格式不正确")
    directory = _directory(config)
    command = (
        f"cd {directory} && mkdir -p tasks/inbox tasks/running tasks/results && "
        f"if [ -f tasks/inbox/{task_id}.json ] && [ ! -f tasks/running/{task_id}.json ] && [ ! -f tasks/results/{task_id}.json ]; then "
        f"mv tasks/inbox/{task_id}.json tasks/running/{task_id}.json && echo OPA_TASK_CLAIMED; fi"
    )
    proc = cloud_lib.run_ssh(config, command, timeout=30, state_dir=state_dir)
    if b"OPA_TASK_CLAIMED" not in proc.stdout:
        return None
    claimed = dict(task)
    claimed.update({
        "status": "running",
        "owner": "local",
        "updated_at": _now(),
        "lease_until": datetime.fromtimestamp(time.time() + LEASE_SECONDS, timezone.utc).isoformat(),
    })
    write_remote_json(config, f"tasks/running/{task_id}.json", claimed, state_dir)
    return claimed


def finish_local_task(config: dict[str, Any], task: dict[str, Any], response: str, *, ok: bool, agent_id: str, error: str, state_dir: Path) -> dict[str, Any]:
    task_id = str(task["task_id"])
    completed_at = _now()
    result = {
        **{key: value for key, value in task.items() if key not in {"item", "lease_until"}},
        "status": "done" if ok else "failed",
        "owner": "local",
        "executor": "local",
        "agent_id": agent_id,
        "response": str(response or "")[:24000],
        "error": str(error or "")[:1000],
        "updated_at": completed_at,
        "completed_at": completed_at,
        "notified": False,
        "local_saved": True,
    }
    write_remote_json(config, f"tasks/results/{task_id}.json", result, state_dir)
    directory = _directory(config)
    cloud_lib.run_ssh(config, f"cd {directory} && rm -f tasks/running/{task_id}.json", timeout=30, state_dir=state_dir)
    return result


def acknowledge_result(config: dict[str, Any], task_id: str, state_dir: Path) -> None:
    """只有本地已落库且手机通知已完成后才删除服务器结果。"""
    if len(task_id) != 24 or any(ch not in "0123456789abcdef" for ch in task_id):
        return
    directory = _directory(config)
    cloud_lib.run_ssh(config, f"cd {directory} && rm -f tasks/results/{task_id}.json", timeout=30, state_dir=state_dir)
