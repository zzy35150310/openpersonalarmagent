"""确定性的模型上下文整理：保留完整最近回合，避免无限发送全部历史。"""

from __future__ import annotations

import copy
import json
from typing import Any


DEFAULT_MAX_MESSAGES = 48
DEFAULT_MAX_CHARS = 80_000
MAX_COMPACTED_TOOL_CHARS = 4_000


def message_chars(message: dict[str, Any]) -> int:
    """用 JSON 字符数做保守预算，不依赖某个模型的 tokenizer。"""
    try:
        return len(json.dumps(message, ensure_ascii=False, separators=(",", ":")))
    except (TypeError, ValueError):
        return len(str(message))


def _turns(messages: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    turns: list[list[dict[str, Any]]] = []
    current: list[dict[str, Any]] = []
    for message in messages:
        # 新的 user 消息开启一个回合；其后的 assistant/tool 必须一起保留，
        # 否则截断后会出现没有 assistant.tool_calls 对应的孤立 tool 消息。
        if message.get("role") == "user" and current:
            turns.append(current)
            current = []
        current.append(message)
    if current:
        turns.append(current)
    return turns


def _compact_tool_results(turn: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    compacted = copy.deepcopy(turn)
    count = 0
    for message in compacted:
        if message.get("role") != "tool":
            continue
        content = message.get("content")
        if isinstance(content, str) and len(content) > MAX_COMPACTED_TOOL_CHARS:
            message["content"] = content[:MAX_COMPACTED_TOOL_CHARS] + "\n…（较早的工具结果已在本次请求中压缩）"
            count += 1
    return compacted, count


def prepare_model_messages(
    messages: list[dict[str, Any]],
    *,
    max_messages: int = DEFAULT_MAX_MESSAGES,
    max_chars: int = DEFAULT_MAX_CHARS,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """返回可直接发给 OpenAI-compatible API 的消息及透明统计。

    系统指令始终保留；历史按完整回合从新到旧装入预算。这里不生成虚假
    的“历史摘要”，而是明确告知模型省略了多少条较早消息。
    """
    max_messages = max(4, int(max_messages))
    max_chars = max(8_000, int(max_chars))
    system = [message for message in messages if message.get("role") == "system"]
    conversation = [message for message in messages if message.get("role") != "system"]
    turns = _turns(conversation)
    selected_turns: list[list[dict[str, Any]]] = []
    selected_count = len(system)
    selected_chars = sum(message_chars(message) for message in system)
    compacted_tools = 0

    for turn in reversed(turns):
        candidate = turn
        if not selected_turns:
            # 当前回合不可整个丢掉，否则工具调用链会断；超长时只压缩工具结果。
            candidate, compacted = _compact_tool_results(turn)
            compacted_tools += compacted
        turn_count = len(candidate)
        turn_chars = sum(message_chars(message) for message in candidate)
        if selected_turns and (
            selected_count + turn_count > max_messages
            or selected_chars + turn_chars > max_chars
        ):
            break
        selected_turns.append(candidate)
        selected_count += turn_count
        selected_chars += turn_chars

    kept: list[dict[str, Any]] = []
    for turn in reversed(selected_turns):
        kept.extend(turn)
    omitted = len(conversation) - len(kept)
    output = list(system)
    if omitted:
        output.append({
            "role": "system",
            "content": (
                f"[上下文整理] 为控制请求长度，本次省略了 {omitted} 条较早对话。"
                "最近回合和工具调用链保持完整；不要假装记得被省略的原文，"
                "需要旧信息时请明确说明或让用户提供。"
            ),
        })
    output.extend(kept)
    stats = {
        "original_messages": len(messages),
        "sent_messages": len(output),
        "omitted_messages": omitted,
        "compacted_tool_results": compacted_tools,
        "estimated_chars": sum(message_chars(message) for message in output),
        "max_messages": max_messages,
        "max_chars": max_chars,
    }
    return output, stats
