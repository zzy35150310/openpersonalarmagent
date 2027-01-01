import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

from core.agent.context import prepare_model_messages


def test_context_keeps_complete_recent_turn_and_drops_old_history():
    messages = [{"role": "system", "content": "system-rules"}]
    for index in range(12):
        messages.extend([
            {"role": "user", "content": f"old-question-{index}"},
            {"role": "assistant", "content": f"old-answer-{index}"},
        ])
    messages.extend([
        {"role": "user", "content": "current-task"},
        {"role": "assistant", "content": "", "tool_calls": [{"id": "call-1", "type": "function", "function": {"name": "workspace_read", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "call-1", "content": "current-tool-result"},
    ])
    prepared, stats = prepare_model_messages(messages, max_messages=8, max_chars=20_000)
    assert prepared[0]["content"] == "system-rules"
    assert prepared[-3]["content"] == "current-task"
    assert prepared[-2]["tool_calls"][0]["id"] == "call-1"
    assert prepared[-1]["content"] == "current-tool-result"
    assert stats["omitted_messages"] > 0
    assert "省略" in prepared[1]["content"]


def test_context_compacts_oversized_current_tool_result_without_breaking_call_chain():
    messages = [
        {"role": "system", "content": "rules"},
        {"role": "user", "content": "read"},
        {"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "workspace_read", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "c1", "content": "x" * 12_000},
    ]
    prepared, stats = prepare_model_messages(messages, max_chars=8_000)
    assert prepared[-1]["role"] == "tool" and prepared[-1]["tool_call_id"] == "c1"
    assert len(prepared[-1]["content"]) < 4_100
    assert stats["compacted_tool_results"] == 1


def test_cloud_supervisor_restarts_crashed_worker_and_stops_cleanly(tmp_path):
    """真实子进程故障测试，不把模拟结果当作服务器验收。"""
    worker = tmp_path / "fake_worker.py"
    worker.write_text(
        "import os,time,pathlib\n"
        f"pathlib.Path({str(tmp_path / 'starts')!r}).open('a').write(str(os.getpid())+'\\n')\n"
        "time.sleep(0.8)\n",
        encoding="utf-8",
    )
    config = tmp_path / "config.json"
    config.write_text("{}", encoding="utf-8")
    supervisor = Path(__file__).resolve().parents[2] / "runtime" / "cloud" / "supervisor.py"
    process = subprocess.Popen(
        [sys.executable, str(supervisor), "--config", str(config), "--worker-script", str(worker)],
        cwd=tmp_path,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    try:
        deadline = time.time() + 12
        status = {}
        start_count = 0
        while time.time() < deadline:
            try:
                status = json.loads((tmp_path / "state" / "supervisor.status.json").read_text(encoding="utf-8"))
                start_count = (tmp_path / "starts").read_text(encoding="utf-8").count("\n")
                if status.get("restart_count", 0) >= 1 and start_count >= 2:
                    break
            except (OSError, json.JSONDecodeError):
                pass
            time.sleep(0.15)
        assert status.get("restart_count", 0) >= 1, status
        assert start_count >= 2
        (tmp_path / "STOP").write_text("stop", encoding="utf-8")
        process.terminate()
        process.wait(timeout=8)
        final = json.loads((tmp_path / "state" / "supervisor.status.json").read_text(encoding="utf-8"))
        assert final["state"] == "stopped" and final["supervisor_online"] is False
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=3)
        pid_file = tmp_path / "worker.pid"
        if pid_file.exists():
            try:
                os.kill(int(pid_file.read_text()), signal.SIGKILL)
            except (ProcessLookupError, ValueError):
                pass


def test_cloud_worker_refuses_second_instance(tmp_path):
    import fcntl
    from runtime.cloud import agent_daemon

    config = tmp_path / "config.json"
    config.write_text(json.dumps({"email": None, "model": None}), encoding="utf-8")
    lock_path = tmp_path / "state" / "worker.lock"
    lock_path.parent.mkdir()
    with lock_path.open("a+") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert agent_daemon.run_worker(config, once=True) == 0
    assert not (tmp_path / "worker.status.json").exists()
