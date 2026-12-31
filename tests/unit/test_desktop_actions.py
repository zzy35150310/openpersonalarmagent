import base64
import json
import sys
from types import SimpleNamespace

from fastapi.testclient import TestClient

from apps.server.opaa.main import app
from runtime.nodes import desktop
from runtime.nodes.desktop import perform_desktop_action


def test_desktop_backend_limits_actions_and_encodes_screenshot(monkeypatch):
    calls = []

    class Image:
        width = 4
        height = 3

        def save(self, buffer, format):
            assert format == "PNG"
            buffer.write(b"png-data")

    backend = SimpleNamespace(
        size=lambda: (4, 3), screenshot=lambda: Image(),
        click=lambda **kwargs: calls.append(("click", kwargs)),
        moveTo=lambda *args: calls.append(("move", args)),
        scroll=lambda *args, **kwargs: calls.append(("scroll", args, kwargs)),
        dragTo=lambda *args, **kwargs: calls.append(("drag", args, kwargs)),
        write=lambda text, interval: calls.append(("write", text)),
        press=lambda key: calls.append(("press", key)),
        hotkey=lambda *keys: calls.append(("hotkey", keys)),
    )
    monkeypatch.setitem(sys.modules, "pyautogui", backend)
    monkeypatch.setattr(desktop, "_send_hotkey", lambda _backend, keys: calls.append(("hotkey", tuple(keys))))
    screenshot = perform_desktop_action({"action": "screenshot"})
    assert base64.b64decode(screenshot["image_base64"]) == b"png-data"
    assert perform_desktop_action({"action": "click", "x": 1, "y": 2})["action"] == "click"
    assert perform_desktop_action({"action": "type", "text": "hello"})["characters"] == 5
    assert perform_desktop_action({"action": "press", "key": "enter"})["key"] == "enter"
    assert perform_desktop_action({"action": "scroll", "x": 1, "y": 2, "amount": -4})["amount"] == -4
    assert perform_desktop_action({"action": "drag", "x": 0, "y": 0, "to_x": 3, "to_y": 2})["action"] == "drag"
    assert perform_desktop_action({"action": "hotkey", "keys": ["ctrl", "l"]})["keys"] == ["ctrl", "l"]
    try:
        perform_desktop_action({"action": "click", "x": 4, "y": 0})
    except ValueError as exc:
        assert "屏幕范围" in str(exc)
    else:
        raise AssertionError("out-of-bounds click was accepted")
    try:
        perform_desktop_action({"action": "press", "key": "win+r"})
    except ValueError as exc:
        assert "允许列表" in str(exc)
    else:
        raise AssertionError("unapproved key was accepted")
    for action, expected in [
        ({"action": "scroll", "x": 1, "y": 2, "amount": 1001}, "滚动幅度"),
        ({"action": "hotkey", "keys": ["a", "b"]}, "修饰键"),
        ({"action": "hotkey", "keys": ["ctrl", "not-a-key"]}, "不允许"),
    ]:
        try:
            perform_desktop_action(action)
        except ValueError as exc:
            assert expected in str(exc)
        else:
            raise AssertionError(f"invalid desktop action was accepted: {action}")
    assert calls[0] == ("click", {"x": 1, "y": 2, "clicks": 1})
    assert calls[-1] == ("hotkey", ("ctrl", "l"))


def test_desktop_status_explains_runtime_readiness(monkeypatch):
    monkeypatch.setattr(desktop, "_backend", lambda: SimpleNamespace(size=lambda: (4, 3)))
    assert desktop.desktop_available()
    assert "基础检测通过" in desktop.desktop_status()
    monkeypatch.setattr(desktop, "_backend", lambda: SimpleNamespace(size=lambda: (0, 0)))
    assert not desktop.desktop_available()
    assert desktop.desktop_status() == "图形会话没有可用屏幕"


def test_desktop_permission_is_enforced_and_routes_only_to_local(tmp_path, monkeypatch):
    monkeypatch.setattr("apps.server.opaa.main.ROOT", tmp_path)
    monkeypatch.setattr("apps.server.opaa.main.DB_PATH", tmp_path / "state" / "opaa.db")
    monkeypatch.setattr("apps.server.opaa.main.WORKSPACE_ROOT", tmp_path / "workspaces")
    with TestClient(app) as client:
        denied = client.post("/api/agents", json={"name": "denied-desktop"}).json()
        denied_result = client.post(f"/api/agents/{denied['id']}/node-tasks", json={"task_type": "desktop", "instruction": json.dumps({"action": "screenshot"})})
        assert denied_result.status_code == 403

        agent = client.post("/api/agents", json={"name": "desktop-agent", "node_preference": "cloud", "permissions": {"workspace.read": True, "desktop.view": True, "desktop.control": True}}).json()
        code = client.post("/api/nodes/pairing-codes").json()["pairing_code"]
        paired = client.post("/api/nodes/pair", json={"pairing_code": code, "report": {"node_type": "local", "operating_system": "darwin", "architecture": "arm64", "capabilities": ["desktop.view", "desktop.control"], "desktop_status": "桌面依赖与图形会话基础检测通过", "workspace_ids": [agent["workspace"]]}}).json()
        listed = client.get("/api/nodes").json()
        assert listed[0]["desktop_status"] == "桌面依赖与图形会话基础检测通过"
        created = client.post(f"/api/agents/{agent['id']}/node-tasks", json={"task_type": "desktop", "instruction": json.dumps({"action": "scroll", "x": 20, "y": 10, "amount": -3})})
        assert created.status_code == 200
        assert created.json()["node_preference"] == "local"
        assert created.json()["node_id"] == paired["node_id"]
        assert created.json()["required_capabilities"] == ["desktop.control"]
        claimed = client.get(f"/api/nodes/{paired['node_id']}/tasks/next", headers={"X-Node-Token": paired["node_token"]}).json()
        assert json.loads(claimed["instruction"]) == {"action": "scroll", "x": 20, "y": 10, "amount": -3}


def test_click_text_ignores_invisible_menu_items(monkeypatch):
    invisible = {"role": "AXMenuItem", "title": "系统设置", "ref": 11, "x": 0, "y": 0, "bounds": [0, 0, 0, 0]}
    visible = {"role": "AXButton", "description": "设置", "ref": 22, "x": 50, "y": 60, "bounds": [30, 40, 40, 40]}
    monkeypatch.setattr(desktop, "_ax_tree", lambda: ({"name": "OPA"}, [invisible, visible]))
    monkeypatch.setattr(desktop, "_release_elements", lambda _items: None)
    pressed = []
    monkeypatch.setattr(desktop, "_ax_press", lambda ref: pressed.append(ref) or True)
    result = desktop.click_screen_text("设置")
    assert result["matched"]["description"] == "设置"
    assert pressed == [22]


def test_macos_hotkey_uses_native_system_events(monkeypatch):
    monkeypatch.setattr(desktop.sys, "platform", "darwin")
    calls = []
    monkeypatch.setattr(desktop.subprocess, "run", lambda command, **kwargs: calls.append(command) or SimpleNamespace(returncode=0, stderr=""))
    desktop._send_hotkey(None, ["command", "v"])
    assert calls[0][0] == "/usr/bin/osascript"
    assert 'keystroke "v" using {command down}' in calls[0][-1]
