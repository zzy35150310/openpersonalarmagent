"""把 OPA 云端守护进程（纯标准库）自动部署到 SSH 云服务器。

适用于 Serv00 这类只有 SSH、没有 Docker、不能安装复杂依赖的免费虚拟主机：
只需要服务器上有 python3 和 tar 即可。部署后云端常驻运行，本地电脑关机时
仍能通过邮箱接收手机指令并回信。
"""

from __future__ import annotations

import io
import json
import shlex
import sys
import tarfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from runtime.nodes import ssh_cloud as cloud_lib

REPO_ROOT = Path(__file__).resolve().parents[2]
BUNDLE_FILES = (
    "runtime/channels/__init__.py",
    "runtime/channels/email_relay.py",
    "runtime/cloud/__init__.py",
    "runtime/cloud/agent_daemon.py",
    "runtime/cloud/supervisor.py",
    "runtime/cloud/tasks.py",
)


def _bundle_source(relative: str) -> Path:
    """找到要上传到云端的源文件；兼容源码运行、Windows 便携包和 PyInstaller 打包的 macOS App。"""
    candidates: list[Path] = []
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        candidates.append(Path(getattr(sys, "_MEIPASS")) / relative)
    candidates.append(Path(__file__).resolve().parents[2] / relative)
    candidates.append(Path.cwd() / relative)
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise cloud_lib.CloudSSHError(f"云端部署缺少文件：{relative}")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def remote_dir_expr(remote_dir: str | None) -> str:
    path = str(remote_dir or "~/opa-cloud").strip() or "~/opa-cloud"
    if path == "~":
        return '"$HOME"'
    if path.startswith("~/"):
        return '"$HOME"/' + shlex.quote(path[2:])
    return shlex.quote(path)


def build_bundle() -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for relative in BUNDLE_FILES:
            source = _bundle_source(relative)
            info = archive.gettarinfo(str(source), arcname=relative)
            info.uid = 0
            info.gid = 0
            info.uname = ""
            info.gname = ""
            info.mtime = int(datetime.now().timestamp())
            with source.open("rb") as handle:
                archive.addfile(info, handle)
    return buffer.getvalue()


def _decode(proc: Any) -> tuple[str, str]:
    return proc.stdout.decode("utf-8", "replace"), proc.stderr.decode("utf-8", "replace")


def install_keepalive(config: dict[str, Any], state_dir: Path) -> dict[str, Any]:
    """安装 @reboot 与每两分钟一次的单实例自愈；不支持 cron 时明确降级。"""
    directory = remote_dir_expr(config.get("remote_dir"))
    if config.get("manage_crontab") is False:
        return {"auto_restart": True, "boot_recovery": "disabled", "keepalive_installed": False}
    start = f"cd {directory} && rm -f STOP && nohup python3 runtime/cloud/supervisor.py --config config.json >> supervisor.log 2>&1 < /dev/null &"
    command = (
        "if command -v crontab >/dev/null 2>&1; then "
        "(crontab -l 2>/dev/null | grep -v 'OPA-CLOUD-KEEPALIVE'; "
        f"printf '%s\\n' '@reboot {start} # OPA-CLOUD-KEEPALIVE' '*/2 * * * * {start} # OPA-CLOUD-KEEPALIVE') | crontab - "
        "&& echo OPA_KEEPALIVE_OK || echo OPA_KEEPALIVE_FAILED; "
        "else echo OPA_KEEPALIVE_UNAVAILABLE; fi"
    )
    try:
        proc = cloud_lib.run_ssh(config, command, timeout=30, state_dir=state_dir)
        stdout, stderr = _decode(proc)
    except Exception as exc:
        return {"auto_restart": True, "boot_recovery": "unavailable", "keepalive_installed": False, "keepalive_error": str(exc)[:180]}
    installed = "OPA_KEEPALIVE_OK" in stdout
    return {
        "auto_restart": True,
        "boot_recovery": "cron" if installed else "unavailable",
        "keepalive_installed": installed,
        "keepalive_error": "" if installed else (stderr.strip() or stdout.strip())[-180:],
    }


def _status_json(stdout: str, begin: str, end: str) -> dict[str, Any]:
    try:
        section = stdout.split(begin, 1)[1].split(end, 1)[0].strip()
        value = json.loads(section)
        return value if isinstance(value, dict) else {}
    except (IndexError, json.JSONDecodeError):
        return {}


