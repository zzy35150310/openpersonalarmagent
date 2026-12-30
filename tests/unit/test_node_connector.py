import asyncio
import json

from runtime.nodes import connector


def test_connector_keeps_node_token_in_restricted_state_file(tmp_path):
    path = tmp_path / "node.json"
    state = {"node_id": "node-1", "node_token": "secret"}
    connector.save_state(path, state)
    assert connector.read_state(path) == state
    assert path.stat().st_mode & 0o777 == 0o600


def test_connector_executes_only_mapped_workspace_command(tmp_path, monkeypatch):
    work = tmp_path / "workspace"
    work.mkdir()
    executed = []

    class FakeSandbox:
        def run(self, workspace, command, network, timeout):
            executed.append((workspace, command, network, timeout))
            return {"exit_code": 0, "stdout": "ok", "stderr": ""}

    class FakeResponse:
        def raise_for_status(self):
            return None

    class FakeClient:
        def __init__(self):
            self.posts = []

        async def post(self, url, **kwargs):
            self.posts.append((url, kwargs))
            return FakeResponse()

    monkeypatch.setattr(connector, "DockerSandbox", FakeSandbox)
    client = FakeClient()
    state = {"server": "http://control", "node_id": "node-1", "node_token": "secret", "node_type": "local", "workspaces": {"w-1": str(work)}}
    task = {"task_id": "task-1", "task_type": "command", "workspace_id": "w-1", "command": "python -V", "network": False, "timeout": 20}
    asyncio.run(connector.process_task(client, state, task))
    assert executed == [(work, "python -V", False, 20)]
    result = json.loads(json.dumps(client.posts[-1][1]["json"]))
    assert result == {"status": "completed", "result": {"exit_code": 0, "stdout": "ok", "stderr": ""}}


def test_connector_rejects_unmapped_workspace(tmp_path, monkeypatch):
    executed = []

    class FakeSandbox:
        def run(self, *_args):
            executed.append(True)
            return {"exit_code": 0}

    class FakeResponse:
        def raise_for_status(self):
            return None

    class FakeClient:
        def __init__(self):
            self.posts = []

        async def post(self, url, **kwargs):
            self.posts.append((url, kwargs))
            return FakeResponse()

    monkeypatch.setattr(connector, "DockerSandbox", FakeSandbox)
    client = FakeClient()
    state = {"server": "http://control", "node_id": "node-1", "node_token": "secret", "node_type": "local", "workspaces": {}}
    task = {"task_id": "task-1", "task_type": "command", "workspace_id": "w-1", "command": "python -V", "network": False, "timeout": 20}
    asyncio.run(connector.process_task(client, state, task))
    assert not executed
    assert client.posts[-1][1]["json"]["status"] == "failed"
    assert client.posts[-1][1]["json"]["result"]["error"] == "PermissionError"
