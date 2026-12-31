"""Provider 请求格式转换。"""

from __future__ import annotations

import json
from typing import Any


class ChatStreamAccumulator:
    """累积 OpenAI-compatible chat.completion.chunk 流式分片。"""

    def __init__(self) -> None:
        self._content: list[str] = []
        self._tool_calls: dict[int, dict[str, Any]] = {}
        self.done = False

    def feed(self, data: str) -> str:
        """处理单个 SSE data 负载，返回本次新增的文本增量。"""
        if data == "[DONE]":
            self.done = True
            return ""
        chunk = json.loads(data)
        choices = chunk.get("choices") or []
        if not choices:
            return ""
        delta = choices[0].get("delta") or {}
        text = delta.get("content")
        if text:
            self._content.append(str(text))
        for call in delta.get("tool_calls") or []:
            if not isinstance(call, dict):
                continue
            index = call.get("index")
            if not isinstance(index, int):
                index = len(self._tool_calls)
            entry = self._tool_calls.setdefault(index, {"id": "", "type": "function", "function": {"name": "", "arguments": ""}})
            if call.get("id"):
                entry["id"] = str(call["id"])
            if call.get("type"):
                entry["type"] = str(call["type"])
            function = call.get("function") or {}
            if function.get("name"):
                entry["function"]["name"] += str(function["name"])
            if function.get("arguments"):
                entry["function"]["arguments"] += str(function["arguments"])
        return str(text) if text else ""

    def message(self) -> dict[str, Any]:
        tool_calls = [self._tool_calls[index] for index in sorted(self._tool_calls)]
        for position, call in enumerate(tool_calls):
            if not call["id"]:
                call["id"] = f"call_stream_{position}"
        return {"content": "".join(self._content) or None, "tool_calls": tool_calls}


def response_tool_definitions(chat_tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    result = []
    for item in chat_tools:
        function = item["function"]
        result.append({"type": "function", "name": function["name"], "description": function["description"], "parameters": function["parameters"]})
    return result


def responses_input(messages: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]]]:
    instructions = ""
    items: list[dict[str, Any]] = []
    for message in messages:
        role = message.get("role")
        if role == "system":
            instructions = str(message.get("content") or "")
        elif role == "tool":
            extra = message.get("tool_call_id")
            if not extra:
                extra = message.get("extra", {}).get("tool_call_id")
            content = message.get("content") or ""
            if isinstance(content, list):
                output = []
                for part in content:
                    if part.get("type") == "image_url":
                        output.append({"type": "input_image", "image_url": part["image_url"]["url"]})
                    else:
                        output.append({"type": "input_text", "text": part.get("text", "")})
            else:
                output = content
            items.append({"type": "function_call_output", "call_id": extra, "output": output})
        elif role == "assistant" and message.get("tool_calls"):
            if message.get("content"):
                items.append({"role": "assistant", "content": message["content"]})
            for call in message["tool_calls"]:
                function = call.get("function", {})
                items.append({"type": "function_call", "call_id": call.get("id"), "name": function.get("name", ""), "arguments": function.get("arguments", "{}")})
        elif role in ("user", "assistant"):
            content = message.get("content") or ""
            if isinstance(content, list):
                content = [
                    {"type": "input_image", "image_url": part["image_url"]["url"]}
                    if part.get("type") == "image_url"
                    else {"type": "input_text", "text": part.get("text", "")}
                    for part in content
                ]
            items.append({"role": role, "content": content})
    return instructions, items


def decode_responses_message(data: dict[str, Any]) -> dict[str, Any]:
    content_parts: list[str] = []
    tool_calls = []
    for item in data.get("output", []):
        if item.get("type") == "function_call":
            tool_calls.append({"id": item.get("call_id") or item.get("id"), "type": "function", "function": {"name": item.get("name", ""), "arguments": item.get("arguments", "{}")}})
        elif item.get("type") == "message":
            for part in item.get("content", []):
                if part.get("type") in ("output_text", "text"):
                    content_parts.append(str(part.get("text", "")))
    content = "".join(content_parts) or data.get("output_text") or None
    return {"content": content, "tool_calls": tool_calls}
