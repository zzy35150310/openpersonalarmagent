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
            "name": "workspace_list",
            "description": "列出 Agent 工作区的文件和子目录。用户说看看项目、找文件、不知道文件名时，必须先调用它，不要猜路径。",
            "parameters": {"type": "object", "properties": {"path": {"type": "string", "description": "相对目录，默认当前工作区"}, "depth": {"type": "integer", "minimum": 1, "maximum": 4, "description": "递归深度，默认 2"}}, "additionalProperties": False},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "workspace_read",
            "description": "读取 Agent 已授权工作区中的文本文件；找不到文件时先 workspace_list，不要重复猜同一路径。",
            "parameters": {"type": "object", "properties": {"path": {"type": "string"}, "offset": {"type": "integer", "minimum": 0, "description": "从第几行开始，默认 0"}, "limit": {"type": "integer", "minimum": 1, "maximum": 2000, "description": "最多读取多少行，默认 1000"}}, "required": ["path"], "additionalProperties": False},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "workspace_edit",
            "description": "精确修改已有文本文件：把 old_text 替换为 new_text。小改动优先用它，不要用 workspace_write 重写整个文件。",
            "parameters": {"type": "object", "properties": {"path": {"type": "string"}, "old_text": {"type": "string", "description": "必须能在文件中唯一匹配的原文"}, "new_text": {"type": "string"}, "replace_all": {"type": "boolean", "description": "是否替换全部匹配，默认 false"}}, "required": ["path", "old_text", "new_text"], "additionalProperties": False},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "workspace_write",
            "description": "新建文本文件，或完整覆盖已有文件。修改局部内容应优先使用 workspace_edit。",
            "parameters": {"type": "object", "properties": {"path": {"type": "string"}, "content": {"type": "string"}}, "required": ["path", "content"], "additionalProperties": False},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "sandbox_command",
            "description": "执行 shell 命令。优先使用 Docker 沙盒；Docker 不可用时会在这台电脑的 Agent 工作区直接执行，支持 Python、文件处理和项目命令。返回退出码与完整输出。",
            "parameters": {"type": "object", "properties": {"command": {"type": "string"}, "network": {"type": "boolean"}, "timeout": {"type": "integer", "minimum": 1, "maximum": 600, "description": "超时秒数，默认 120"}}, "required": ["command"], "additionalProperties": False},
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
            "description": "操作这台电脑。没有视觉能力的模型先用 read_screen 读取当前应用、窗口、按钮和文本框坐标，再 click/click_text/type/press/hotkey/scroll；有视觉能力时也可先 screenshot。支持 open_app 打开应用，输入中文可直接用 type。每次关键操作后 read_screen 或 screenshot 核对结果。",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["read_screen", "screenshot", "open_app", "click_text", "click", "type", "press", "scroll", "drag", "hotkey", "wait"]},
                    "x": {"type": "integer", "description": "逻辑屏幕坐标，不是 Retina 图片像素"}, "y": {"type": "integer"},
                    "to_x": {"type": "integer"}, "to_y": {"type": "integer"},
                    "amount": {"type": "integer", "minimum": -1000, "maximum": 1000},
                    "duration": {"type": "number", "minimum": 0, "maximum": 5},
                    "text": {"type": "string", "description": "type 的输入内容；click_text/open_app 的目标文字或应用名"},
                    "key": {"type": "string", "description": "例如 return/enter、tab、esc、space、delete"},
                    "keys": {"type": "array", "items": {"type": "string"}, "minItems": 2, "maxItems": 4, "description": "Mac 用 command，例如 [command, a]"},
                    "clear": {"type": "boolean", "description": "type 输入前是否全选清空当前文本框"},
                    "seconds": {"type": "number", "minimum": 0.1, "maximum": 5, "description": "wait 的等待秒数"},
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
        if name == "workspace_list":
            self.permission_check("workspace.read")
            raw_path = str(arguments.get("path") or ".")
            target = self._path(raw_path)
            if not target.is_dir():
                raise ValueError(f"不是目录：{raw_path}")
            depth = max(1, min(int(arguments.get("depth") or 2), 4))
            root_parts = len(target.parts)
            entries: list[dict[str, Any]] = []
            skipped = 0
            for item in sorted(target.rglob("*"), key=lambda p: str(p).lower()):
                try:
                    relative = item.relative_to(target)
                except ValueError:
                    continue
                if any(part in {".git", ".venv", "node_modules", "__pycache__", ".gradle", "build", "dist"} for part in relative.parts):
                    continue
                level = len(item.parts) - root_parts
                if level > depth:
                    continue
                if len(entries) >= 500:
                    skipped += 1
                    continue
                entry: dict[str, Any] = {"path": str(relative), "type": "directory" if item.is_dir() else "file"}
                if item.is_file():
                    entry["size"] = item.stat().st_size
                entries.append(entry)
            return {"path": raw_path, "workspace": str(self.workspace), "entries": entries, "truncated": bool(skipped), "entry_count": len(entries)}

        if name == "workspace_read":
            self.permission_check("workspace.read")
            path = str(arguments["path"])
            target = self._path(path)
            if not target.is_file():
                raise FileNotFoundError(path)
            if target.stat().st_size > 2_000_000:
                raise ValueError("文件超过 2 MB；请用 offset/limit 分段读取，或用命令提取相关部分")
            text = target.read_text(encoding="utf-8")
            lines = text.splitlines(True)
            offset = max(0, int(arguments.get("offset") or 0))
            limit = max(1, min(int(arguments.get("limit") or 1000), 2000))
            selected = lines[offset:offset + limit]
            content = "".join(selected)
            if len(content) > 200_000:
                content = content[:200_000]
            return {"path": path, "content": content, "offset": offset, "limit": limit, "total_lines": len(lines), "has_more": offset + len(selected) < len(lines)}

        if name == "workspace_edit":
            self.permission_check("workspace.write")
            path = str(arguments["path"])
            target = self._path(path)
            if not target.is_file():
                raise FileNotFoundError(path)
            previous = target.read_text(encoding="utf-8")
            old_text = str(arguments["old_text"])
            new_text = str(arguments["new_text"])
            if not old_text:
                raise ValueError("old_text 不能为空")
            count = previous.count(old_text)
            replace_all = bool(arguments.get("replace_all", False))
            if count == 0:
                raise ValueError("没有找到 old_text 原文；请先 workspace_read 读取文件后再修改")
            if count > 1 and not replace_all:
                raise ValueError(f"old_text 出现了 {count} 次；请补充更多上下文保证唯一，或明确 replace_all=true")
            content = previous.replace(old_text, new_text) if replace_all else previous.replace(old_text, new_text, 1)
            checkpoint_id = self.before_mutation()
            target.write_text(content, encoding="utf-8")
            diff = "".join(difflib.unified_diff(previous.splitlines(True), content.splitlines(True), fromfile=f"a/{path}", tofile=f"b/{path}"))
            return {"path": path, "diff": diff, "checkpoint_id": checkpoint_id, "replacements": count if replace_all else 1}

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
