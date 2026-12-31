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


def deploy_worker(config: dict[str, Any], worker_config: dict[str, Any], state_dir: Path | None = None) -> dict[str, Any]:
    """上传云端守护进程、写入配置并重启。失败时抛出 CloudSSHError（中文）。"""
    if not config.get("has_python", True):
        raise cloud_lib.CloudSSHError("云服务器上没有找到 python3，无法自动部署云端 OPA")
    state_dir = state_dir or Path.home() / ".config" / "opaa"
    directory = remote_dir_expr(config.get("remote_dir"))
    bundle = build_bundle()

    # 1) 上传源码包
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

    # 2) 上传配置（含邮箱授权码和模型 Key，权限 600）
    payload = json.dumps(worker_config, ensure_ascii=False, indent=2).encode("utf-8")
    proc = cloud_lib.run_ssh(
        config,
        f"umask 077 && cat > {directory}/config.json && chmod 600 {directory}/config.json && echo OPA_CONFIG_OK",
        timeout=45,
        state_dir=state_dir,
        stdin_bytes=payload,
    )
    stdout, _ = _decode(proc)
    if "OPA_CONFIG_OK" not in stdout:
        raise cloud_lib.CloudSSHError("写入云端 OPA 配置失败")

    # 3) 解压并校验语法
    proc = cloud_lib.run_ssh(
        config,
        f"cd {directory} && tar -xzf opa-cloud-bundle.tar.gz && rm -f opa-cloud-bundle.tar.gz && python3 -m py_compile runtime/cloud/agent_daemon.py runtime/channels/email_relay.py && echo OPA_EXTRACT_OK",
        timeout=60,
        state_dir=state_dir,
    )
    stdout, stderr = _decode(proc)
    if "OPA_EXTRACT_OK" not in stdout:
        detail = (stderr or stdout).strip().splitlines()[-1:] or ["未知错误"]
        raise cloud_lib.CloudSSHError(f"云端解压 OPA 程序失败：{detail[0][:180]}")

    # 4) 停止旧进程并后台启动新进程
    start_script = (
        f"cd {directory} && "
        "if [ -f worker.pid ]; then kill $(cat worker.pid) 2>/dev/null || true; sleep 0.4; kill -9 $(cat worker.pid) 2>/dev/null || true; fi; "
        "rm -f worker.status.json worker.pid; "
        "nohup python3 runtime/cloud/agent_daemon.py --config config.json >> worker.log 2>&1 < /dev/null & "
        "echo $! > worker.pid; sleep 1.2; "
        "PID=$(cat worker.pid 2>/dev/null || true); "
        "if [ -n \"$PID\" ] && kill -0 \"$PID\" 2>/dev/null; then echo OPA_WORKER_STARTED; echo PID=$PID; else echo OPA_WORKER_FAILED; tail -n 20 worker.log 2>/dev/null || true; fi"
    )
    proc = cloud_lib.run_ssh(config, start_script, timeout=45, state_dir=state_dir)
    stdout, stderr = _decode(proc)
    if "OPA_WORKER_STARTED" not in stdout:
        tail = "\n".join(line for line in (stdout + "\n" + stderr).splitlines() if line.strip() and "OPA_WORKER_FAILED" not in line)[-500:]
        raise cloud_lib.CloudSSHError(f"云端 OPA 启动失败：{tail or '请检查服务器环境'}")
    pid = ""
    for line in stdout.splitlines():
        if line.startswith("PID="):
            pid = line[4:].strip()
            break

    # 5) 读取守护进程状态文件
    proc = cloud_lib.run_ssh(
        config,
        f"cd {directory} && cat worker.status.json 2>/dev/null || true",
        timeout=30,
        state_dir=state_dir,
    )
    stdout, _ = _decode(proc)
    status: dict[str, Any] = {}
    if "{" in stdout:
        try:
            status = json.loads(stdout[stdout.index("{"):])
        except json.JSONDecodeError:
            status = {}
    return {
        "deployed": True,
        "worker_running": True,
        "worker_pid": pid or str(status.get("pid") or ""),
        "deployed_at": _now(),
        "bundle_bytes": len(bundle),
        "email_configured": bool(status.get("email_configured")),
        "worker_message": status.get("message") or "云端 OPA 已部署并启动",
        "message": "云端 OPA 已自动部署并启动" + ("，已同步远程邮箱" if status.get("email_configured") else "，连接远程邮箱后会自动同步"),
    }


def fetch_worker_status(config: dict[str, Any], state_dir: Path | None = None) -> dict[str, Any]:
    """读取云端守护进程是否在运行以及最新状态（状态检查失败时返回 ok=False）。"""
    state_dir = state_dir or Path.home() / ".config" / "opaa"
    directory = remote_dir_expr(config.get("remote_dir"))
    proc = cloud_lib.run_ssh(
        config,
        f"cd {directory} 2>/dev/null || exit 1; "
        "if [ -f worker.pid ] && kill -0 $(cat worker.pid) 2>/dev/null; then echo WORKER_PID=$(cat worker.pid); else echo WORKER_STOPPED; fi; "
        "cat worker.status.json 2>/dev/null || true",
        timeout=25,
        state_dir=state_dir,
    )
    stdout, _ = _decode(proc)
    running = "WORKER_PID=" in stdout
    pid = ""
    for line in stdout.splitlines():
        if line.startswith("WORKER_PID="):
            pid = line.split("=", 1)[1].strip()
    status: dict[str, Any] = {}
    if "{" in stdout:
        try:
            status = json.loads(stdout[stdout.index("{"):])
        except json.JSONDecodeError:
            status = {}
    return {"ok": True, "worker_running": running, "worker_pid": pid, "status": status}


def stop_worker(config: dict[str, Any], state_dir: Path | None = None) -> bool:
    """停止云端守护进程（解绑云电脑时调用，失败不抛异常）。"""
    try:
        directory = remote_dir_expr(config.get("remote_dir"))
        cloud_lib.run_ssh(
            config,
            f"cd {directory} 2>/dev/null || exit 0; "
            "if [ -f worker.pid ]; then kill $(cat worker.pid) 2>/dev/null || true; sleep 0.3; kill -9 $(cat worker.pid) 2>/dev/null || true; rm -f worker.pid; fi; echo OPA_STOPPED",
            timeout=20,
            state_dir=state_dir,
        )
        return True
    except Exception:
        return False
