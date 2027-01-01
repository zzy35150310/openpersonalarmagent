import json
import stat

from fastapi.testclient import TestClient

from apps.server.opaa.main import app
from core.model_gateway.adapters import ChatStreamAccumulator


def _patch_root(monkeypatch, tmp_path):
    monkeypatch.setattr("apps.server.opaa.main.ROOT", tmp_path)
    monkeypatch.setattr("apps.server.opaa.main.DB_PATH", tmp_path / "state" / "opaa.db")
    monkeypatch.setattr("apps.server.opaa.main.WORKSPACE_ROOT", tmp_path / "workspaces")


def test_provider_configuration_persists_across_restart_without_exposing_key(tmp_path, monkeypatch):
    _patch_root(monkeypatch, tmp_path)
    with TestClient(app) as client:
        created = client.post(
            "/api/providers",
            json={
                "preset_id": "custom",
                "endpoint": "http://127.0.0.1:11434/v1",
                "api_key": "secret-key-value",
                "model": "qwen3:0.6b",
                "capabilities": ["chat", "tool_calls", "stream"],
            },
        )
        assert created.status_code == 200
        provider_id = created.json()["provider_id"]
        assert created.json()["secret_storage"] == "local_file_0600"
    secret_file = tmp_path / "state" / "providers.json"
    assert secret_file.is_file()
    mode = stat.S_IMODE(secret_file.stat().st_mode)
    assert mode == 0o600
    with TestClient(app) as client:  # 模拟服务重启
        listed = client.get("/api/providers").json()
        assert [item["provider_id"] for item in listed] == [provider_id]
        assert listed[0]["model"] == "qwen3:0.6b"
        assert "api_key" not in listed[0]
        assert client.delete(f"/api/providers/{provider_id}").status_code == 200
        assert client.get("/api/providers").json() == []
        assert client.delete(f"/api/providers/{provider_id}").status_code == 404
    assert json.loads(secret_file.read_text(encoding="utf-8")) == []


class _FakeResponse:
    def __init__(self, data):
        self.data = data

    def raise_for_status(self):
        return None

    def json(self):
        return self.data


class _FakeStreamResponse:
    def __init__(self, lines):
        self.lines = lines

    def raise_for_status(self):
        return None

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return None

    async def aiter_lines(self):
        for line in self.lines:
            yield line


class _FakeClient:
    def __init__(self, **_kwargs):
        """非流式 chat 与流式 stream 共用的假模型客户端。"""
        self.mode = _FakeClient.mode
        self.calls = _FakeClient.calls

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return None

    async def post(self, _url, **kwargs):
        self.calls.append(kwargs["json"])
        if self.mode == "history":
            return _FakeResponse({"choices": [{"message": {"role": "assistant", "content": "历史对话回复"}}]})
        raise AssertionError("unexpected non-stream request")

    def stream(self, method, _url, **kwargs):
        assert method == "POST"
        self.calls.append(kwargs["json"])
        if self.mode != "stream":
            raise AssertionError("unexpected stream request")
        if len(self.calls) == 1:
            lines = [
                'data: {"choices":[{"delta":{"content":"好的，"}}]}',
                'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"call-stream-1","type":"function","function":{"name":"workspace_write","arguments":"{\\"path\\":\\"streamed.txt\\",\\"content\\":"}}]}}]}',
                'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"function":{"arguments":"\\"来自流式调用\\"}"}}]}}]}',
                "data: [DONE]",
            ]
        else:
            lines = [
                'data: {"choices":[{"delta":{"content":"写入"}}]}',
                'data: {"choices":[{"delta":{"content":"完成。"}}]}',
                "data: [DONE]",
            ]
        return _FakeStreamResponse(lines)


