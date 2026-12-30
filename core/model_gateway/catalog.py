"""常见模型服务预设与能力描述。"""

from typing import Any


PROVIDER_CATALOG: dict[str, dict[str, Any]] = {
    "openai": {
        "name": "OpenAI",
        "endpoint": "https://api.openai.com/v1",
        "default_model": "gpt-6.3-astra",
        "api_format": "responses",
        "capabilities": ["chat", "tool_calls", "stream", "vision"],
        "docs_url": "https://platform.openai.com/docs/overview",
    },
    "deepseek": {
        "name": "DeepSeek",
        "endpoint": "https://api.deepseek.com",
        "default_model": "deepseek-flash",
        "api_format": "chat_completions",
        "capabilities": ["chat", "tool_calls", "stream"],
        "docs_url": "https://api-docs.deepseek.com/",
    },
    "kimi": {
        "name": "Kimi（Moonshot）",
        "endpoint": "https://api.moonshot.ai/v1",
        "default_model": "kimi-k3.1-pro",
        "api_format": "chat_completions",
        "capabilities": ["chat", "tool_calls", "stream", "vision"],
        "docs_url": "https://platform.kimi.ai/docs/get-your-api-key",
    },
    "glm": {
        "name": "GLM（智谱）",
        "endpoint": "https://open.bigmodel.cn/api/paas/v4",
        "default_model": "glm-5.4",
        "api_format": "chat_completions",
        "capabilities": ["chat", "tool_calls", "stream", "vision"],
        "docs_url": "https://docs.bigmodel.cn/",
    },
    "custom": {
        "name": "自定义 OpenAI-compatible",
        "endpoint": "",
        "default_model": "",
        "api_format": "chat_completions",
        "capabilities": ["chat"],
        "docs_url": None,
    },
}


def public_catalog() -> list[dict[str, Any]]:
    return [{"id": provider_id, **provider} for provider_id, provider in PROVIDER_CATALOG.items()]
