import json

from fastapi.testclient import TestClient

from apps.server.opaa.main import app
from core.model_gateway.adapters import decode_responses_message, responses_input


def test_responses_adapter_translates_tools_and_outputs():
    arguments = json.dumps({"path": "x"})
    tool_result = json.dumps({"ok": True})
    instructions, items = responses_input([
        {"role": "system", "content": "instructions"},
        {"role": "user", "content": "write a file"},
        {"role": "assistant", "content": None, "tool_calls": [{"id": "call-1", "function": {"name": "workspace_write", "arguments": arguments}}]},
        {"role": "tool", "content": tool_result, "tool_call_id": "call-1"},
    ])
    assert instructions == "instructions"
    assert items[1]["type"] == "function_call"
    assert items[2] == {"type": "function_call_output", "call_id": "call-1", "output": tool_result}
    decoded = decode_responses_message({"output": [{"type": "message", "content": [{"type": "output_text", "text": "done"}]}, {"type": "function_call", "call_id": "c2", "name": "workspace_read", "arguments": "{}"}]})
    assert decoded["content"] == "done"
    assert decoded["tool_calls"][0]["function"]["name"] == "workspace_read"


def test_responses_input_converts_user_screenshot_to_input_image():
    _, items = responses_input([{"role": "user", "content": [{"type": "text", "text": "看屏幕"}, {"type": "image_url", "image_url": {"url": "data:image/png;base64,abc"}}]}])
    assert items == [{"role": "user", "content": [{"type": "input_text", "text": "看屏幕"}, {"type": "input_image", "image_url": "data:image/png;base64,abc"}]}]


def test_openai_preset_uses_responses_api(tmp_path, monkeypatch):
    monkeypatch.setattr("apps.server.opaa.main.ROOT", tmp_path)
    monkeypatch.setattr("apps.server.opaa.main.DB_PATH", tmp_path / "state" / "opaa.db")
    monkeypatch.setattr("apps.server.opaa.main.WORKSPACE_ROOT", tmp_path / "workspaces")
    requests = []

    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {"output": [{"type": "message", "content": [{"type": "output_text", "text": "Responses API 正常。"}]}]}

    class FakeClient:
        def __init__(self, **_kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return None

        async def post(self, url, **kwargs):
            requests.append((url, kwargs["json"]))
            return FakeResponse()

    monkeypatch.setattr("apps.server.opaa.main.httpx.AsyncClient", FakeClient)
    with TestClient(app) as client:
        agent = client.post("/api/agents", json={"name": "responses-agent"}).json()
        provider = client.post("/api/providers", json={"preset_id": "openai", "endpoint": "https://api.openai.com/v1", "api_key": "test", "model": "gpt-6.3-astra", "capabilities": ["chat"]}).json()
        assert provider["api_format"] == "responses"
        client.post(f"/api/agents/{agent['id']}/lifecycle/start")
        reply = client.post(f"/api/agents/{agent['id']}/chat", json={"provider_id": provider["provider_id"], "message": "测试"})
    assert reply.status_code == 200
    assert reply.json()["content"] == "Responses API 正常。"
    assert requests[0][0].endswith("/responses")
    assert requests[0][1]["input"] == [{"role": "user", "content": "测试"}]