def test_history_endpoint_and_streaming_chat_with_tool_call(tmp_path, monkeypatch):
    _patch_root(monkeypatch, tmp_path)
    _FakeClient.mode = "history"
    _FakeClient.calls = []
    monkeypatch.setattr("apps.server.opaa.main.httpx.AsyncClient", _FakeClient)
    with TestClient(app) as client:
        agent = client.post("/api/agents", json={"name": "history-agent", "approval_policy": "full", "permissions": {"workspace.read": True, "workspace.write": True}}).json()
        provider = client.post("/api/providers", json={"preset_id": "custom", "endpoint": "https://models.example/v1", "api_key": "k", "model": "chat-model", "capabilities": ["chat"]}).json()
        client.post(f"/api/agents/{agent['id']}/lifecycle/start")
        reply = client.post(f"/api/agents/{agent['id']}/chat", json={"message": "记住这句话", "provider_id": provider["provider_id"]})
        assert reply.status_code == 200
        assert reply.json()["content"] == "历史对话回复"
        messages = client.get(f"/api/agents/{agent['id']}/messages").json()
        assert [(item["role"], item["content"]) for item in messages] == [("user", "记住这句话"), ("assistant", "历史对话回复")]
        cleared = client.delete(f"/api/agents/{agent['id']}/messages")
        assert cleared.status_code == 200
        assert client.get(f"/api/agents/{agent['id']}/messages").json() == []

        # 流式 provider：工具调用参数分片累积，工具仍按权限执行
        _FakeClient.mode = "stream"
        _FakeClient.calls = []
        stream_provider = client.post("/api/providers", json={"preset_id": "custom", "endpoint": "https://models.example/v1", "api_key": "k", "model": "stream-model", "capabilities": ["chat", "tool_calls", "stream"]}).json()
        streamed = client.post(f"/api/agents/{agent['id']}/chat", json={"message": "写个文件", "provider_id": stream_provider["provider_id"]})
        assert streamed.status_code == 200
        assert streamed.json()["content"] == "写入完成。"
        assert _FakeClient.calls[0]["stream"] is True
        assert any(message["role"] == "tool" for message in _FakeClient.calls[1]["messages"])
        assert (tmp_path / "workspaces" / agent["workspace"] / "streamed.txt").read_text(encoding="utf-8") == "来自流式调用"


def test_chat_stream_accumulator_merges_text_and_split_tool_calls():
    accumulator = ChatStreamAccumulator()
    assert accumulator.feed(json.dumps({"choices": [{"delta": {"content": "你"}}]})) == "你"
    assert accumulator.feed(json.dumps({"choices": [{"delta": {"content": "好"}}]})) == "好"
    accumulator.feed(json.dumps({"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "c1", "type": "function", "function": {"name": "workspace_read", "arguments": "{\"pa"}}]}}]}))
    accumulator.feed(json.dumps({"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": "th\":\"a.txt\"}"}}]}}]}))
    assert accumulator.feed("[DONE]") == ""
    assert accumulator.done is True
    message = accumulator.message()
    assert message["content"] == "你好"
    assert message["tool_calls"] == [{"id": "c1", "type": "function", "function": {"name": "workspace_read", "arguments": "{\"path\":\"a.txt\"}"}}]


