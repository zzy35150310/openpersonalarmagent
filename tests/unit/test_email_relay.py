import json
from email.message import EmailMessage

import pytest
from fastapi.testclient import TestClient

from apps.server.opaa.main import app, email_config_path, email_state_path
from runtime.channels import email_relay as relay


def configure_state(tmp_path, monkeypatch):
    monkeypatch.setattr("apps.server.opaa.main.ROOT", tmp_path)
    monkeypatch.setattr("apps.server.opaa.main.DB_PATH", tmp_path / "state" / "opaa.db")
    monkeypatch.setattr("apps.server.opaa.main.WORKSPACE_ROOT", tmp_path / "workspaces")
    monkeypatch.setattr("apps.server.opaa.main.SKILLS_ROOT", tmp_path / "skills")


def test_validate_and_state_privacy():
    cfg = relay.validate_config({
        "address": " User@163.com ",
        "auth_code": "code123",
        "allow_senders": "15908084865@163.com, phone@qq.com",
        "subject_prefix": "OPA",
        "poll_seconds": 20,
    })
    assert cfg["address"] == "user@163.com"
    assert cfg["allow_senders"] == ["15908084865@163.com", "phone@qq.com"]
    for bad in (
        {"address": "bad", "auth_code": "x"},
        {"address": "a@163.com", "auth_code": ""},
        {"address": "a@163.com", "auth_code": "x", "poll_seconds": 2},
        {"address": "a@163.com", "auth_code": "x", "allow_senders": ["bad-email"]},
    ):
        with pytest.raises(relay.EmailRelayError):
            relay.validate_config(bad)
    status = relay.public_status(cfg)
    assert status["configured"] is True and "auth_code" not in status
    assert status["address"] == "user@163.com"


def test_extract_message_with_attachment_and_prefix():
    msg = EmailMessage()
    msg["From"] = "Phone <15908084865@163.com>"
    msg["To"] = "15908084865@163.com"
    msg["Subject"] = "OPA 你好"
    msg["Message-ID"] = "<m1@example.com>"
    msg.set_content("帮我看看这个文件")
    msg.add_attachment(b"hello-attachment", maintype="text", subtype="plain", filename="手机文件.txt")
    parsed = relay._extract_message(msg.as_bytes())
    assert parsed["from_addr"] == "15908084865@163.com"
    assert parsed["subject"] == "OPA 你好"
    assert parsed["body"].strip() == "帮我看看这个文件"
    assert parsed["attachments"][0]["filename"] == "手机文件.txt"
    assert parsed["attachments"][0]["data"] == b"hello-attachment"


class FakeIMAP:
    def __init__(self):
        self.stored = []
        self.logged_out = False
        self.raws = {}

    def search(self, _charset, _criteria):
        return "OK", [b" ".join(uid.encode() for uid in self.raws)]

    def fetch(self, uid, _query):
        key = uid.decode() if isinstance(uid, bytes) else str(uid)
        raw = self.raws.get(key)
        return ("OK", [(b"1 (BODY[] {%d}" % len(raw), raw)]) if raw is not None else []

    def store(self, uid, _op, flags):
        self.stored.append((uid.decode() if isinstance(uid, bytes) else str(uid), flags))
        return "OK", []

    def logout(self):
        self.logged_out = True


def make_mail(subject="OPA 测试指令", sender="15908084865@163.com", body="你好", attach=None, mid="<m1@example.com>"):
    msg = EmailMessage()
    msg["From"] = sender
    msg["To"] = "15908084865@163.com"
    msg["Subject"] = subject
    msg["Message-ID"] = mid
    msg.set_content(body)
    if attach:
        msg.add_attachment(attach, maintype="text", subtype="plain", filename="note.txt")
    return msg.as_bytes()


