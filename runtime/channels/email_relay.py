"""OPA 邮箱中继：用任意支持 IMAP/SMTP 的邮箱做手机 ↔ 电脑/云端 的消息与文件通道。

- 手机给配置的邮箱发邮件（主题以 OPA 开头），OPA 通过 IMAP 收件并执行指令；
- OPA 通过 SMTP 把执行结果回信给发件人，附件可随邮件双向传递；
- 只接受允许列表里的发件人，避免陌生邮件触发本机操作。
- 内置常见邮箱（163/126/QQ/139/Gmail/Outlook/iCloud 等）预设，也支持自定义服务器。
"""

from __future__ import annotations

import email
import imaplib
import json
import os
import re
import smtplib
import socket
from datetime import datetime, timezone
from email.header import decode_header
from email.message import EmailMessage
from email.utils import parseaddr
from pathlib import Path
from typing import Any

EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")
HOST_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.\-]{0,253}$")
REPLY_PREFIX = "OPA回复："
MAX_BODY_CHARS = 12000
MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024
MAX_TOTAL_ATTACHMENT_BYTES = 20 * 1024 * 1024
MAX_PROCESSED_IDS = 300

# 常见邮箱服务器预设：(IMAP 主机, IMAP 端口, SMTP 主机, SMTP 端口)
EMAIL_PRESETS: dict[str, tuple[str, int, str, int]] = {
    "163.com": ("imap.163.com", 993, "smtp.163.com", 465),
    "126.com": ("imap.126.com", 993, "smtp.126.com", 465),
    "yeah.net": ("imap.yeah.net", 993, "smtp.yeah.net", 465),
    "qq.com": ("imap.qq.com", 993, "smtp.qq.com", 465),
    "foxmail.com": ("imap.qq.com", 993, "smtp.qq.com", 465),
    "139.com": ("imap.139.com", 993, "smtp.139.com", 465),
    "189.cn": ("imap.189.cn", 993, "smtp.189.cn", 465),
    "gmail.com": ("imap.gmail.com", 993, "smtp.gmail.com", 465),
    "outlook.com": ("outlook.office365.com", 993, "smtp.office365.com", 587),
    "hotmail.com": ("outlook.office365.com", 993, "smtp.office365.com", 587),
    "live.com": ("outlook.office365.com", 993, "smtp.office365.com", 587),
    "icloud.com": ("imap.mail.me.com", 993, "smtp.mail.me.com", 587),
}