def test_memories_crud_and_prompt_injection(tmp_path, monkeypatch):
    _patch_root(monkeypatch, tmp_path)
    captured = []

    class MemoryFakeClient:
        def __init__(self, **_kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return None

        async def post(self, _url, **kwargs):
            captured.append(kwargs["json"])
            return _FakeResponse({"choices": [{"message": {"role": "assistant", "content": "记住了"}}]})

    monkeypatch.setattr("apps.server.opaa.main.httpx.AsyncClient", MemoryFakeClient)
    with TestClient(app) as client:
        agent = client.post("/api/agents", json={"name": "memory-agent"}).json()
        created = client.post(f"/api/agents/{agent['id']}/memories", json={"content": "用户偏好中文回复"}).json()
        assert created["content"] == "用户偏好中文回复"
        assert [item["id"] for item in client.get(f"/api/agents/{agent['id']}/memories").json()] == [created["id"]]
        provider = client.post("/api/providers", json={"preset_id": "custom", "endpoint": "https://models.example/v1", "api_key": "k", "model": "m", "capabilities": ["chat"]}).json()
        client.post(f"/api/agents/{agent['id']}/lifecycle/start")
        reply = client.post(f"/api/agents/{agent['id']}/chat", json={"message": "你好", "provider_id": provider["provider_id"]})
        assert reply.status_code == 200
        assert "用户偏好中文回复" in captured[0]["messages"][0]["content"]
        assert client.delete(f"/api/agents/{agent['id']}/memories/{created['id']}").status_code == 200
        assert client.get(f"/api/agents/{agent['id']}/memories").json() == []
        assert client.delete(f"/api/agents/{agent['id']}/memories/{created['id']}").status_code == 404


def test_memory_save_tool_call_persists_memory(tmp_path, monkeypatch):
    _patch_root(monkeypatch, tmp_path)
    calls = []

    class SaveMemoryFakeClient:
        def __init__(self, **_kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return None

        async def post(self, _url, **kwargs):
            calls.append(kwargs["json"])
            if len(calls) == 1:
                return _FakeResponse({"choices": [{"message": {"role": "assistant", "content": None, "tool_calls": [{"id": "mem-1", "type": "function", "function": {"name": "memory_save", "arguments": json.dumps({"content": "项目代号是 OPAA"})}}]}}]})
            return _FakeResponse({"choices": [{"message": {"role": "assistant", "content": "已记住项目代号。"}}]})

    monkeypatch.setattr("apps.server.opaa.main.httpx.AsyncClient", SaveMemoryFakeClient)
    with TestClient(app) as client:
        agent = client.post("/api/agents", json={"name": "memory-tool-agent", "approval_policy": "full"}).json()
        provider = client.post("/api/providers", json={"preset_id": "custom", "endpoint": "https://models.example/v1", "api_key": "k", "model": "m", "capabilities": ["chat", "tool_calls"]}).json()
        client.post(f"/api/agents/{agent['id']}/lifecycle/start")
        reply = client.post(f"/api/agents/{agent['id']}/chat", json={"message": "请记住项目代号是 OPAA", "provider_id": provider["provider_id"]})
        assert reply.status_code == 200
        assert reply.json()["content"] == "已记住项目代号。"
        memories = client.get(f"/api/agents/{agent['id']}/memories").json()
        assert [item["content"] for item in memories] == ["项目代号是 OPAA"]
        assert any(message["role"] == "tool" for message in calls[1]["messages"])


def test_empty_model_reply_is_saved_only_once(tmp_path, monkeypatch):
    _patch_root(monkeypatch, tmp_path)

    class EmptyFakeClient:
        def __init__(self, **_kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return None

        async def post(self, _url, **_kwargs):
            return _FakeResponse({"choices": [{"message": {"role": "assistant", "content": ""}}]})

    monkeypatch.setattr("apps.server.opaa.main.httpx.AsyncClient", EmptyFakeClient)
    with TestClient(app) as client:
        agent = client.post("/api/agents", json={"name": "empty-reply-agent"}).json()
        provider = client.post("/api/providers", json={"preset_id": "custom", "endpoint": "https://models.example/v1", "api_key": "k", "model": "m", "capabilities": ["chat"]}).json()
        client.post(f"/api/agents/{agent['id']}/lifecycle/start")
        reply = client.post(f"/api/agents/{agent['id']}/chat", json={"message": "你好", "provider_id": provider["provider_id"]})
        assert reply.status_code == 200 and "空内容" in reply.json()["content"]
        messages = client.get(f"/api/agents/{agent['id']}/messages").json()
        assert [message["role"] for message in messages] == ["user", "assistant"]
        assert messages[-1]["content"] == reply.json()["content"]
