"""通过显式授权在 Local Node 上执行基础桌面操作。"""

from __future__ import annotations

import base64
import io
from typing import Any


class DesktopUnavailable(RuntimeError):
    """桌面自动化依赖或图形会话不可用。"""


def _backend() -> Any:
    try:
        import pyautogui
    except ImportError as exc:
        raise DesktopUnavailable("未安装桌面依赖；在运行 Local Node 的 Python 环境执行 pip install -e '.[desktop]'") from exc
    except RuntimeError as exc:
        raise DesktopUnavailable("桌面依赖启动失败；请检查本机图形会话") from exc
    return pyautogui


def desktop_available() -> bool:
    return desktop_status().startswith("桌面依赖与图形会话基础检测通过")


def desktop_status() -> str:
    try:
        backend = _backend()
    except DesktopUnavailable as exc:
        return str(exc)
    try:
        width, height = backend.size()
        if width <= 0 or height <= 0:
            return "图形会话没有可用屏幕"
    except Exception as exc:
        return f"无法访问图形会话：{type(exc).__name__}"
    return "桌面依赖与图形会话基础检测通过；系统辅助功能和屏幕录制权限需在实际操作时确认"


def perform_desktop_action(action: dict[str, Any]) -> dict[str, Any]:
    backend = _backend()
    kind = action.get("action")
    if kind == "screenshot":
        image = backend.screenshot()
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        data = buffer.getvalue()
        if len(data) > 8 * 1024 * 1024:
            raise ValueError("桌面截图超过 8 MiB 限制")
        return {"mime_type": "image/png", "width": image.width, "height": image.height, "image_base64": base64.b64encode(data).decode("ascii")}
    if kind == "click":
        width, height = backend.size()
        x, y = int(action["x"]), int(action["y"])
        if not (0 <= x < width and 0 <= y < height):
            raise ValueError("点击坐标超出当前屏幕范围")
        backend.click(x=x, y=y, clicks=1)
        return {"action": kind, "x": x, "y": y}
    if kind == "scroll":
        width, height = backend.size()
        x, y = int(action["x"]), int(action["y"])
        amount = int(action["amount"])
        if not (0 <= x < width and 0 <= y < height):
            raise ValueError("滚动坐标超出当前屏幕范围")
        if amount == 0 or abs(amount) > 1000:
            raise ValueError("滚动幅度必须在 -1000 到 1000 之间且不能为 0")
        backend.moveTo(x, y)
        backend.scroll(amount, x=x, y=y)
        return {"action": kind, "x": x, "y": y, "amount": amount}
    if kind == "drag":
        width, height = backend.size()
        x, y = int(action["x"]), int(action["y"])
        to_x, to_y = int(action["to_x"]), int(action["to_y"])
        duration = float(action.get("duration", 0.2))
        if not (0 <= x < width and 0 <= y < height and 0 <= to_x < width and 0 <= to_y < height):
            raise ValueError("拖拽坐标超出当前屏幕范围")
        if not 0 <= duration <= 2:
            raise ValueError("拖拽持续时间必须在 0 到 2 秒之间")
        backend.moveTo(x, y)
        backend.dragTo(to_x, to_y, duration=duration, button="left")
        return {"action": kind, "x": x, "y": y, "to_x": to_x, "to_y": to_y, "duration": duration}
    if kind == "type":
        text = str(action["text"])
        if len(text) > 2000:
            raise ValueError("单次输入不能超过 2000 个字符")
        backend.write(text, interval=0.01)
        return {"action": kind, "characters": len(text)}
    if kind == "press":
        key = str(action["key"]).lower()
        allowed = {"enter", "tab", "esc", "escape", "backspace", "delete", "space", "up", "down", "left", "right", "home", "end", "pageup", "pagedown", "f1", "f2", "f3", "f4", "f5", "f6", "f7", "f8", "f9", "f10", "f11", "f12"}
        if key not in allowed and not (len(key) == 1 and key.isalnum()):
            raise ValueError("按键不在允许列表中")
        backend.press(key)
        return {"action": kind, "key": key}
    if kind == "hotkey":
        keys = [str(key).lower() for key in action["keys"]]
        allowed = {"ctrl", "control", "alt", "shift", "cmd", "command", "win", "windows", "enter", "tab", "esc", "escape", "backspace", "delete", "space", "up", "down", "left", "right", "home", "end", "pageup", "pagedown", "f1", "f2", "f3", "f4", "f5", "f6", "f7", "f8", "f9", "f10", "f11", "f12"}
        if len(keys) < 2 or len(keys) > 4 or len(set(keys)) != len(keys):
            raise ValueError("组合键需要 2 到 4 个不同按键")
        if any(key not in allowed and not (len(key) == 1 and key.isalnum()) for key in keys):
            raise ValueError("组合键包含不允许的按键")
        if not any(key in {"ctrl", "control", "alt", "shift", "cmd", "command", "win", "windows"} for key in keys[:-1]):
            raise ValueError("组合键必须以修饰键开头")
        backend.hotkey(*keys)
        return {"action": kind, "keys": keys}
    raise ValueError("不支持的本地桌面操作")
