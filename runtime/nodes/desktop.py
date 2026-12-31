"""经过授权的本机桌面读取与操作。

除截图和鼠标键盘外，macOS 还通过 Accessibility API 提供 read_screen/click_text，
让不支持图片输入的模型也能读懂当前窗口。所有点击坐标使用逻辑屏幕坐标。
"""

from __future__ import annotations

import base64
import ctypes
import io
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any


class DesktopUnavailable(RuntimeError):
    """桌面自动化依赖、权限或图形会话不可用。"""


SCREEN_PERMISSION_HINT = "未授予「屏幕录制」权限：打开 系统设置 → 隐私与安全性 → 屏幕录制与系统音频，打开 OPA 的开关，然后重新打开 OPA。"
ACCESSIBILITY_PERMISSION_HINT = "未授予「辅助功能」权限：打开 系统设置 → 隐私与安全性 → 辅助功能，打开 OPA 的开关后重试。"


def macos_permission_state() -> tuple[bool | None, bool | None]:
    if sys.platform != "darwin":
        return None, None
    try:
        import Quartz
    except Exception:
        return None, None

    def preflight(name: str) -> bool | None:
        func = getattr(Quartz, name, None)
        if func is None:
            return None
        try:
            return bool(func())
        except Exception:
            return None

    return preflight("CGPreflightScreenCaptureAccess"), preflight("CGPreflightPostEventAccess")


