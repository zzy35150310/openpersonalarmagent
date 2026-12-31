import asyncio

import pytest
from fastapi.testclient import TestClient

from apps.server.opaa.main import app, execute_sandbox_command
from core.agent.tools import ToolExecutor
from runtime.local_shell import run_local_command
from runtime.sandbox.docker import SandboxUnavailable


def test_workspace_list_read_and_precise_edit(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "main.txt").write_text("第一行\n旧内容\n第三行\n", encoding="utf-8")
    executor = ToolExecutor(tmp_path, lambda _: None, lambda: "checkpoint-1")

    listing = executor.execute("workspace_list", {"path": ".", "depth": 2})
    assert any(item["path"] == "src/main.txt" for item in listing["entries"])
    chunk = executor.execute("workspace_read", {"path": "src/main.txt", "offset": 1, "limit": 1})
    assert chunk["content"] == "旧内容\n"
    assert chunk["total_lines"] == 3
    assert chunk["has_more"] is True

    edited = executor.execute("workspace_edit", {"path": "src/main.txt", "old_text": "旧内容", "new_text": "新内容"})
    assert edited["checkpoint_id"] == "checkpoint-1"
    assert edited["replacements"] == 1
    assert "-旧内容" in edited["diff"] and "+新内容" in edited["diff"]
    assert (tmp_path / "src" / "main.txt").read_text(encoding="utf-8") == "第一行\n新内容\n第三行\n"


def test_workspace_edit_refuses_ambiguous_replacement(tmp_path):
    (tmp_path / "note.txt").write_text("same\nsame\n", encoding="utf-8")
    executor = ToolExecutor(tmp_path, lambda _: None, lambda: "checkpoint-1")
    with pytest.raises(ValueError, match="出现了 2 次"):
        executor.execute("workspace_edit", {"path": "note.txt", "old_text": "same", "new_text": "changed"})
    result = executor.execute("workspace_edit", {"path": "note.txt", "old_text": "same", "new_text": "changed", "replace_all": True})
    assert result["replacements"] == 2


def test_local_shell_runs_in_authorized_workspace(tmp_path):
    result = run_local_command(tmp_path, "pwd && printf '命令成功' && printf 'created' > command-result.txt", timeout=10)
    assert result["exit_code"] == 0
    assert result["execution_mode"] == "local_workspace"
    assert "命令成功" in result["stdout"]
    assert str(tmp_path) in result["stdout"]
    assert (tmp_path / "command-result.txt").read_text(encoding="utf-8") == "created"


def test_command_api_falls_back_to_local_shell_without_docker(tmp_path, monkeypatch):
    monkeypatch.setattr("apps.server.opaa.main.ROOT", tmp_path)
    monkeypatch.setattr("apps.server.opaa.main.DB_PATH", tmp_path / "state" / "opaa.db")
    monkeypatch.setattr("apps.server.opaa.main.WORKSPACE_ROOT", tmp_path / "workspaces")

    class NoDocker:
        def run(self, *_args):
            raise SandboxUnavailable("Docker unavailable in test")

    monkeypatch.setattr("apps.server.opaa.main.DockerSandbox", NoDocker)
    with TestClient(app) as client:
        agent = client.post("/api/agents", json={"name": "local-command", "approval_policy": "full", "permissions": {"terminal.run": True, "workspace.write": True}}).json()
        result = asyncio.run(execute_sandbox_command(agent["id"], "printf '本机执行成功' > verified.txt", False, 10))
        assert result["exit_code"] == 0
        assert result["execution_mode"] == "local_workspace"
        workspace = tmp_path / "workspaces" / agent["workspace"]
        assert (workspace / "verified.txt").read_text(encoding="utf-8") == "本机执行成功"
        assert result["file_changes"][0]["path"] == "verified.txt"