class EmailRelayError(RuntimeError):
    """邮箱中继连接或收发失败（中文说明）。"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _friendly_error(exc: Exception) -> str:
    text = str(exc) or type(exc).__name__
    lowered = text.lower()
    if isinstance(exc, (socket.timeout, TimeoutError)) or "timed out" in lowered:
        return "连接邮箱服务器超时，请检查网络或稍后再试"
    if isinstance(exc, socket.gaierror) or "name or service not known" in lowered or "nodename nor servname" in lowered:
        return "找不到邮箱服务器地址，请检查 IMAP / SMTP 服务器填写是否正确"
    if isinstance(exc, imaplib.IMAP4.error) or "login" in lowered or "auth" in lowered:
        if "unsafe login" in lowered:
            return "邮箱拒绝了 IMAP 登录（需要 IMAP ID 握手）"
        return "邮箱地址或授权码不正确，请填写邮箱授权码（不是网页登录密码）"
    if isinstance(exc, smtplib.SMTPAuthenticationError):
        return "SMTP 登录失败：邮箱地址或授权码不正确，请确认该邮箱已开启 IMAP/SMTP 并使用授权码"
    if isinstance(exc, smtplib.SMTPException):
        return f"发信失败：{text[:160]}"
    return f"邮箱操作失败：{text[:180]}"


def preset_for_address(address: str) -> tuple[str, int, str, int] | None:
    domain = address.rsplit("@", 1)[-1].lower() if "@" in address else ""
    return EMAIL_PRESETS.get(domain)


def validate_config(body: dict[str, Any]) -> dict[str, Any]:
    address = str(body.get("address") or "").strip().lower()
    auth_code = str(body.get("auth_code") or "").strip()
    if not EMAIL_RE.match(address):
        raise EmailRelayError("邮箱地址格式不正确，例如 name@qq.com")
    if not auth_code:
        raise EmailRelayError("请填写邮箱授权码（或应用专用密码，不是网页登录密码）")
    if len(auth_code) > 300:
        raise EmailRelayError("授权码过长")
    preset = preset_for_address(address)
    imap_host = str(body.get("imap_host") or (preset[0] if preset else "")).strip()
    smtp_host = str(body.get("smtp_host") or (preset[2] if preset else "")).strip()
    if not imap_host or not smtp_host:
        raise EmailRelayError("未能识别该邮箱服务商，请手动填写 IMAP 和 SMTP 服务器地址")
    if not HOST_RE.match(imap_host) or not HOST_RE.match(smtp_host):
        raise EmailRelayError("邮箱服务器地址格式不正确")
    try:
        imap_port = int(body.get("imap_port") or (preset[1] if preset else 993))
        smtp_port = int(body.get("smtp_port") or (preset[3] if preset else 465))
        poll_seconds = int(body.get("poll_seconds") or 15)
    except (TypeError, ValueError) as exc:
        raise EmailRelayError("端口和轮询间隔必须是数字") from exc
    if not (1 <= imap_port <= 65535 and 1 <= smtp_port <= 65535):
        raise EmailRelayError("邮箱端口应在 1 到 65535 之间")
    if not (8 <= poll_seconds <= 300):
        raise EmailRelayError("轮询间隔建议在 8 到 300 秒之间")
    prefix = str(body.get("subject_prefix") or "OPA").strip() or "OPA"
    if len(prefix) > 20:
        raise EmailRelayError("主题前缀最多 20 个字符")
    raw_senders = body.get("allow_senders") or []
    if isinstance(raw_senders, str):
        raw_senders = re.split(r"[\s,;，；]+", raw_senders)
    senders: list[str] = []
    for item in raw_senders:
        sender = str(item or "").strip().lower()
        if not sender:
            continue
        if not EMAIL_RE.match(sender):
            raise EmailRelayError(f"允许的发件邮箱格式不正确：{sender}")
        if sender not in senders:
            senders.append(sender)
    if not senders:
        senders = [address]
    return {
        "address": address,
        "auth_code": auth_code,
        "imap_host": imap_host,
        "imap_port": imap_port,
        "smtp_host": smtp_host,
        "smtp_port": smtp_port,
        "subject_prefix": prefix,
        "allow_senders": senders,
        "agent_id": str(body.get("agent_id") or "").strip(),
        "provider_id": str(body.get("provider_id") or "").strip(),
        "poll_seconds": poll_seconds,
        "enabled": bool(body.get("enabled", True)),
    }


def load_config(path: Path) -> dict[str, Any] | None:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(raw, dict) or not raw.get("address") or not raw.get("auth_code"):
        return None
    return raw


def save_config(path: Path, config: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
        json.dump(config, stream, ensure_ascii=False, indent=2)
    try:
        path.chmod(0o600)
    except OSError:
        pass


def delete_config(path: Path) -> None:
    try:
        path.unlink()
    except FileNotFoundError:
        pass
    except OSError:
        pass


def load_state(path: Path) -> dict[str, Any]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            return raw
    except (OSError, json.JSONDecodeError):
        pass
    return {"processed_ids": [], "last_sender": "", "last_subject": ""}


def save_state(path: Path, state: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    ids = list(state.get("processed_ids") or [])[-MAX_PROCESSED_IDS:]
    state["processed_ids"] = ids
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
        json.dump(state, stream, ensure_ascii=False, indent=2)
    try:
        path.chmod(0o600)
    except OSError:
        pass


def public_status(config: dict[str, Any] | None, runtime: dict[str, Any] | None = None, error: str = "") -> dict[str, Any]:
    runtime = runtime or {}
    if not config:
        return {
            "configured": False,
            "enabled": False,
            "address": "",
            "imap_host": "",
            "imap_port": 993,
            "smtp_host": "",
            "smtp_port": 465,
            "subject_prefix": "OPA",
            "allow_senders": [],
            "agent_id": "",
            "provider_id": "",
            "poll_seconds": 15,
            "last_checked_at": "",
            "last_error": runtime.get("last_error", ""),
            "last_command": "",
            "processed_total": int(runtime.get("processed_total") or 0),
            "message": "还没有连接远程邮箱",
        }
    return {
        "configured": True,
        "enabled": bool(config.get("enabled", True)),
        "address": config.get("address", ""),
        "imap_host": config.get("imap_host", ""),
        "imap_port": int(config.get("imap_port", 993) or 993),
        "smtp_host": config.get("smtp_host", ""),
        "smtp_port": int(config.get("smtp_port", 465) or 465),
        "subject_prefix": config.get("subject_prefix", "OPA"),
        "allow_senders": list(config.get("allow_senders") or [config.get("address", "")]),
        "agent_id": config.get("agent_id", ""),
        "provider_id": config.get("provider_id", ""),
        "poll_seconds": int(config.get("poll_seconds", 15) or 15),
        "last_checked_at": config.get("last_checked_at", "") or runtime.get("last_checked_at", ""),
        "last_error": error or runtime.get("last_error", ""),
        "last_command": config.get("last_command", "") or runtime.get("last_command", ""),
        "processed_total": int(runtime.get("processed_total") or 0),
        "message": error or (f"已连接远程邮箱 {config.get('address')}" + ("" if config.get("enabled", True) else "（已暂停轮询）")),
    }


def _imap_connect(config: dict[str, Any]) -> imaplib.IMAP4_SSL:
    try:
        imap = imaplib.IMAP4_SSL(str(config["imap_host"]), int(config.get("imap_port", 993) or 993), timeout=20)
    except (OSError, imaplib.IMAP4.error) as exc:
        raise EmailRelayError(_friendly_error(exc)) from exc
    try:
        imap.login(str(config["address"]), str(config["auth_code"]))
        if "163.com" in str(config["imap_host"]).lower() or "126.com" in str(config["imap_host"]).lower():
            # 网易邮箱要求先发送 IMAP ID，否则 SELECT 会返回 Unsafe Login。
            imaplib.Commands.setdefault("ID", ("AUTH", "SELECTED"))
            imap._simple_command("ID", '("name" "OPA" "version" "0.1" "vendor" "OPA" "contact" "opa@localhost")')
        typ, data = imap.select("INBOX")
        if typ != "OK":
            detail = data[0].decode("utf-8", "replace") if data and isinstance(data[0], bytes) else str(data)
            raise EmailRelayError(f"无法打开收件箱：{detail[:160]}")
        return imap
    except EmailRelayError:
        try:
            imap.logout()
        except Exception:
            pass
        raise
    except Exception as exc:
        try:
            imap.logout()
        except Exception:
            pass
        raise EmailRelayError(_friendly_error(exc)) from exc


def _decode_header(value: str | None) -> str:
    if not value:
        return ""
    parts: list[str] = []
    try:
        for chunk, charset in decode_header(value):
            if isinstance(chunk, bytes):
                parts.append(chunk.decode(charset or "utf-8", "replace"))
            else:
                parts.append(str(chunk))
    except Exception:
        return value
    return "".join(parts).strip()


def _normalize_subject(subject: str) -> str:
    return re.sub(r"^(?:(?:re|fw|fwd|回复|转发)\s*[:：]\s*)+", "", (subject or "").strip(), flags=re.I).strip()


def ensure_opa_subject(subject: str) -> str:
    """所有由 OPA 发出的邮件主题统一以 OPA 开头。"""
    text = str(subject or "").strip() or "来自 OPA 的消息"
    if text.upper().startswith("OPA"):
        return text
    if text.startswith("【OPA回复】"):
        return REPLY_PREFIX + text[len("【OPA回复】"):].strip()
    return "OPA · " + text


def _extract_message(raw: bytes) -> dict[str, Any]:
    msg = email.message_from_bytes(raw)
    from_name, from_addr = parseaddr(_decode_header(msg.get("From", "")))
    subject = _decode_header(msg.get("Subject", ""))
    message_id = str(msg.get("Message-ID") or "").strip()
    body_parts: list[str] = []
    html_parts: list[str] = []
    attachments: list[dict[str, Any]] = []
    total_bytes = 0
    for part in msg.walk():
        if part.is_multipart():
            continue
        disposition = str(part.get("Content-Disposition") or "").lower()
        filename = _decode_header(part.get_filename() or "")
        content_type = part.get_content_type()
        if "attachment" in disposition or filename:
            if not filename:
                filename = "attachment.bin"
            try:
                payload = part.get_payload(decode=True) or b""
            except Exception:
                payload = b""
            if len(payload) <= MAX_ATTACHMENT_BYTES and total_bytes + len(payload) <= MAX_TOTAL_ATTACHMENT_BYTES:
                attachments.append({"filename": filename, "content_type": content_type or "application/octet-stream", "data": payload})
                total_bytes += len(payload)
            continue
        if content_type == "text/plain":
            try:
                charset = part.get_content_charset() or "utf-8"
                body_parts.append(part.get_payload(decode=True).decode(charset, "replace"))
            except Exception:
                pass
        elif content_type == "text/html":
            try:
                charset = part.get_content_charset() or "utf-8"
                html_parts.append(part.get_payload(decode=True).decode(charset, "replace"))
            except Exception:
                pass
    body = "\n".join(p for p in body_parts if p.strip()).strip()
    if not body and html_parts:
        html = "\n".join(html_parts)
        html = re.sub(r"(?is)<(script|style).*?>.*?</\1>", " ", html)
        html = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</tr>", "\n", html)
        html = re.sub(r"(?s)<[^>]+>", " ", html)
        body = re.sub(r"[ \t]+", " ", html).strip()
    return {
        "message_id": message_id,
        "from_name": from_name,
        "from_addr": from_addr.lower(),
        "subject": subject,
        "body": body[:MAX_BODY_CHARS],
        "attachments": attachments,
        "auto_submitted": str(msg.get("Auto-Submitted") or "").strip().lower(),
        "opa_relay": str(msg.get("X-OPA-Relay") or "").strip().lower(),
    }


def _smtp_connect(config: dict[str, Any], timeout: int = 30) -> smtplib.SMTP:
    host = str(config["smtp_host"])
    port = int(config.get("smtp_port", 465) or 465)
    if port == 465:
        return smtplib.SMTP_SSL(host, port, timeout=timeout)
    smtp = smtplib.SMTP(host, port, timeout=timeout)
    smtp.ehlo()
    if smtp.has_extn("starttls"):
        smtp.starttls()
        smtp.ehlo()
    return smtp


def test_connection(config: dict[str, Any]) -> dict[str, Any]:
    imap = None
    try:
        imap = _imap_connect(config)
        typ, data = imap.search(None, "UNSEEN")
        unseen = len(data[0].split()) if typ == "OK" and data and data[0] else 0
        try:
            imap.logout()
        except Exception:
            pass
        try:
            smtp = _smtp_connect(config, timeout=20)
            smtp.login(str(config["address"]), str(config["auth_code"]))
            smtp.quit()
        except Exception as exc:
            raise EmailRelayError(_friendly_error(exc)) from exc
        return {"ok": True, "unseen": unseen, "checked_at": _now()}
    except EmailRelayError:
        if imap is not None:
            try:
                imap.logout()
            except Exception:
                pass
        raise
    except Exception as exc:
        if imap is not None:
            try:
                imap.logout()
            except Exception:
                pass
        raise EmailRelayError(_friendly_error(exc)) from exc


def fetch_pending(config: dict[str, Any], state_dir: Path, limit: int = 8) -> list[dict[str, Any]]:
    """读取未读邮件中符合条件的指令，并标记已读、记录 Message-ID 去重。"""
    address = str(config["address"]).lower()
    allowed = {str(x).lower() for x in (config.get("allow_senders") or [address])}
    prefix = str(config.get("subject_prefix") or "OPA")
    state_path = Path(state_dir) / "email_relay_state.json"
    state = load_state(state_path)
    processed = set(state.get("processed_ids") or [])
    imap = _imap_connect(config)
    results: list[dict[str, Any]] = []
    try:
        typ, data = imap.search(None, "UNSEEN")
        if typ != "OK" or not data or not data[0]:
            return []
        uids = list(reversed(data[0].split()))
        for uid in uids:
            if len(results) >= limit:
                break
            typ, msg_data = imap.fetch(uid, "(BODY.PEEK[])")
            if typ != "OK" or not msg_data:
                continue
            raw = b""
            for chunk in msg_data:
                if isinstance(chunk, tuple) and len(chunk) >= 2 and isinstance(chunk[1], bytes):
                    raw = chunk[1]
                    break
            if not raw:
                continue
            parsed = _extract_message(raw)
            ident = parsed["message_id"] or f"uid:{uid.decode(errors='ignore')}:{parsed['from_addr']}:{parsed['subject']}"
            subject = parsed["subject"].strip()
            is_opa_reply = subject.startswith(REPLY_PREFIX) or subject.startswith("【OPA回复】") or parsed["opa_relay"] == "reply"
            if is_opa_reply:
                # 自己发出的回复邮件：标为已读，避免反复处理。
                imap.store(uid, "+FLAGS", "\\Seen")
                continue
            sender = parsed["from_addr"]
            if sender not in allowed:
                continue
            normalized = _normalize_subject(subject)
            if not normalized.lower().startswith(prefix.lower()):
                continue
            if parsed["auto_submitted"] not in ("", "no") and parsed["opa_relay"] == "reply":
                imap.store(uid, "+FLAGS", "\\Seen")
                continue
            imap.store(uid, "+FLAGS", "\\Seen")
            if ident in processed:
                continue
            processed.add(ident)
            state["processed_ids"] = list(processed)
            parsed["uid"] = uid.decode(errors="ignore")
            parsed["instruction"] = normalized[len(prefix):].strip(" ：:，,-—") or parsed["body"].strip()
            results.append(parsed)
        state["last_checked_at"] = _now()
        save_state(state_path, state)
        return results
    except EmailRelayError:
        raise
    except Exception as exc:
        raise EmailRelayError(_friendly_error(exc)) from exc
    finally:
        try:
            imap.logout()
        except Exception:
            pass


def send_email(config: dict[str, Any], to_addr: str, subject: str, body: str, attachments: list[tuple[str, bytes, str]] | None = None) -> dict[str, Any]:
    to_addr = (to_addr or "").strip().lower()
    if not EMAIL_RE.match(to_addr):
        raise EmailRelayError("收件人邮箱格式不正确")
    message = EmailMessage()
    subject = ensure_opa_subject(subject)
    message["From"] = f"OPA <{config['address']}>"
    message["To"] = to_addr
    message["Subject"] = subject
    message["Auto-Submitted"] = "auto-replied"
    message["X-OPA-Relay"] = "reply"
    message.set_content(body or "（OPA 没有返回文字内容）")
    for filename, data, mime in attachments or []:
        maintype, _, subtype = (mime or "application/octet-stream").partition("/")
        if not subtype:
            maintype, subtype = "application", "octet-stream"
        message.add_attachment(data, maintype=maintype, subtype=subtype, filename=filename)
    try:
        smtp = _smtp_connect(config, timeout=30)
        smtp.login(str(config["address"]), str(config["auth_code"]))
        smtp.send_message(message)
        smtp.quit()
    except Exception as exc:
        raise EmailRelayError(_friendly_error(exc)) from exc
    return {"to": to_addr, "subject": subject, "attachments": len(attachments or [])}
