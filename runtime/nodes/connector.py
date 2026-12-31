"""Cloud/Local Node 轮询连接器，可在 VPS 或个人电脑运行。"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import httpx

from runtime.sandbox.docker import DockerSandbox, SandboxUnavailable
from runtime.nodes.desktop import DesktopUnavailable, desktop_status, perform_desktop_action
from runtime.nodes.workspace_snapshots import checkpoint_workspace, file_changes, read_workspace, restore_workspace


def memory_mb() -> int:
    if hasattr(os, "sysconf"):
        try:
            return int(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / (1024 * 1024))
        except (ValueError, OSError):
            pass
    return 0


def docker_available() -> bool:
    try:
        return subprocess.run(["docker", "info"], capture_output=True, timeout=5).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def diagnostic_report(node_type: str = "local") -> dict[str, Any]:
    return {
        "python": platform.python_version(),
        "operating_system": f"{platform.system()} {platform.release()}",
        "docker": "可用" if docker_available() else "不可用",
        "desktop": desktop_status() if node_type == "local" else "仅 Local Node 支持桌面操作",
    }


def doctor(node_type: str) -> int:
    report = diagnostic_report(node_type)
    print("OPAA 节点环境检查")
    print(f"Python：{report['python']}")
    print(f"操作系统：{report['operating_system']}")
    print(f"Docker：{report['docker']}")
    print(f"桌面：{report['desktop']}")
    print("系统辅助功能或屏幕录制权限需要在实际操作时确认。")
    return 1 if node_type == "local" and not report["desktop"].startswith("桌面依赖与图形会话基础检测通过") else 0


def read_state(path: Path) -> dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"无法读取节点凭据文件：{path}") from exc


def save_state(path: Path, state: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
        json.dump(state, stream, ensure_ascii=False, indent=2)
    try:
        path.chmod(0o600)
    except OSError:
        pass


def parse_workspace(value: str) -> tuple[str, Path]:
    if "=" not in value:
        raise argparse.ArgumentTypeError("工作区映射格式应为 workspace_id=/绝对目录")
    workspace_id, raw_path = value.split("=", 1)
    path = Path(raw_path).expanduser().resolve()
    if not workspace_id or not path.is_dir():
        raise argparse.ArgumentTypeError("工作区标识不能为空，目录必须已存在")
    return workspace_id, path


def pair(args: argparse.Namespace) -> None:
    bindings = dict(args.workspace)
    docker_ready = docker_available()
    desktop_report = desktop_status() if args.node_type == "local" else "仅 Local Node 支持桌面操作"
    capabilities = (["workspace.restore"] if bindings else []) + (["sandbox.command"] if bindings else []) + (["desktop.control", "desktop.view"] if desktop_report.startswith("桌面依赖与图形会话基础检测通过") else [])
    report = {
        "node_type": args.node_type,
        "operating_system": platform.system().lower(),
        "architecture": platform.machine(),
        "cpu": os.cpu_count() or 0,
        "memory_mb": memory_mb(),
        "available_disk_mb": min((shutil.disk_usage(path).free // (1024 * 1024) for path in bindings.values()), default=0),
        "runtimes": ["python", *(["docker"] if docker_ready else [])],
        "tools": ["docker"] if docker_ready else [],
        "capabilities": capabilities,
        "desktop_status": desktop_report,
        "workspace_ids": list(bindings),
        "status": "online",
    }
    with httpx.Client(timeout=20) as client:
        response = client.post(args.server.rstrip("/") + "/api/nodes/pair", json={"pairing_code": args.code, "report": report})
        response.raise_for_status()
        paired = response.json()
    state = {"server": args.server.rstrip("/"), **paired, "workspaces": {key: str(value) for key, value in bindings.items()}, "node_type": args.node_type, "checkpoint_root": str(args.state_file.expanduser().resolve().parent / "checkpoints")}
    save_state(args.state_file, state)
    print(f"节点已配对：{paired['node_id']}")
    if args.node_type == "local":
        print(f"桌面能力：{desktop_report}")
    if bindings and not docker_ready:
        print("Docker 不可用时会改为在本机已授权工作区执行命令。")
    print(f"本地凭据已保存到：{args.state_file}")


async def heartbeat(client: httpx.AsyncClient, state: dict[str, Any], status: str) -> None:
    desktop_report = desktop_status() if state["node_type"] == "local" else "仅 Local Node 支持桌面操作"
    capabilities = (["workspace.restore"] if state["workspaces"] else []) + (["sandbox.command"] if state["workspaces"] else []) + (["desktop.control", "desktop.view"] if desktop_report.startswith("桌面依赖与图形会话基础检测通过") else [])
    body = {"report": {"node_type": state["node_type"], "operating_system": platform.system().lower(), "architecture": platform.machine(), "cpu": os.cpu_count() or 0, "memory_mb": memory_mb(), "capabilities": capabilities, "desktop_status": desktop_report, "workspace_ids": list(state["workspaces"]), "status": status}}
    await client.post(f"{state['server']}/api/nodes/{state['node_id']}/heartbeat", headers={"X-Node-Token": state["node_token"]}, json=body)


def run_node_command(workspace: Path, command: str, network: bool, timeout: int) -> dict[str, Any]:
    try:
        result = DockerSandbox().run(workspace, command, network, timeout)
        result["execution_mode"] = "docker"
        return result
    except SandboxUnavailable:
        from runtime.local_shell import run_local_command

        return run_local_command(workspace, command, timeout)


async def process_task(client: httpx.AsyncClient, state: dict[str, Any], task: dict[str, Any]) -> None:
    node_id = state["node_id"]
    token_header = {"X-Node-Token": state["node_token"]}
    task_id = task["task_id"]
    task_checkpoint_id = None
    workspace_before: dict[str, bytes] | None = None
    try:
        if task.get("task_type") == "command":
            workspace_id = task.get("workspace_id")
            workspace = state["workspaces"].get(workspace_id)
            if not workspace:
                raise PermissionError("任务工作区未在配对时授权给此节点")
            workspace_path = Path(workspace)
            checkpoint_root = Path(state.get("checkpoint_root", Path.home() / ".config" / "opaa" / "checkpoints"))
            workspace_before = read_workspace(workspace_path)
            task_checkpoint_id = checkpoint_workspace(workspace_path, checkpoint_root)
            await client.post(f"{state['server']}/api/nodes/{node_id}/tasks/{task_id}/events", headers=token_header, json={"kind": "log", "payload": {"message": "命令已交给本机 Docker 沙盒"}})
            run = asyncio.create_task(asyncio.to_thread(run_node_command, workspace_path, task["command"], task["network"], task["timeout"]))
            while not run.done():
                await heartbeat(client, state, "busy")
                await asyncio.wait({run}, timeout=15)
            result = await run
            workspace_after = read_workspace(workspace_path)
            result.update({"checkpoint_id": task_checkpoint_id, "file_changes": file_changes(workspace_before, workspace_after, task_checkpoint_id)})
            payload = {"status": "completed" if result["exit_code"] == 0 else "failed", "result": result}
        elif task.get("task_type") == "restore":
            workspace_id = task.get("workspace_id")
            workspace = state["workspaces"].get(workspace_id)
            if not workspace:
                raise PermissionError("恢复工作区未在配对时授权给此节点")
            checkpoint_root = Path(state.get("checkpoint_root", Path.home() / ".config" / "opaa" / "checkpoints"))
            task_checkpoint_id, changes = restore_workspace(Path(workspace), checkpoint_root, task["instruction"])
            payload = {"status": "completed", "result": {"checkpoint_id": task_checkpoint_id, "file_changes": changes}}
        elif task.get("task_type") == "desktop":
            action = json.loads(task["instruction"])
            await client.post(f"{state['server']}/api/nodes/{node_id}/tasks/{task_id}/events", headers=token_header, json={"kind": "log", "payload": {"message": f"执行本地桌面操作：{action['action']}"}})
            result = await asyncio.to_thread(perform_desktop_action, action)
            payload = {"status": "completed", "result": result}
        else:
            raise ValueError("当前节点连接器不支持此任务类型")
    except Exception as exc:
        result = {"error": type(exc).__name__, "message": str(exc)}
        if task_checkpoint_id and workspace_before is not None:
            try:
                workspace_id = task.get("workspace_id")
                workspace_after = read_workspace(Path(state["workspaces"][workspace_id]))
                result.update({"checkpoint_id": task_checkpoint_id, "file_changes": file_changes(workspace_before, workspace_after, task_checkpoint_id)})
            except Exception:
                pass
        payload = {"status": "failed", "result": result}
    response = await client.post(f"{state['server']}/api/nodes/{node_id}/tasks/{task_id}/result", headers=token_header, json=payload)
    response.raise_for_status()


async def run_connector(state_file: Path, poll_interval: float) -> None:
    state = read_state(state_file)
    state.setdefault("checkpoint_root", str(state_file.expanduser().resolve().parent / "checkpoints"))
    timeout = httpx.Timeout(20, connect=10)
    async with httpx.AsyncClient(timeout=timeout) as client:
        while True:
            try:
                response = await client.get(f"{state['server']}/api/nodes/{state['node_id']}/tasks/next", headers={"X-Node-Token": state["node_token"]})
                response.raise_for_status()
                task = response.json()
                if task:
                    await process_task(client, state, task)
                else:
                    await asyncio.sleep(poll_interval)
            except (httpx.HTTPError, OSError) as exc:
                print(f"节点连接暂不可用，将重试：{exc}", file=sys.stderr)
                await asyncio.sleep(max(poll_interval, 3))


def main() -> None:
    parser = argparse.ArgumentParser(description="OPAA Cloud/Local Node 连接器")
    commands = parser.add_subparsers(dest="action", required=True)
    pair_parser = commands.add_parser("pair", help="使用一次性配对码登记节点")
    pair_parser.add_argument("--server", required=True, help="OPAA 服务地址")
    pair_parser.add_argument("--code", required=True, help="OPAA 页面生成的一次性配对码")
    pair_parser.add_argument("--node-type", choices=["local", "cloud"], default="local")
    pair_parser.add_argument("--workspace", action="append", type=parse_workspace, default=[], help="授权工作区映射，可重复填写：workspace_id=/绝对目录")
    pair_parser.add_argument("--state-file", type=Path, default=Path.home() / ".config" / "opaa" / "node.json")
    run_parser = commands.add_parser("run", help="运行配对节点并轮询任务")
    run_parser.add_argument("--state-file", type=Path, default=Path.home() / ".config" / "opaa" / "node.json")
    run_parser.add_argument("--poll-interval", type=float, default=1.0)
    doctor_parser = commands.add_parser("doctor", help="检查节点依赖和本地图形会话")
    doctor_parser.add_argument("--node-type", choices=["local", "cloud"], default="local")
    args = parser.parse_args()
    if args.action == "pair":
        pair(args)
    elif args.action == "run":
        asyncio.run(run_connector(args.state_file, max(0.2, args.poll_interval)))
    else:
        raise SystemExit(doctor(args.node_type))


if __name__ == "__main__":
    main()
