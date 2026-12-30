import asyncio
import json

from runtime.nodes import connector


def test_connector_keeps_node_token_in_restricted_state_file(tmp_path):
    path = tmp_path / "node.json"
    state = {"node_id": "node-1", "node_token": "secret"}
    connector.save_state(path, state)
    assert connector.read_state(path) == state
    assert path.stat().st_mode & 0o777 == 0o600


def test_connector_doctor_reports_desktop_dependency_and_exit_status(monkeypatch, capsys):
    monkeypatch.setattr(connector, "docker_available", lambda: True)
    monkeypatch.setattr(connector, "desktop_status", lambda: "未安装桌面依赖")
    assert connector.diagnostic_report("local")["desktop"] == "未安装桌面依赖"
    assert connector.doctor("local") == 1
    assert "桌面：未安装桌面依赖" in capsys.readouterr().out
    assert connector.doctor("cloud") == 0


def test_connector_executes_only_mapped_workspace_command(tmp_path, monkeypatch):
    work = tmp_path / "workspace"
    work.mkdir()
    executed = []

    class FakeSandbox:
        def run(self, workspace, command, network, timeout):
            executed.append((workspace, command, network, timeout))
            (workspace / "generated.txt").write_text("from command\n", encoding="utf-8")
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
    checkpoint_root = tmp_path / "node-state" / "checkpoints"
    state = {"server": "http://control", "node_id": "node-1", "node_token": "secret", "node_type": "local", "workspaces": {"w-1": str(work)}, "checkpoint_root": str(checkpoint_root)}
    task = {"task_id": "task-1", "task_type": "command", "workspace_id": "w-1", "command": "python -V", "network": False, "timeout": 20}
    asyncio.run(connector.process_task(client, state, task))
    assert executed == [(work, "python -V", False, 20)]
    result = json.loads(json.dumps(client.posts[-1][1]["json"]))
    assert result["status"] == "completed"
    assert result["result"]["exit_code"] == 0
    assert result["result"]["checkpoint_id"]
    assert result["result"]["file_changes"][0]["path"] == "generated.txt"
    assert "+from command" in result["result"]["file_changes"][0]["diff"]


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
    state = {"server": "http://control", "node_id": "node-1", "node_token": "secret", "node_type": "local", "workspaces": {}, "checkpoint_root": str(tmp_path / "node-state" / "checkpoints")}
    task = {"task_id": "task-1", "task_type": "command", "workspace_id": "w-1", "command": "python -V", "network": False, "timeout": 20}
    asyncio.run(connector.process_task(client, state, task))
    assert not executed
    assert client.posts[-1][1]["json"]["status"] == "failed"
    assert client.posts[-1][1]["json"]["result"]["error"] == "PermissionError"


def test_connector_restores_local_checkpoint_and_returns_safety_checkpoint(tmp_path):
    from runtime.nodes.workspace_snapshots import checkpoint_workspace

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    file_path = workspace / "note.txt"
    file_path.write_text("before\n", encoding="utf-8")
    checkpoint_root = tmp_path / "node-state" / "checkpoints"
    checkpoint_id = checkpoint_workspace(workspace, checkpoint_root)
    file_path.write_text("after\n", encoding="utf-8")

    class FakeResponse:
        def raise_for_status(self): return None

    class FakeClient:
        def __init__(self): self.posts = []
        async def post(self, url, **kwargs):
            self.posts.append((url, kwargs))
            return FakeResponse()

    client = FakeClient()
    state = {"server": "http://control", "node_id": "node-1", "node_token": "secret", "node_type": "local", "workspaces": {"w-1": str(workspace)}, "checkpoint_root": str(checkpoint_root)}
    task = {"task_id": "restore-1", "task_type": "restore", "workspace_id": "w-1", "instruction": checkpoint_id}
    asyncio.run(connector.process_task(client, state, task))
    result = client.posts[-1][1]["json"]["result"]
    assert file_path.read_text(encoding="utf-8") == "before\n"
    assert result["checkpoint_id"]
    assert "+before" in result["file_changes"][0]["diff"]
