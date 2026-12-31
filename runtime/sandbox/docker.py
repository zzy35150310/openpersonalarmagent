"""Docker 沙盒命令执行适配器。"""
from __future__ import annotations

import subprocess
from pathlib import Path


class SandboxUnavailable(RuntimeError):
    """Docker daemon 无法使用。"""


class DockerSandbox:
    def __init__(self, image: str = "python:3.12-slim", memory: str = "512m", cpus: str = "1.0") -> None:
        self.image = image
        self.memory = memory
        self.cpus = cpus

    def run(self, workspace: Path, command: str, network: bool = False, timeout: int = 120) -> dict[str, object]:
        try:
            probe = subprocess.run(["docker", "info"], capture_output=True, text=True, timeout=5)
        except FileNotFoundError as exc:
            raise SandboxUnavailable("本机没有安装 Docker，沙盒命令暂时不可用；可以安装 Docker Desktop，或在「设置 → 执行节点」配对一台本地节点后重试。") from exc
        except subprocess.TimeoutExpired as exc:
            raise SandboxUnavailable("Docker 启动超时，沙盒命令暂时不可用；请确认 Docker Desktop 已经启动。") from exc
        if probe.returncode != 0:
            raise SandboxUnavailable("Docker 服务没有运行，沙盒命令暂时不可用；请先启动 Docker Desktop 后重试。")
        args = ["docker", "run", "--rm", "--network", "bridge" if network else "none", "--memory", self.memory, "--cpus", self.cpus, "--pids-limit", "128", "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--read-only", "--tmpfs", "/tmp:rw,noexec,nosuid,size=64m", "-v", f"{workspace.resolve()}:/workspace:rw", "-w", "/workspace", self.image, "sh", "-lc", command]
        try:
            result = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            raise SandboxUnavailable(f"沙盒命令执行超过 {timeout} 秒，已中止。") from exc
        return {"exit_code": result.returncode, "stdout": result.stdout, "stderr": result.stderr}
