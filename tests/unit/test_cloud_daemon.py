import json

from runtime.cloud import agent_daemon as daemon


def test_model_url_normalization():
    assert daemon._model_url("https://api.deepseek.com") == "https://api.deepseek.com/chat/completions"
    assert daemon._model_url("https://models.example/v1/") == "https://models.example/v1/chat/completions"
    assert daemon._model_url("https://x.example/v1/chat/completions") == "https://x.example/v1/chat/completions"


def test_handle_instruction_runs_tool_and_returns_reply(tmp_path, monkeypatch):
    executed = []

    def fake_shell(command, workspace):
        executed.append((command, str(workspace)))
        return {"exit_code": 0, "output": "cloud-ok"}

    replies = [
        {"role": "assistant", "content": None, "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "run_command", "arguments": json.dumps({"command": "echo cloud-ok"})}}]},
        {"role": "assistant", "content": "云端命令已执行，输出是 cloud-ok。"},
    ]
    seen_messages = []

    def fake_model(model_cfg, messages, tools=None):
        seen_messages.append(list(messages))
        return replies.pop(0)

    monkeypatch.setattr(daemon, "run_shell", fake_shell)
    monkeypatch.setattr(daemon, "call_model", fake_model)
    config = {"model": {"endpoint": "https://api.example/v1", "api_key": "k", "model": "m"}, "workspace": "workspace"}
    text = daemon.handle_instruction(config, tmp_path, {"instruction": "检查云端", "body": "检查云端"})
    assert text == "云端命令已执行，输出是 cloud-ok。"
    assert executed == [("echo cloud-ok", str((tmp_path / "workspace").resolve()))]
    assert any(m.get("role") == "tool" and "cloud-ok" in m.get("content", "") for m in seen_messages[-1])


def test_handle_instruction_blocks_dangerous_command(tmp_path):
    workspace = tmp_path / "ws"
    result = daemon.run_shell("rm -rf / --no-preserve-root", workspace)
    assert "error" in result and "拒绝" in result["error"]
    result2 = daemon.run_shell("echo safe", workspace)
    assert result2["exit_code"] == 0 and "safe" in result2["output"]


def test_process_pending_saves_attachment_replies_and_updates_status(tmp_path, monkeypatch):
    config_path = tmp_path / "config.json"
    config_path.write_text(json.dumps({
        "email": {
            "address": "me@qq.com", "auth_code": "code", "imap_host": "imap.qq.com", "imap_port": 993,
            "smtp_host": "smtp.qq.com", "smtp_port": 465, "subject_prefix": "OPA",
            "allow_senders": ["phone@qq.com"], "poll_seconds": 15, "enabled": True,
        },
        "model": {"endpoint": "https://api.example/v1", "api_key": "k", "model": "m"},
        "workspace": "workspace",
    }), encoding="utf-8")
    sent = []

    monkeypatch.setattr(daemon.email_relay, "fetch_pending", lambda cfg, state_dir, limit=8: [{
        "from_addr": "phone@qq.com", "subject": "OPA 检查云端", "instruction": "检查云端",
        "body": "检查云端", "attachments": [{"filename": "手机附件.txt", "content_type": "text/plain", "data": b"from-phone"}],
    }])
    monkeypatch.setattr(daemon, "call_model", lambda model_cfg, messages, tools=None: {"role": "assistant", "content": "云端已处理"})
    monkeypatch.setattr(daemon.email_relay, "send_email", lambda cfg, to_addr, subject, body, attachments=None: sent.append({"to": to_addr, "subject": subject, "body": body}) or {"ok": True})
    status = {}
    processed = daemon.process_pending(config_path, status)
    assert processed == 1
    assert status["processed_total"] == 1 and status["email_configured"] is True
    assert status["message"].startswith("云端 OPA 已上线")
    assert sent and sent[0]["to"] == "phone@qq.com" and sent[0]["subject"].startswith("OPA回复：")
    assert "云端已处理" in sent[0]["body"] and "云端家里加班" in sent[0]["body"]
    inbox = list((tmp_path / "workspace" / "inbox").glob("*手机附件.txt"))
    assert inbox and inbox[0].read_bytes() == b"from-phone"


def test_process_pending_waits_when_email_not_configured(tmp_path, monkeypatch):
    config_path = tmp_path / "config.json"
    config_path.write_text(json.dumps({"email": None, "model": None, "workspace": "workspace"}), encoding="utf-8")
    status = {}
    assert daemon.process_pending(config_path, status) == 0
    assert status["email_configured"] is False and "等待" in status["message"]


def test_missing_model_returns_clear_error(tmp_path):
    config = {"model": None, "workspace": "workspace"}
    try:
        daemon.handle_instruction(config, tmp_path, {"instruction": "你好", "body": "你好"})
        raise AssertionError("should fail")
    except RuntimeError as exc:
        assert "在线模型" in str(exc)


def test_cloud_persona_and_recent_history_survive_between_instructions(tmp_path, monkeypatch):
    (tmp_path / "SOUL.md").write_text("回复简洁，自称 OPA。", encoding="utf-8")
    (tmp_path / "USER.md").write_text("用户偏好中文。", encoding="utf-8")
    captured = []
    monkeypatch.setattr(daemon, "call_model", lambda model_cfg, messages, tools=None: captured.append(list(messages)) or {"role": "assistant", "content": "已记住"})
    config = {"model": {"endpoint": "https://api.example/v1", "model": "m"}, "workspace": "workspace"}
    first = daemon.handle_instruction(config, tmp_path, {"instruction": "我的项目叫 OPA", "body": "我的项目叫 OPA"})
    assert first == "已记住"
    assert "回复简洁" in captured[0][0]["content"] and "用户偏好中文" in captured[0][0]["content"]
    daemon.handle_instruction(config, tmp_path, {"instruction": "项目叫什么", "body": "项目叫什么"})
    roles = [message["role"] for message in captured[1]]
    assert roles == ["system", "user", "assistant", "user"]
    assert captured[1][1]["content"].endswith("我的项目叫 OPA")
    assert captured[1][-1]["content"].endswith("项目叫什么")
