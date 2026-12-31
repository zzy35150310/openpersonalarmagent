"""OPA 内置插件定义。

内置插件不需要下载，随应用种子写入 plugins 表，可像普通插件一样按 Agent
启用/停用；区别是它们对应真实的运行时能力或内置提示词，且不能卸载。
"""

from __future__ import annotations

from typing import Any


BUILTIN_PLUGINS: list[dict[str, Any]] = [
    {
        "id": "builtin-github",
        "name": "GitHub",
        "version": "1.0.0",
        "description": "内置 GitHub 插件：绑定 Token 后可让 Agent 查看仓库与 Issue、创建 Issue，并管理 GitHub Codespaces 免费云电脑。",
        "author": "OPA",
        "homepage": "https://github.com",
        "source_url": "builtin://github",
        "format": "builtin",
        "requires_binding": "github",
        "instructions": (
            "GitHub 操作统一调用 github 工具（repo_info、list_issues、create_issue、list_repos、"
            "list_codespaces、create_codespace、start_codespace、stop_codespace）；省略 repo 用默认仓库。"
            "GitHub Codespaces 是免费云电脑，需要云端环境时先查看或启动已有 Codespace。"
            "创建 Issue、创建/停止 Codespace 前先确认目标；结果以工具返回为准，不要伪造成功。"
        ),
    },
    {
        "id": "builtin-computer-use",
        "name": "Computer Use",
        "version": "1.0.0",
        "description": "内置 Computer Use 插件：通过 local_desktop 工具查看屏幕并点击、输入、按键、滚动、拖拽操作本机界面。",
        "author": "OPA",
        "homepage": "",
        "source_url": "builtin://computer-use",
        "format": "builtin",
        "requires_binding": "",
        "instructions": (
            "操作本机界面时调用 local_desktop：优先 read_screen 读取当前应用、按钮、文本框及逻辑坐标，再 click/click_text/type/press/hotkey/scroll；"
            "有视觉能力才依赖 screenshot；Retina 截图不能直接把图片像素当点击坐标。每次动作后 read_screen 或 screenshot 核对；"
            "输入中文直接用 type；打开应用用 open_app；需要等待界面刷新用 wait；找不到控件就重新读取，不要连续盲点；敏感操作先确认。"
        ),
    },
    {
        "id": "builtin-pi",
        "name": "Pi 提示词优化",
        "version": "1.0.0",
        "description": "借鉴 Pi（Inflection AI）简洁澄清、记住上下文的产品思路，压缩提示词冗余、提高单次回复的执行密度；只优化提示词，不改变 OPA 的智能体定位。",
        "author": "OPA",
        "homepage": "https://pi.ai",
        "source_url": "builtin://pi-prompt-optimizer",
        "format": "builtin",
        "requires_binding": "",
        "instructions": (
            "提示词优化（借鉴 Pi 的简洁与澄清思路）：先给结论和下一步，删掉客套、重复和空泛铺垫；"
            "需求不清只问最关键的一个问题；复杂任务拆成可执行步骤并直接调用可用工具；"
            "优先复用长期记忆、已有工具结果和上下文，不重复索取；不确定就直说，不编造；"
            "不模仿或自称 Pi，仍以 OPA 身份工作。"
        ),
    },
]


BUILTIN_PLUGIN_IDS = {item["id"] for item in BUILTIN_PLUGINS}


def get_builtin(plugin_id: str) -> dict[str, Any] | None:
    for item in BUILTIN_PLUGINS:
        if item["id"] == plugin_id:
            return item
    return None