def test_fetch_pending_filters_and_marks_seen(tmp_path, monkeypatch):
    fake = FakeIMAP()
    fake.raws = {
        "1": make_mail(subject="OPA 看看工作区", body="列一下文件", attach=b"abc", mid="<cmd@example.com>"),
        "2": make_mail(subject="随便聊聊", body="不是指令", mid="<chat@example.com>"),
        "3": make_mail(subject="OPA 陌生邮件", sender="stranger@example.com", mid="<stranger@example.com>"),
        "4": make_mail(subject="【OPA回复】OPA 看看工作区", sender="15908084865@163.com", mid="<reply@example.com>"),
    }
    monkeypatch.setattr(relay, "_imap_connect", lambda _cfg: fake)
    cfg = relay.validate_config({"address": "15908084865@163.com", "auth_code": "code", "allow_senders": ["15908084865@163.com"]})
    pending = relay.fetch_pending(cfg, tmp_path / "state")
    assert len(pending) == 1
    assert pending[0]["instruction"] == "看看工作区"
    assert pending[0]["attachments"][0]["data"] == b"abc"
    stored_ids = [uid for uid, _ in fake.stored]
    assert "1" in stored_ids and "4" in stored_ids
    assert "2" not in stored_ids and "3" not in stored_ids
    # 再次拉取不会重复返回
    fake.raws = {"1": make_mail(subject="OPA 看看工作区", body="列一下文件", mid="<cmd@example.com>")}
    assert relay.fetch_pending(cfg, tmp_path / "state") == []
    assert fake.logged_out is True


def test_send_email_uses_smtp_ssl_and_reply_headers(monkeypatch):
    captured = {}

    class FakeSMTP:
        def __init__(self, host, port, timeout=30):
            captured["host"] = host
            captured["port"] = port

        def login(self, user, password):
            captured["login"] = (user, password)

        def send_message(self, message):
            captured["message"] = message

        def quit(self):
            captured["quit"] = True

    monkeypatch.setattr(relay.smtplib, "SMTP_SSL", FakeSMTP)
    cfg = {"address": "15908084865@163.com", "auth_code": "code", "smtp_host": "smtp.163.com", "smtp_port": 465}
    relay.send_email(cfg, "15908084865@163.com", "OPA回复：OPA 测试", "结果在这里", [("报告.txt", b"data", "text/plain")])
    assert captured["host"] == "smtp.163.com" and captured["port"] == 465
    assert captured["login"] == ("15908084865@163.com", "code")
    msg = captured["message"]
    assert msg["X-OPA-Relay"] == "reply" and msg["Auto-Submitted"] == "auto-replied"
    assert msg["Subject"] == "OPA回复：OPA 测试"
    parts = list(msg.iter_attachments())
    assert len(parts) == 1 and parts[0].get_filename() == "报告.txt"


def test_email_connect_status_disconnect_endpoints(tmp_path, monkeypatch):
    configure_state(tmp_path, monkeypatch)
    captured = {}

    def fake_test(config):
        captured["config"] = config
        return {"ok": True, "unseen": 2, "checked_at": "2026-12-31T00:00:00+00:00"}

    monkeypatch.setattr(relay, "test_connection", fake_test)
    with TestClient(app) as client:
        assert client.get("/api/email/status").json()["configured"] is False
        res = client.post("/api/email/connect", json={
            "address": "15908084865@163.com", "auth_code": "code123",
            "allow_senders": ["15908084865@163.com"], "subject_prefix": "OPA",
            "poll_seconds": 20, "enabled": False,
        })
        assert res.status_code == 200, res.text
        data = res.json()
        assert data["configured"] is True and data["address"] == "15908084865@163.com"
        assert "auth_code" not in data
        saved = email_config_path()
        assert saved.is_file() and oct(saved.stat().st_mode & 0o777) == "0o600"
        assert json.loads(saved.read_text(encoding="utf-8"))["auth_code"] == "code123"
        # 再次保存时不填授权码会沿用已保存的授权码
        res2 = client.post("/api/email/connect", json={"address": "15908084865@163.com", "auth_code": None, "enabled": False})
        assert res2.status_code == 200
        assert captured["config"]["auth_code"] == "code123"
        assert client.delete("/api/email/config").status_code == 200
        assert not saved.exists()
        assert client.get("/api/email/status").json()["configured"] is False

    def failing(config):
        raise relay.EmailRelayError("邮箱地址或授权码不正确，请填写 163 邮箱授权码")

    monkeypatch.setattr(relay, "test_connection", failing)
    with TestClient(app) as client:
        bad = client.post("/api/email/connect", json={"address": "15908084865@163.com", "auth_code": "bad"})
        assert bad.status_code == 400 and "授权码不正确" in bad.json()["detail"]


