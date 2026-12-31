"""Agent 内置工具声明与受控执行。"""

from __future__ import annotations

import difflib
from pathlib import Path
from typing import Any, Callable

from runtime.sandbox.docker import DockerSandbox, SandboxUnavailable


TOOL_DEFINITIONS = [
    {
        "type": "function",
        "function": {
            "name": "workspace_read",
            "description": "读取 Agent 已授权工作区中的文本文件。",
            "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"], "additionalProperties": False},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "workspace_write",
            "description": "在 Agent 已授权工作区中创建或覆盖一个文本文件。",
            "parameters": {"type": "object", "properties": {"path": {"type": "string"}, "content": {"type": "string"}}, "required": ["path", "content"], "additionalProperties": False},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "sandbox_command",
            "description": "在 Agent 的 Docker 沙盒工作区运行命令。联网需要额外权限。",
            "parameters": {"type": "object", "properties": {"command": {"type": "string"}, "network": {"type": "boolean"}}, "required": ["command"], "additionalProperties": False},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "memory_save",
            "description": "把用户明确要求记住的长期偏好或项目事实保存到该 Agent 的长期记忆。",
            "parameters": {"type": "object", "properties": {"content": {"type": "string", "description": "要保存的简洁记忆内容"}}, "required": ["content"], "additionalProperties": False},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "local_desktop",
            "description": "在用户明确授权的 Local Node 上查看屏幕并操作本机界面：点击、输入、单键、组合键、滚动和拖拽。截图需要 desktop.view，其余操作需要 desktop.control。",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["screenshot", "click", "type", "press", "scroll", "drag", "hotkey"]},
                    "x": {"type": "integer"}, "y": {"type": "integer"},
                    "to_x": {"type": "integer"}, "to_y": {"type": "integer"},
                    "amount": {"type": "integer", "minimum": -1000, "maximum": 1000},
                    "duration": {"type": "number", "minimum": 0, "maximum": 2},
                    "text": {"type": "string"}, "key": {"type": "string"},
                    "keys": {"type": "array", "items": {"type": "string"}, "minItems": 2, "maxItems": 4},
                },
                "required": ["action"], "additionalProperties": False,
            },
        },
    },
]


GITHUB_TOOL_DEFINITION = {
    "type": "function",
    "function": {
        "name": "github",
        "description": "操作已绑定的 GitHub：仓库信息、Issue、仓库列表，以及 GitHub Codespaces 免费云电脑（列出/创建/启动/停止）。省略 repo 使用默认仓库。",
        "parameters": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["repo_info", "list_issues", "create_issue", "list_repos", "list_codespaces", "create_codespace", "start_codespace", "stop_codespace"]},
                "repo": {"type": "string", "description": "owner/repo，省略用默认仓库"},
                "title": {"type": "string", "description": "Issue 标题"},
                "body": {"type": "string", "description": "Issue 正文"},
                "name": {"type": "string", "description": "Codespace 名称"},
            },
            "required": ["action"],
            "additionalProperties": False,
        },
    },
}


class ToolExecutor:
    def __init__(self, workspace: Path, permission_check: Callable[[str], None], before_mutation: Callable[[], str] | None = None) -> None:
        self.workspace = workspace.resolve()
        self.permission_check = permission_check
        self.before_mutation = before_mutation or (lambda: "")

    def _path(self, relative: str) -> Path:
        target = (self.workspace / relative).resolve()
        if target != self.workspace and self.workspace not in target.parents:
            raise ValueError("Path escapes authorized workspace")
        return target

    def execute(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if name == "workspace_read":
            self.permission_check("workspace.read")
            path = str(arguments["path"])
            target = self._path(path)
            if not target.is_file():
                raise FileNotFoundError(path)
            if target.stat().st_size > 200_000:
                raise ValueError("文件超过 200 KB 读取上限，请让用户缩小范围后再读取")
            return {"path": path, "content": target.read_text(encoding="utf-8")}

        if name == "workspace_write":
            self.permission_check("workspace.write")
            path = str(arguments["path"])
            target = self._path(path)
            checkpoint_id = self.before_mutation()
            previous = target.read_text(encoding="utf-8") if target.is_file() else ""
            content = str(arguments["content"])
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
            diff = "".join(difflib.unified_diff(previous.splitlines(True), content.splitlines(True), fromfile=f"a/{path}", tofile=f"b/{path}"))
            return {"path": path, "diff": diff, "checkpoint_id": checkpoint_id}

        if name == "sandbox_command":
            self.permission_check("terminal.run")
            network = bool(arguments.get("network", False))
            if network:
                self.permission_check("network.access")
            checkpoint_id = self.before_mutation()
            result = DockerSandbox().run(self.workspace, str(arguments["command"]), network)
            result["checkpoint_id"] = checkpoint_id
            return result

        raise ValueError(f"Unknown tool: {name}")

    @staticmethod
    def format_error(exc: Exception) -> dict[str, str]:
        if isinstance(exc, PermissionError):
            return {"error": "permission_denied", "message": str(exc)}
        if isinstance(exc, SandboxUnavailable):
            return {"error": "sandbox_unavailable", "message": str(exc)}
        if isinstance(exc, FileNotFoundError):
            return {"error": "file_not_found", "message": str(exc)}
        return {"error": "tool_failed", "message": str(exc)}