def deploy_worker(config: dict[str, Any], worker_config: dict[str, Any], state_dir: Path | None = None) -> dict[str, Any]:
    """暂存校验后切换版本，启动单实例监督进程并安装服务器自愈任务。"""
    if not config.get("has_python", True):
        raise cloud_lib.CloudSSHError("云服务器上没有找到 python3，无法自动部署云端 OPA")
    state_dir = state_dir or Path.home() / ".config" / "opaa"
    directory = remote_dir_expr(config.get("remote_dir"))
    bundle = build_bundle()

    proc = cloud_lib.run_ssh(
        config,
        f"mkdir -p {directory} && cat > {directory}/opa-cloud-bundle.tar.gz && echo OPA_BUNDLE_OK",
        timeout=60,
        state_dir=state_dir,
        stdin_bytes=bundle,
    )
    stdout, _ = _decode(proc)
    if "OPA_BUNDLE_OK" not in stdout:
        raise cloud_lib.CloudSSHError("上传云端 OPA 程序包失败")

    payload = json.dumps(worker_config, ensure_ascii=False, indent=2).encode("utf-8")
    proc = cloud_lib.run_ssh(
        config,
        f"umask 077 && cat > {directory}/config.json.tmp && chmod 600 {directory}/config.json.tmp && mv {directory}/config.json.tmp {directory}/config.json && echo OPA_CONFIG_OK",
        timeout=45,
        state_dir=state_dir,
        stdin_bytes=payload,
    )
    stdout, _ = _decode(proc)
    if "OPA_CONFIG_OK" not in stdout:
        raise cloud_lib.CloudSSHError("写入云端 OPA 配置失败")

    # 先在独立暂存目录解压、编译，校验通过前不动正在运行的版本。
    proc = cloud_lib.run_ssh(
        config,
        f"cd {directory} && rm -rf .opa-staging && mkdir .opa-staging && tar -xzf opa-cloud-bundle.tar.gz -C .opa-staging && rm -f opa-cloud-bundle.tar.gz && python3 -m py_compile .opa-staging/runtime/cloud/agent_daemon.py .opa-staging/runtime/cloud/supervisor.py .opa-staging/runtime/cloud/tasks.py .opa-staging/runtime/channels/email_relay.py && echo OPA_EXTRACT_OK",
        timeout=60,
        state_dir=state_dir,
    )
    stdout, stderr = _decode(proc)
    if "OPA_EXTRACT_OK" not in stdout:
        detail = (stderr or stdout).strip().splitlines()[-1:] or ["未知错误"]
        raise cloud_lib.CloudSSHError(f"云端解压 OPA 程序失败：{detail[0][:180]}")

    # 保留 state、workspace、persona 和历史；只切换 runtime。监督进程带文件锁，
    # 即使 cron 与手动启动同时发生，也不会重复收邮件或重复执行指令。
    start_script = (
        f"cd {directory} && touch STOP && "
        "for FILE in supervisor.pid worker.pid; do if [ -f \"$FILE\" ]; then PID=$(cat \"$FILE\" 2>/dev/null || true); if [ -n \"$PID\" ]; then kill \"$PID\" 2>/dev/null || true; fi; fi; done; sleep 0.6; "
        "for FILE in supervisor.pid worker.pid; do if [ -f \"$FILE\" ]; then PID=$(cat \"$FILE\" 2>/dev/null || true); if [ -n \"$PID\" ]; then kill -9 \"$PID\" 2>/dev/null || true; fi; fi; done; "
        "rm -f worker.status.json worker.pid supervisor.pid state/supervisor.status.json; "
        "rm -rf .opa-previous-runtime; if [ -d runtime ]; then mv runtime .opa-previous-runtime; fi; "
        "if mv .opa-staging/runtime runtime; then rm -rf .opa-staging; else mv .opa-previous-runtime runtime 2>/dev/null || true; echo OPA_WORKER_FAILED; exit 1; fi; "
        "rm -f STOP; nohup python3 runtime/cloud/supervisor.py --config config.json >> supervisor.log 2>&1 < /dev/null & "
        "echo $! > supervisor.pid; sleep 2; "
        "SPID=$(cat supervisor.pid 2>/dev/null || true); WPID=$(cat worker.pid 2>/dev/null || true); "
        "if [ -n \"$SPID\" ] && kill -0 \"$SPID\" 2>/dev/null && [ -n \"$WPID\" ] && kill -0 \"$WPID\" 2>/dev/null; then echo OPA_WORKER_STARTED; echo PID=$WPID; echo SUPERVISOR_PID=$SPID; rm -rf .opa-previous-runtime; else echo OPA_WORKER_FAILED; tail -n 20 worker.log supervisor.log 2>/dev/null || true; fi"
    )
    proc = cloud_lib.run_ssh(config, start_script, timeout=45, state_dir=state_dir)
    stdout, stderr = _decode(proc)
    if "OPA_WORKER_STARTED" not in stdout:
        tail = "\n".join(line for line in (stdout + "\n" + stderr).splitlines() if line.strip() and "OPA_WORKER_FAILED" not in line)[-500:]
        raise cloud_lib.CloudSSHError(f"云端 OPA 启动失败：{tail or '请检查服务器环境'}")
    pid = ""
    supervisor_pid = ""
    for line in stdout.splitlines():
        if line.startswith("PID="):
            pid = line[4:].strip()
        elif line.startswith("SUPERVISOR_PID="):
            supervisor_pid = line.split("=", 1)[1].strip()

    keepalive = install_keepalive(config, state_dir)
    status = fetch_worker_status(config, state_dir)
    worker_status = status.get("status") or {}
    return {
        "deployed": True,
        "worker_running": bool(status.get("worker_running", pid)),
        "worker_pid": pid or str(worker_status.get("pid") or ""),
        "supervisor_pid": supervisor_pid or str(status.get("supervisor_pid") or ""),
        "deployed_at": _now(),
        "bundle_bytes": len(bundle),
        "email_configured": bool(worker_status.get("email_configured")),
        "worker_message": worker_status.get("message") or "云端 OPA 已部署并启动",
        "last_heartbeat": worker_status.get("last_heartbeat") or "",
        "processed_total": int(worker_status.get("processed_total") or 0),
        "restart_count": int(status.get("restart_count") or 0),
        "supervisor_running": bool(status.get("supervisor_running")),
        **keepalive,
        "message": "云端 OPA 已自动部署，崩溃自动重启" + ("，开机与定时自愈已开启" if keepalive.get("keepalive_installed") else "；服务器未提供 cron，已保留进程级自动重启") + ("，远程邮箱已同步" if worker_status.get("email_configured") else "，连接远程邮箱后会自动同步"),
    }