def test_email_command_endpoint_runs_agent_and_replies(tmp_path, monkeypatch):
    configure_state(tmp_path, monkeypatch)
    requests = []
    sent = []

    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {"choices": [{"message": {"role": "assistant", "content": "手机指令已执行：工作区里有 2 个文件。"}}]}

    class FakeClient:
        def __init__(self, **_kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return None

        async def post(self, _url, **kwargs):
            requests.append(kwargs["json"])
            return FakeResponse()

    def fake_fetch(config, state_dir, limit=8):
        return [{
            "message_id": "<cmd@example.com>", "from_addr": "15908084865@163.com",
            "subject": "OPA 查一下工作区", "instruction": "查一下工作区",
            "body": "查一下工作区", "attachments": [{"filename": "手机附件.txt", "content_type": "text/plain", "data": b"from-phone"}],
        }]

    def fake_send(config, to_addr, subject, body, attachments=None):
        sent.append({"to": to_addr, "subject": subject, "body": body, "attachments": attachments})
        return {"to": to_addr, "subject": subject, "attachments": 0}

    monkeypatch.setattr("apps.server.opaa.main.httpx.AsyncClient", FakeClient)
    monkeypatch.setattr(relay, "fetch_pending", fake_fetch)
    monkeypatch.setattr(relay, "send_email", fake_send)
    with TestClient(app) as client:
        agent = client.post("/api/agents", json={"name": "phone-agent", "approval_policy": "auto"}).json()
        provider = client.post("/api/providers", json={"preset_id": "custom", "endpoint": "https://models.example/v1", "api_key": "k", "model": "m", "capabilities": ["chat"]}).json()
        relay.save_config(email_config_path(), {
            "address": "15908084865@163.com", "auth_code": "code", "imap_host": "imap.163.com", "imap_port": 993,
            "smtp_host": "smtp.163.com", "smtp_port": 465, "subject_prefix": "OPA", "allow_senders": ["15908084865@163.com"],
            "agent_id": agent["id"], "provider_id": provider["provider_id"], "poll_seconds": 15, "enabled": False,
        })
        res = client.post("/api/email/check")
        assert res.status_code == 200, res.text
        data = res.json()
        assert len(data["processed"]) == 1 and data["processed"][0]["ok"] is True
        assert sent and sent[0]["to"] == "15908084865@163.com"
        assert sent[0]["subject"].startswith("OPA")
        assert "手机指令已执行" in sent[0]["body"]
        user_messages = [m for m in requests[0]["messages"] if m["role"] == "user"]
        assert "inbox/" in user_messages[-1]["content"] and "手机附件.txt" in user_messages[-1]["content"]
        inbox_files = list((tmp_path / "workspaces" / agent["id"] / "inbox").glob("*手机附件.txt"))
        assert inbox_files and inbox_files[0].read_bytes() == b"from-phone"
        state = json.loads(email_state_path().read_text(encoding="utf-8"))
        assert state["last_sender"] == "15908084865@163.com"


def test_email_send_tool_attaches_workspace_file(tmp_path, monkeypatch):
    configure_state(tmp_path, monkeypatch)
    requests = []
    sent = []

    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            if not any(m.get("role") == "tool" for m in requests[-1]["messages"]):
                return {"choices": [{"message": {"role": "assistant", "content": None, "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "email_send", "arguments": json.dumps({"subject": "文件来了", "body": "请查收", "attachments": ["report.txt"]})}}]}}]}
            return {"choices": [{"message": {"role": "assistant", "content": "已经发到你的邮箱了。"}}]}

    class FakeClient:
        def __init__(self, **_kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return None

        async def post(self, _url, **kwargs):
            requests.append(kwargs["json"])
            return FakeResponse()

    def fake_send(config, to_addr, subject, body, attachments=None):
        sent.append({"to": to_addr, "subject": subject, "body": body, "attachments": attachments})
        return {"to": to_addr, "subject": subject, "attachments": len(attachments or [])}

    monkeypatch.setattr("apps.server.opaa.main.httpx.AsyncClient", FakeClient)
    monkeypatch.setattr(relay, "send_email", fake_send)
    with TestClient(app) as client:
        agent = client.post("/api/agents", json={"name": "mail-agent", "approval_policy": "auto", "permissions": {"network.access": True}}).json()
        provider = client.post("/api/providers", json={"preset_id": "custom", "endpoint": "https://models.example/v1", "api_key": "k", "model": "m", "capabilities": ["chat", "tool_calls"]}).json()
        relay.save_config(email_config_path(), {
            "address": "15908084865@163.com", "auth_code": "code", "imap_host": "imap.163.com", "imap_port": 993,
            "smtp_host": "smtp.163.com", "smtp_port": 465, "subject_prefix": "OPA", "allow_senders": ["15908084865@163.com"],
            "agent_id": agent["id"], "provider_id": provider["provider_id"], "poll_seconds": 15, "enabled": False,
        })
        relay.save_state(email_state_path(), {"processed_ids": [], "last_sender": "phone@qq.com", "last_subject": ""})
        (tmp_path / "workspaces" / agent["id"] / "report.txt").write_text("hello file", encoding="utf-8")
        reply = client.post(f"/api/agents/{agent['id']}/chat", json={"message": "把 report.txt 发到我邮箱", "provider_id": provider["provider_id"]})
        assert reply.status_code == 200, reply.text
        assert reply.json()["content"] == "已经发到你的邮箱了。"
        assert sent and sent[0]["to"] == "phone@qq.com"
        assert sent[0]["attachments"][0][0] == "report.txt" and sent[0]["attachments"][0][1] == b"hello file"
        assert sent[0]["subject"].startswith("OPA")
        tool_names = [t["function"]["name"] for t in requests[0]["tools"]]
        assert "email_send" in tool_names


def test_outgoing_subject_always_starts_with_opa(monkeypatch):
    captured = {}

    class FakeSMTP:
        def __init__(self, *a, **k): pass
        def login(self, *a, **k): pass
        def send_message(self, message): captured["message"] = message
        def quit(self): pass

    monkeypatch.setattr(relay.smtplib, "SMTP_SSL", FakeSMTP)
    cfg = {"address": "15908084865@163.com", "auth_code": "code", "smtp_host": "smtp.163.com", "smtp_port": 465}
    relay.send_email(cfg, "phone@qq.com", "营销活动通知", "正文")
    assert captured["message"]["Subject"].startswith("OPA")
    relay.send_email(cfg, "phone@qq.com", "OPA 已存在", "正文")
    assert captured["message"]["Subject"] == "OPA 已存在"


def test_email_provider_presets_and_custom_servers():
    qq = relay.validate_config({"address": "User@QQ.com", "auth_code": "code"})
    assert (qq["imap_host"], qq["imap_port"], qq["smtp_host"], qq["smtp_port"]) == ("imap.qq.com", 993, "smtp.qq.com", 465)

    outlook = relay.validate_config({"address": "me@outlook.com", "auth_code": "code"})
    assert (outlook["imap_host"], outlook["smtp_host"], outlook["smtp_port"]) == ("outlook.office365.com", "smtp.office365.com", 587)

    custom = relay.validate_config({
        "address": "me@school.example", "auth_code": "code",
        "imap_host": "mail.school.example", "imap_port": 1993,
        "smtp_host": "mail.school.example", "smtp_port": 1587,
    })
    assert custom["imap_host"] == "mail.school.example" and custom["smtp_port"] == 1587

    with pytest.raises(relay.EmailRelayError):
        relay.validate_config({"address": "me@unknown.example", "auth_code": "code"})


def test_smtp_starttls_used_for_587(monkeypatch):
    captured = {}

    class FakeSMTP:
        def __init__(self, host, port, timeout=30):
            captured["host"] = host
            captured["port"] = port
            captured["tls"] = False
        def ehlo(self): pass
        def has_extn(self, name): return name == "starttls"
        def starttls(self): captured["tls"] = True
        def login(self, user, password): captured["login"] = (user, password)
        def send_message(self, message): captured["subject"] = message["Subject"]
        def quit(self): pass

    monkeypatch.setattr(relay.smtplib, "SMTP", FakeSMTP)
    cfg = relay.validate_config({"address": "me@outlook.com", "auth_code": "code"})
    relay.send_email(cfg, "phone@qq.com", "OPA 测试", "正文")
    assert captured["host"] == "smtp.office365.com" and captured["port"] == 587 and captured["tls"] is True
    assert captured["subject"].startswith("OPA")
