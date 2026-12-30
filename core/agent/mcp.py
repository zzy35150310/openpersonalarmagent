"""通过标准输入输出连接用户明确配置的 MCP 服务。"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
from dataclasses import dataclass
from typing import Any


MAX_MESSAGE_BYTES = 1024 * 1024
MAX_RESULT_BYTES = 256 * 1024
REQUEST_TIMEOUT_SECONDS = 20


class MCPError(RuntimeError):
    """MCP 子进程或协议调用失败。"""


@dataclass(frozen=True)
class MCPServer:
    id: str
    name: str
    command: str
    args: tuple[str, ...] = ()
    env_refs: dict[str, str] | None = None


def child_environment(server: MCPServer) -> dict[str, str]:
    """只向 MCP 子进程提供运行所需变量和用户显式指定的密钥。"""
    allowed = {"PATH", "HOME", "USER", "LOGNAME", "SHELL", "TMPDIR", "TEMP", "TMP", "SystemRoot"}
    env = {key: value for key, value in os.environ.items() if key in allowed}
    for child_name, parent_name in (server.env_refs or {}).items():
        value = os.environ.get(parent_name)
        if value is not None:
            env[child_name] = value
    return env


class MCPStdioSession:
    def __init__(self, server: MCPServer) -> None:
        self.server = server
        self.process: asyncio.subprocess.Process | None = None
        self._request_id = 0

    async def __aenter__(self) -> "MCPStdioSession":
        try:
            self.process = await asyncio.create_subprocess_exec(
                self.server.command,
                *self.server.args,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
                env=child_environment(self.server),
                limit=MAX_MESSAGE_BYTES,
            )
            initialized = await self.request("initialize", {
                "protocolVersion": "2025-11-25",
                "capabilities": {},
                "clientInfo": {"name": "OpenPersonalArmAgent", "version": "0.1.0"},
            })
            if not isinstance(initialized, dict) or not isinstance(initialized.get("protocolVersion"), str):
                raise MCPError("MCP 服务返回了无效的初始化结果")
            await self.notify("notifications/initialized")
            return self
        except (OSError, asyncio.TimeoutError, asyncio.IncompleteReadError, json.JSONDecodeError) as exc:
            await self.close()
            raise MCPError(f"无法连接 MCP 服务 {self.server.name}：{type(exc).__name__}") from exc
        except BaseException:
            await self.close()
            raise

    async def __aexit__(self, *_: object) -> None:
        await self.close()

    async def request(self, method: str, params: dict[str, Any]) -> Any:
        if self.process is None or self.process.stdin is None or self.process.stdout is None:
            raise MCPError("MCP 会话未启动")
        self._request_id += 1
        request_id = self._request_id
        message = {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}
        self.process.stdin.write(json.dumps(message, separators=(",", ":")).encode() + b"\n")
        await asyncio.wait_for(self.process.stdin.drain(), REQUEST_TIMEOUT_SECONDS)
        while True:
            try:
                line = await asyncio.wait_for(self.process.stdout.readline(), REQUEST_TIMEOUT_SECONDS)
            except ValueError as exc:
                raise MCPError("MCP 服务消息超过 1 MiB 限制") from exc
            if not line:
                raise MCPError("MCP 服务在响应前退出")
            if len(line) > MAX_MESSAGE_BYTES:
                raise MCPError("MCP 服务响应超过 1 MiB 限制")
            try:
                response = json.loads(line)
            except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                raise MCPError("MCP 服务输出了无效 JSON-RPC 消息") from exc
            if not isinstance(response, dict):
                continue
            if response.get("id") != request_id:
                continue
            if "error" in response:
                error = response["error"]
                message_text = error.get("message", "MCP 请求失败") if isinstance(error, dict) else "MCP 请求失败"
                raise MCPError(str(message_text)[:1000])
            return response.get("result")

    async def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        if self.process is None or self.process.stdin is None:
            raise MCPError("MCP 会话未启动")
        message: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            message["params"] = params
        self.process.stdin.write(json.dumps(message, separators=(",", ":")).encode() + b"\n")
        await asyncio.wait_for(self.process.stdin.drain(), REQUEST_TIMEOUT_SECONDS)

    async def close(self) -> None:
        process = self.process
        self.process = None
        if process is None or process.returncode is not None:
            return
        if process.stdin is not None:
            process.stdin.close()
        try:
            await asyncio.wait_for(process.wait(), 1)
        except asyncio.TimeoutError:
            process.terminate()
            try:
                await asyncio.wait_for(process.wait(), 1)
            except asyncio.TimeoutError:
                process.kill()
                await process.wait()


async def list_tools(server: MCPServer) -> list[dict[str, Any]]:
    async with MCPStdioSession(server) as session:
        result = await session.request("tools/list", {})
    if not isinstance(result, dict) or not isinstance(result.get("tools"), list):
        raise MCPError("MCP 服务返回了无效工具清单")
    tools = []
    for tool in result["tools"]:
        if not isinstance(tool, dict) or not isinstance(tool.get("name"), str) or not isinstance(tool.get("inputSchema"), dict):
            continue
        tools.append(tool)
    return tools


async def call_tool(server: MCPServer, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    async with MCPStdioSession(server) as session:
        return await call_session_tool(session, name, arguments)


async def call_session_tool(session: MCPStdioSession, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    result = await session.request("tools/call", {"name": name, "arguments": arguments})
    if not isinstance(result, dict):
        raise MCPError("MCP 服务返回了无效工具结果")
    if len(json.dumps(result, ensure_ascii=False).encode()) > MAX_RESULT_BYTES:
        raise MCPError("MCP 工具结果超过 256 KiB 限制")
    return result


def model_tool_name(server_id: str, tool_name: str) -> str:
    if not tool_name:
        raise MCPError("MCP 工具名不能为空")
    server_key = re.sub(r"[^A-Za-z0-9_-]", "_", server_id)[:12]
    tool_slug = re.sub(r"[^A-Za-z0-9_-]", "_", tool_name)[:32] or "tool"
    tool_key = hashlib.sha256(tool_name.encode()).hexdigest()[:8]
    return f"mcp_{server_key}_{tool_key}_{tool_slug}"
