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
        probe = subprocess.run(["docker", "info"], capture_output=True, text=True, timeout=5)
        if probe.returncode != 0:
            raise SandboxUnavailable("Docker daemon is unavailable")
        args = ["docker", "run", "--rm", "--network", "bridge" if network else "none", "--memory", self.memory, "--cpus", self.cpus, "--pids-limit", "128", "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--read-only", "--tmpfs", "/tmp:rw,noexec,nosuid,size=64m", "-v", f"{workspace.resolve()}:/workspace:rw", "-w", "/workspace", self.image, "sh", "-lc", command]
        result = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        return {"exit_code": result.returncode, "stdout": result.stdout, "stderr": result.stderr}
