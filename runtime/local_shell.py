"""在已授权的 Agent 工作区中执行本机命令。

Docker 可用时由调用方优先使用沙盒；Docker 不可用时，在明确获得 terminal.run
授权后使用本机 shell。命令始终从工作区启动，并带超时与输出上限。
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any

MAX_OUTPUT_CHARS = 60000


def run_local_command(workspace: Path, command: str, timeout: int = 120) -> dict[str, Any]:
    workspace = workspace.resolve()
    if not workspace.is_dir():
        raise ValueError("Agent 工作区不存在")
    command = str(command or "").strip()
    if not command:
        raise ValueError("命令不能为空")
    timeout = max(1, min(int(timeout or 120), 600))
    env = os.environ.copy()
    env.setdefault("PYTHONUNBUFFERED", "1")
    env.setdefault("LC_ALL", "en_US.UTF-8")
    try:
        completed = subprocess.run(
            command,
            shell=True,
            cwd=str(workspace),
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        stdout = (completed.stdout or "")[-MAX_OUTPUT_CHARS:]
        stderr = (completed.stderr or "")[-MAX_OUTPUT_CHARS:]
        return {
            "exit_code": completed.returncode,
            "stdout": stdout,
            "stderr": stderr,
            "output": (stdout + ("\n" if stdout and stderr else "") + stderr),
            "execution_mode": "local_workspace",
            "working_directory": str(workspace),
            "timed_out": False,
        }
    except subprocess.TimeoutExpired as exc:
        stdout = exc.stdout.decode("utf-8", "replace") if isinstance(exc.stdout, bytes) else str(exc.stdout or "")
        stderr = exc.stderr.decode("utf-8", "replace") if isinstance(exc.stderr, bytes) else str(exc.stderr or "")
        return {
            "exit_code": 124,
            "stdout": stdout[-MAX_OUTPUT_CHARS:],
            "stderr": stderr[-MAX_OUTPUT_CHARS:],
            "output": (stdout + "\n" + stderr + f"\n命令超过 {timeout} 秒，已停止。")[-MAX_OUTPUT_CHARS:],
            "execution_mode": "local_workspace",
            "working_directory": str(workspace),
            "timed_out": True,
        }
