import base64
import json
import sys
from types import SimpleNamespace

from fastapi.testclient import TestClient

from apps.server.opaa.main import app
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
        write=lambda text, interval: calls.append(("write", text)),
        press=lambda key: calls.append(("press", key)),
    )
    monkeypatch.setitem(sys.modules, "pyautogui", backend)
    screenshot = perform_desktop_action({"action": "screenshot"})
    assert base64.b64decode(screenshot["image_base64"]) == b"png-data"
    assert perform_desktop_action({"action": "click", "x": 1, "y": 2})["action"] == "click"
    assert perform_desktop_action({"action": "type", "text": "hello"})["characters"] == 5
    assert perform_desktop_action({"action": "press", "key": "enter"})["key"] == "enter"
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
    assert calls[0] == ("click", {"x": 1, "y": 2, "clicks": 1})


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
        paired = client.post("/api/nodes/pair", json={"pairing_code": code, "report": {"node_type": "local", "operating_system": "darwin", "architecture": "arm64", "capabilities": ["desktop.view", "desktop.control"], "workspace_ids": [agent["workspace"]]}}).json()
        created = client.post(f"/api/agents/{agent['id']}/node-tasks", json={"task_type": "desktop", "instruction": json.dumps({"action": "click", "x": 20, "y": 10})})
        assert created.status_code == 200
        assert created.json()["node_preference"] == "local"
        assert created.json()["node_id"] == paired["node_id"]
        assert created.json()["required_capabilities"] == ["desktop.control"]
        claimed = client.get(f"/api/nodes/{paired['node_id']}/tasks/next", headers={"X-Node-Token": paired["node_token"]}).json()
        assert json.loads(claimed["instruction"]) == {"action": "click", "x": 20, "y": 10}