def fetch_worker_status(config: dict[str, Any], state_dir: Path | None = None) -> dict[str, Any]:
    """实时读取 worker 与 supervisor 心跳，而不是只看本机缓存的部署结果。"""
    state_dir = state_dir or Path.home() / ".config" / "opaa"
    directory = remote_dir_expr(config.get("remote_dir"))
    proc = cloud_lib.run_ssh(
        config,
        f"cd {directory} 2>/dev/null || exit 1; "
        "if [ -f worker.pid ] && kill -0 $(cat worker.pid) 2>/dev/null; then echo WORKER_PID=$(cat worker.pid); else echo WORKER_STOPPED; fi; "
        "if [ -f supervisor.pid ] && kill -0 $(cat supervisor.pid) 2>/dev/null; then echo SUPERVISOR_PID=$(cat supervisor.pid); else echo SUPERVISOR_STOPPED; fi; "
        "echo OPA_WORKER_STATUS_BEGIN; cat worker.status.json 2>/dev/null || true; echo; echo OPA_WORKER_STATUS_END; "
        "echo OPA_SUPERVISOR_STATUS_BEGIN; cat state/supervisor.status.json 2>/dev/null || true; echo; echo OPA_SUPERVISOR_STATUS_END",
        timeout=25,
        state_dir=state_dir,
    )
    stdout, _ = _decode(proc)
    running = "WORKER_PID=" in stdout
    supervisor_running = "SUPERVISOR_PID=" in stdout
    pid = ""
    supervisor_pid = ""
    for line in stdout.splitlines():
        if line.startswith("WORKER_PID="):
            pid = line.split("=", 1)[1].strip()
        elif line.startswith("SUPERVISOR_PID="):
            supervisor_pid = line.split("=", 1)[1].strip()
    status = _status_json(stdout, "OPA_WORKER_STATUS_BEGIN", "OPA_WORKER_STATUS_END")
    supervisor = _status_json(stdout, "OPA_SUPERVISOR_STATUS_BEGIN", "OPA_SUPERVISOR_STATUS_END")
    return {
        "ok": True,
        "worker_running": running,
        "worker_pid": pid,
        "supervisor_running": supervisor_running,
        "supervisor_pid": supervisor_pid,
        "status": status,
        "supervisor": supervisor,
        "last_heartbeat": status.get("last_heartbeat") or supervisor.get("heartbeat_at") or "",
        "processed_total": int(status.get("processed_total") or 0),
        "restart_count": int(supervisor.get("restart_count") or 0),
        "last_error": status.get("last_error") or "",
    }


def stop_worker(config: dict[str, Any], state_dir: Path | None = None) -> bool:
    """停止 worker/supervisor 并移除 cron，自愈任务不会把已解绑进程重新拉起。"""
    try:
        directory = remote_dir_expr(config.get("remote_dir"))
        cron_command = "" if config.get("manage_crontab") is False else "if command -v crontab >/dev/null 2>&1; then (crontab -l 2>/dev/null | grep -v 'OPA-CLOUD-KEEPALIVE') | crontab - 2>/dev/null || true; fi; "
        cloud_lib.run_ssh(
            config,
            f"cd {directory} 2>/dev/null || exit 0; touch STOP; "
            + cron_command
            + "for FILE in supervisor.pid worker.pid; do if [ -f \"$FILE\" ]; then PID=$(cat \"$FILE\" 2>/dev/null || true); if [ -n \"$PID\" ]; then kill \"$PID\" 2>/dev/null || true; fi; fi; done; sleep 0.5; "
            "for FILE in supervisor.pid worker.pid; do if [ -f \"$FILE\" ]; then PID=$(cat \"$FILE\" 2>/dev/null || true); if [ -n \"$PID\" ]; then kill -9 \"$PID\" 2>/dev/null || true; fi; fi; rm -f \"$FILE\"; done; echo OPA_STOPPED",
            timeout=20,
            state_dir=state_dir,
        )
        return True
    except Exception:
        return False