def request_macos_permissions() -> dict[str, Any]:
    """主动请求 macOS 权限，并打开对应系统设置页（只由用户明确点击触发）。"""
    if sys.platform != "darwin":
        return {"requested": False, "message": "当前系统不需要 macOS 权限设置"}
    try:
        import Quartz
        if hasattr(Quartz, "CGRequestScreenCaptureAccess"):
            Quartz.CGRequestScreenCaptureAccess()
        if hasattr(Quartz, "CGRequestPostEventAccess"):
            Quartz.CGRequestPostEventAccess()
    except Exception:
        pass
    screen, control = macos_permission_state()
    pane = "Privacy_ScreenCapture" if screen is False else "Privacy_Accessibility"
    try:
        subprocess.Popen(["/usr/bin/open", f"x-apple.systempreferences:com.apple.preference.security?{pane}"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        pass
    return {"requested": True, "screen_recording": screen, "accessibility": control, "message": "已请求权限并打开系统设置；打开 OPA 的开关后，请退出并重新打开 OPA。"}


def _require_permission(kind: str) -> None:
    screen_ok, control_ok = macos_permission_state()
    if kind == "screenshot":
        if screen_ok is False:
            raise DesktopUnavailable(SCREEN_PERMISSION_HINT)
    else:
        if control_ok is False:
            raise DesktopUnavailable(ACCESSIBILITY_PERMISSION_HINT)


def _backend() -> Any:
    try:
        import pyautogui
        pyautogui.FAILSAFE = False
        pyautogui.PAUSE = 0.08
    except ImportError as exc:
        raise DesktopUnavailable("未安装桌面依赖；请重新安装 OPA 或执行 pip install -e '.[desktop]'") from exc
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
    screen_ok, control_ok = macos_permission_state()
    missing = []
    if screen_ok is False:
        missing.append("截图需要「屏幕录制」权限")
    if control_ok is False:
        missing.append("读屏和控制需要「辅助功能」权限")
    if missing:
        return "桌面依赖与图形会话基础检测通过；" + "；".join(missing) + "。可在下方一键打开系统设置。"
    return "桌面依赖与图形会话基础检测通过；系统辅助功能和屏幕录制权限已就绪"


# ---- macOS Accessibility：通过 ctypes 调用系统 C API，避免额外依赖 ----

_AX = None
_CF = None


def _ax_libraries():
    global _AX, _CF
    if sys.platform != "darwin":
        raise DesktopUnavailable("read_screen / click_text 目前支持 macOS；其他系统请使用 screenshot")
    if _AX is None:
        _AX = ctypes.CDLL("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
        _CF = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        _AX.AXUIElementCreateApplication.argtypes = [ctypes.c_int]
        _AX.AXUIElementCreateApplication.restype = ctypes.c_void_p
        _AX.AXUIElementCopyAttributeValue.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
        _AX.AXUIElementCopyAttributeValue.restype = ctypes.c_int
        _AX.AXUIElementPerformAction.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        _AX.AXUIElementPerformAction.restype = ctypes.c_int
        _AX.AXValueGetValue.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p]
        _AX.AXValueGetValue.restype = ctypes.c_bool
        _CF.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
        _CF.CFStringCreateWithCString.restype = ctypes.c_void_p
        _CF.CFRelease.argtypes = [ctypes.c_void_p]
        _CF.CFRetain.argtypes = [ctypes.c_void_p]
        _CF.CFRetain.restype = ctypes.c_void_p
    return _AX, _CF


def _cfstring(text: str) -> ctypes.c_void_p:
    _, cf = _ax_libraries()
    return cf.CFStringCreateWithCString(None, text.encode("utf-8"), 0x08000100)


def _retain(ref: Any) -> Any:
    if ref:
        _ax_libraries()[1].CFRetain(ctypes.c_void_p(ref))
    return ref


def _release(ref: Any) -> None:
    if ref:
        try:
            _ax_libraries()[1].CFRelease(ctypes.c_void_p(ref))
        except Exception:
            pass


def _pyobjc(ref: Any) -> Any:
    if not ref:
        return None
    try:
        import objc
        return objc.objc_object(c_void_p=ref)
    except Exception:
        return None


def _ax_value(element: Any, attribute: str) -> Any:
    ax, _ = _ax_libraries()
    name = _cfstring(attribute)
    result = ctypes.c_void_p()
    try:
        code = ax.AXUIElementCopyAttributeValue(ctypes.c_void_p(element), name, ctypes.byref(result))
        if code != 0 or not result.value:
            return None
        ref = result.value
        obj = _pyobjc(ref)
        if attribute in {"AXPosition", "AXSize"}:
            class Point(ctypes.Structure):
                _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]
            class Size(ctypes.Structure):
                _fields_ = [("width", ctypes.c_double), ("height", ctypes.c_double)]
            value_type = 1 if attribute == "AXPosition" else 2  # kAXValueCGPointType / CGSizeType
            storage = Point() if value_type == 1 else Size()
            if ax.AXValueGetValue(ctypes.c_void_p(ref), value_type, ctypes.byref(storage)):
                return [storage.x, storage.y] if value_type == 1 else [storage.width, storage.height]
            return None
        if obj is not None:
            if isinstance(obj, str):
                return str(obj)
            try:
                return list(obj)
            except TypeError:
                return str(obj)
        return str(ref)
    finally:
        _release(name)
        if result.value:
            _release(result.value)


def _ax_text(element: Any, attribute: str) -> str:
    value = _ax_value(element, attribute)
    return str(value).strip()[:180] if value is not None and not isinstance(value, (list, dict)) else ""


def _ax_press(element: Any) -> bool:
    ax, _ = _ax_libraries()
    action = _cfstring("AXPress")
    try:
        return ax.AXUIElementPerformAction(ctypes.c_void_p(element), action) == 0
    finally:
        _release(action)


def _frontmost_app() -> dict[str, Any]:
    if sys.platform != "darwin":
        return {}
    try:
        import AppKit
        app = AppKit.NSWorkspace.sharedWorkspace().frontmostApplication()
        if app is None:
            return {}
        return {"name": str(app.localizedName() or ""), "pid": int(app.processIdentifier()), "bundle_id": str(app.bundleIdentifier() or "")}
    except Exception:
        return {}


def _ax_tree(max_elements: int = 500) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    ax, _ = _ax_libraries()
    app_info = _frontmost_app()
    if not app_info.get("pid"):
        return app_info, []
    root = ax.AXUIElementCreateApplication(int(app_info["pid"]))
    if not root:
        return app_info, []
    elements: list[dict[str, Any]] = []
    visited: set[int] = set()

    def walk(ref: Any, depth: int = 0) -> None:
        if not ref or len(elements) >= max_elements or len(visited) >= 1600 or depth > 14 or ref in visited:
            return
        visited.add(ref)
        role = _ax_text(ref, "AXRole")
        important_roles = {"AXApplication", "AXWindow", "AXButton", "AXTextField", "AXTextArea", "AXCheckBox", "AXRadioButton", "AXPopUpButton", "AXMenuItem", "AXLink", "AXStaticText", "AXHeading", "AXTab", "AXSlider", "AXComboBox", "AXSearchField"}
        if role not in important_roles:
            children = _ax_value(ref, "AXChildren") or []
            if not isinstance(children, list):
                children = [children]
            for child in children:
                if hasattr(child, "__c_void_p__"):
                    pointer = child.__c_void_p__()
                    child_ref = int(pointer.value) if isinstance(pointer, ctypes.c_void_p) else int(pointer)
                    walk(child_ref, depth + 1)
            return
        title = _ax_text(ref, "AXTitle")
        description = _ax_text(ref, "AXDescription")
        value = _ax_text(ref, "AXValue")
        position = _ax_value(ref, "AXPosition") or []
        size = _ax_value(ref, "AXSize") or []
        if role and (title or description or value or role in {"AXButton", "AXTextField", "AXTextArea", "AXCheckBox", "AXRadioButton", "AXPopUpButton", "AXMenuItem", "AXLink", "AXStaticText"}):
            item: dict[str, Any] = {"role": role, "ref": _retain(ref)}
            if title:
                item["title"] = title
            if description and description != title:
                item["description"] = description
            if value and value != title:
                item["value"] = value
            if len(position) == 2 and len(size) == 2:
                item["x"] = round(position[0] + size[0] / 2)
                item["y"] = round(position[1] + size[1] / 2)
                item["bounds"] = [round(v) for v in (*position, *size)]
            elements.append(item)
        children = _ax_value(ref, "AXChildren") or []
        if not isinstance(children, list):
            children = [children]
        for child in children:
            if hasattr(child, "__c_void_p__"):
                pointer = child.__c_void_p__()
                child_ref = int(pointer.value) if isinstance(pointer, ctypes.c_void_p) else int(pointer)
            else:
                child_ref = None
            if child_ref is None:
                continue
            walk(child_ref, depth + 1)

    try:
        walk(root)
    finally:
        _release(root)
    return app_info, elements


def _public_element(item: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in item.items() if key != "ref"}


def _release_elements(elements: list[dict[str, Any]]) -> None:
    for item in elements:
        _release(item.get("ref"))


def read_screen_text() -> dict[str, Any]:
    app, elements = _ax_tree()
    try:
        public = [_public_element(item) for item in elements[:350]]
        backend = _backend()
        width, height = backend.size()
        return {
            "action": "read_screen",
            "frontmost_app": app,
            "screen_width": width,
            "screen_height": height,
            "coordinate_system": "逻辑屏幕坐标；click 的 x/y 直接使用元素中心坐标",
            "element_count": len(public),
            "elements": public,
            "hint": "优先用 click_text 点击按钮/菜单文字；找不到时再按 read_screen 返回的 x/y 点击。",
        }
    finally:
        _release_elements(elements)


def click_screen_text(text: str) -> dict[str, Any]:
    needle = str(text).strip().lower()
    if not needle:
        raise ValueError("click_text 需要目标文字")
    app, elements = _ax_tree()
    try:
        candidates = []
        for item in elements:
            labels = [str(item.get(key) or "") for key in ("title", "description", "value")]
            bounds = item.get("bounds") or []
            visible = "x" in item and "y" in item and len(bounds) == 4 and bounds[2] > 0 and bounds[3] > 0
            if not visible:
                continue
            if any(needle == label.strip().lower() or needle in label.strip().lower() for label in labels if label):
                exact = any(needle == label.strip().lower() for label in labels if label)
                candidates.append((item, exact))
        if not candidates:
            raise ValueError(f"没有找到包含“{text}”的可见可访问控件；请重新 read_screen，或使用截图坐标")
        candidates.sort(key=lambda pair: (not pair[1], 0 if pair[0].get("role") in {"AXButton", "AXMenuItem", "AXLink", "AXRadioButton", "AXCheckBox"} else 1, len(str(pair[0].get("title") or pair[0].get("description") or pair[0].get("value") or ""))))
        target = candidates[0][0]
        pressed = _ax_press(target["ref"])
        if not pressed and "x" in target and "y" in target:
            backend = _backend()
            backend.click(x=int(target["x"]), y=int(target["y"]))
        elif not pressed:
            raise ValueError(f"找到了“{text}”，但控件不支持直接点击，且没有可用坐标")
        return {"action": "click_text", "text": text, "frontmost_app": app, "matched": _public_element(target), "method": "accessibility" if pressed else "coordinates"}
    finally:
        _release_elements(elements)


def open_application(name: str) -> dict[str, Any]:
    name = name.strip()
    if not name:
        raise ValueError("应用名不能为空")
    if sys.platform == "darwin":
        completed = subprocess.run(["/usr/bin/open", "-a", name], capture_output=True, text=True, timeout=15)
        if completed.returncode != 0:
            raise ValueError("打不开应用：" + (completed.stderr or completed.stdout or name).strip()[:200])
    elif sys.platform == "win32":
        os.startfile(name)  # type: ignore[attr-defined]
    else:
        subprocess.Popen([name], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(0.5)
    return {"action": "open_app", "name": name, "frontmost_app": _frontmost_app()}


def _send_hotkey(backend: Any, keys: list[str]) -> None:
    if sys.platform != "darwin":
        backend.hotkey(*keys)
        return
    modifiers = [{"command": "command down", "ctrl": "control down", "control": "control down", "alt": "option down", "shift": "shift down"}[key] for key in keys[:-1]]
    key = keys[-1]
    using = "{" + ", ".join(modifiers) + "}"
    key_codes = {"enter": 36, "tab": 48, "escape": 53, "esc": 53, "space": 49, "backspace": 51, "delete": 51, "left": 123, "right": 124, "down": 125, "up": 126, "home": 115, "end": 119, "pageup": 116, "pagedown": 121, **{f"f{i}": code for i, code in enumerate([122, 120, 99, 118, 96, 97, 98, 100, 101, 109, 103, 111], start=1)}}
    if len(key) == 1 and key.isalnum():
        action = f'keystroke "{key}"'
    elif key in key_codes:
        action = f"key code {key_codes[key]}"
    else:
        raise ValueError("macOS 组合键包含不支持的按键")
    script = f'tell application "System Events" to {action} using {using}'
    try:
        completed = subprocess.run(["/usr/bin/osascript", "-e", script], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise DesktopUnavailable("无法发送 macOS 原生组合键；请检查 OPA 的辅助功能权限") from exc
    if completed.returncode != 0:
        raise DesktopUnavailable("macOS 组合键执行失败：" + (completed.stderr or "请检查辅助功能权限").strip()[:200])


def _type_unicode(backend: Any, text: str, clear: bool) -> str:
    modifier = "command" if sys.platform == "darwin" else "ctrl"
    time.sleep(0.12)  # 等待刚点击的文本框真正获得焦点，避免全选变成长按前的普通 a。
    if clear:
        _send_hotkey(backend, [modifier, "a"])
        time.sleep(0.08)
        backend.press("backspace")
        time.sleep(0.05)
    if sys.platform == "darwin":
        try:
            previous = subprocess.run(["/usr/bin/pbpaste"], capture_output=True, timeout=5).stdout
            subprocess.run(["/usr/bin/pbcopy"], input=text.encode("utf-8"), timeout=5, check=True)
            _send_hotkey(backend, [modifier, "v"])
            time.sleep(0.3)
            subprocess.run(["/usr/bin/pbcopy"], input=previous, timeout=5, check=True)
            return "clipboard_paste"
        except Exception:
            pass
    if text.isascii():
        backend.write(text, interval=0.01)
        return "keyboard"
    try:
        import pyperclip
        previous = pyperclip.paste()
        pyperclip.copy(text)
        _send_hotkey(backend, [modifier, "v"])
        time.sleep(0.15)
        pyperclip.copy(previous)
        return "clipboard_paste"
    except Exception as exc:
        raise DesktopUnavailable("输入非 ASCII 文本需要剪贴板支持；请重新安装完整 OPA 桌面依赖") from exc


def _normalize_key(key: str) -> str:
    aliases = {"return": "enter", "esc": "escape", "del": "delete", "cmd": "command", "super": "command", "option": "alt", "pgup": "pageup", "pgdn": "pagedown"}
    key = str(key).strip().lower()
    return aliases.get(key, key)


def perform_desktop_action(action: dict[str, Any]) -> dict[str, Any]:
    backend = _backend()
    kind = action.get("action")
    if kind == "wait":
        seconds = float(action.get("seconds") or action.get("duration") or 0.5)
        if not 0.1 <= seconds <= 5:
            raise ValueError("等待时间必须在 0.1 到 5 秒之间")
        time.sleep(seconds)
        return {"action": "wait", "seconds": seconds, "frontmost_app": _frontmost_app()}
    _require_permission("screenshot" if kind == "screenshot" else "control")
    if kind == "read_screen":
        return read_screen_text()
    if kind == "screenshot":
        image = backend.screenshot()
        screen_width, screen_height = backend.size()
        # Retina 截图常是逻辑坐标的 2 倍；统一缩到逻辑尺寸，避免模型把坐标翻倍。
        if (image.width, image.height) != (screen_width, screen_height) and screen_width > 0 and screen_height > 0:
            image = image.resize((screen_width, screen_height))
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        data = buffer.getvalue()
        if len(data) > 8 * 1024 * 1024:
            raise ValueError("桌面截图超过 8 MiB 限制")
        return {"mime_type": "image/png", "width": image.width, "height": image.height, "screen_width": screen_width, "screen_height": screen_height, "coordinate_system": "逻辑屏幕坐标，与截图宽高一致", "frontmost_app": _frontmost_app(), "image_base64": base64.b64encode(data).decode("ascii")}
    if kind == "open_app":
        return open_application(str(action.get("text") or ""))
    if kind == "click_text":
        return click_screen_text(str(action.get("text") or ""))
    if kind == "click":
        width, height = backend.size()
        x, y = int(action["x"]), int(action["y"])
        if not (0 <= x < width and 0 <= y < height):
            raise ValueError(f"点击坐标超出当前逻辑屏幕范围（{width}×{height}）")
        backend.click(x=x, y=y, clicks=1)
        return {"action": kind, "x": x, "y": y, "frontmost_app": _frontmost_app()}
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
        method = _type_unicode(backend, text, bool(action.get("clear", False)))
        return {"action": kind, "characters": len(text), "method": method, "clear": bool(action.get("clear", False))}
    if kind == "press":
        key = _normalize_key(str(action["key"]))
        allowed = {"enter", "tab", "esc", "escape", "backspace", "delete", "space", "up", "down", "left", "right", "home", "end", "pageup", "pagedown", "f1", "f2", "f3", "f4", "f5", "f6", "f7", "f8", "f9", "f10", "f11", "f12"}
        if key not in allowed and not (len(key) == 1 and key.isalnum()):
            raise ValueError("按键不在允许列表中")
        backend.press(key)
        return {"action": kind, "key": key}
    if kind == "hotkey":
        keys = [_normalize_key(str(key)) for key in action["keys"]]
        allowed = {"ctrl", "control", "alt", "shift", "cmd", "command", "win", "windows", "enter", "tab", "esc", "escape", "backspace", "delete", "space", "up", "down", "left", "right", "home", "end", "pageup", "pagedown", "f1", "f2", "f3", "f4", "f5", "f6", "f7", "f8", "f9", "f10", "f11", "f12"}
        if len(keys) < 2 or len(keys) > 4 or len(set(keys)) != len(keys):
            raise ValueError("组合键需要 2 到 4 个不同按键")
        if any(key not in allowed and not (len(key) == 1 and key.isalnum()) for key in keys):
            raise ValueError("组合键包含不允许的按键")
        if not any(key in {"ctrl", "control", "alt", "shift", "command", "win", "windows"} for key in keys[:-1]):
            raise ValueError("组合键必须以修饰键开头")
        _send_hotkey(backend, keys)
        return {"action": kind, "keys": keys}
    raise ValueError("不支持的本地桌面操作")
