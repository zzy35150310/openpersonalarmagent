"""OPA 官方中转服务器（PythonAnywhere 可用的纯标准库 WSGI 应用）。

手机把指令写到这台服务器，电脑端 OPA 轮询取走并执行，再把回复写回。
不依赖 Flask/Django，只需要 Python 标准库。

配置：同目录 config.json: {"token": "访问令牌", "title": "OPA 官方服务器"}
数据：同目录 data/relay.db（SQLite）
"""

from __future__ import annotations

import hmac
import json
import os
import sqlite3
import time
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("OPA_RELAY_DATA") or (BASE_DIR / "data"))
DB_PATH = DATA_DIR / "relay.db"
CONFIG_PATH = Path(os.environ.get("OPA_RELAY_CONFIG") or (BASE_DIR / "config.json"))
MAX_TEXT = 4000


def _now() -> float:
    return time.time()


def _connect() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH), timeout=15)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with _connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS commands (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                text TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'queued',
                reply TEXT NOT NULL DEFAULT '',
                source TEXT NOT NULL DEFAULT 'phone',
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS state (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            """
        )


try:
    init_db()
except Exception:
    pass


def load_config() -> dict[str, Any]:
    if CONFIG_PATH.is_file():
        try:
            data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    token = os.environ.get("OPA_RELAY_TOKEN", "").strip()
    return {"token": token, "title": "OPA 官方服务器"} if token else {}


def _row_to_command(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "text": row["text"],
        "status": row["status"],
        "reply": row["reply"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _state_get(conn: sqlite3.Connection, key: str) -> str:
    row = conn.execute("SELECT value FROM state WHERE key=?", (key,)).fetchone()
    return str(row["value"]) if row else ""


def _state_set(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute("INSERT INTO state(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))


def _json_response(start_response, payload: dict[str, Any], status: str = "200 OK"):
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    start_response(status, [("Content-Type", "application/json; charset=utf-8"), ("Content-Length", str(len(body))), ("Cache-Control", "no-store")])
    return [body]


def _html_response(start_response, html: str, status: str = "200 OK"):
    body = html.encode("utf-8")
    start_response(status, [("Content-Type", "text/html; charset=utf-8"), ("Content-Length", str(len(body))), ("Cache-Control", "no-store")])
    return [body]


def _read_body(environ: dict[str, Any]) -> dict[str, Any]:
    try:
        length = int(environ.get("CONTENT_LENGTH") or 0)
    except ValueError:
        length = 0
    raw = environ["wsgi.input"].read(length) if length > 0 else b""
    if not raw:
        return {}
    try:
        data = json.loads(raw.decode("utf-8"))
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def _token_from(environ: dict[str, Any], query: dict[str, list[str]], body: dict[str, Any]) -> str:
    header = environ.get("HTTP_X_OPA_TOKEN") or ""
    if header:
        return header.strip()
    if query.get("token"):
        return str(query["token"][0]).strip()
    return str(body.get("token") or "").strip()


def _authorized(config: dict[str, Any], token: str) -> bool:
    expected = str(config.get("token") or "")
    return bool(expected and token and hmac.compare_digest(expected, token))


def _status(conn: sqlite3.Connection) -> dict[str, Any]:
    now = _now()
    seen = _state_get(conn, "desktop_seen")
    last_seen = float(seen) if seen else 0.0
    queued = conn.execute("SELECT COUNT(*) AS c FROM commands WHERE status='queued'").fetchone()["c"]
    running = conn.execute("SELECT COUNT(*) AS c FROM commands WHERE status='running'").fetchone()["c"]
    return {
        "ok": True,
        "desktop_online": bool(last_seen and now - last_seen < 45),
        "last_seen": last_seen,
        "queued": queued,
        "running": running,
        "now": now,
    }


def _handle_api(path: str, method: str, environ: dict[str, Any], body: dict[str, Any], start_response):
    config = load_config()
    if not config.get("token"):
        return _json_response(start_response, {"ok": False, "error": "relay_not_configured"}, "503 Service Unavailable")
    if not _authorized(config, _token_from(environ, parse_qs(environ.get("QUERY_STRING", "")), body)):
        return _json_response(start_response, {"ok": False, "error": "unauthorized"}, "401 Unauthorized")
    if path == "/api/status" and method == "GET":
        with _connect() as conn:
            return _json_response(start_response, _status(conn))
    if path == "/api/commands" and method == "GET":
        with _connect() as conn:
            rows = conn.execute("SELECT * FROM commands ORDER BY id DESC LIMIT 40").fetchall()
            return _json_response(start_response, {"ok": True, "commands": [_row_to_command(r) for r in rows]})
    if path == "/api/command" and method == "POST":
        text = str(body.get("text") or "").strip()
        if not text:
            return _json_response(start_response, {"ok": False, "error": "指令不能为空"}, "400 Bad Request")
        if len(text) > MAX_TEXT:
            text = text[:MAX_TEXT]
        now = _now()
        with _connect() as conn:
            cur = conn.execute("INSERT INTO commands(text,status,reply,source,created_at,updated_at) VALUES(?,?,?,?,?,?)", (text, "queued", "", "phone", now, now))
            command_id = cur.lastrowid
            row = conn.execute("SELECT * FROM commands WHERE id=?", (command_id,)).fetchone()
        return _json_response(start_response, {"ok": True, "command": _row_to_command(row)})
    if path == "/api/agent/heartbeat" and method == "POST":
        with _connect() as conn:
            _state_set(conn, "desktop_seen", str(_now()))
            info = _status(conn)
        return _json_response(start_response, info)
    if path == "/api/agent/next" and method == "POST":
        now = _now()
        with _connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            _state_set(conn, "desktop_seen", str(now))
            row = conn.execute("SELECT * FROM commands WHERE status='queued' ORDER BY id ASC LIMIT 1").fetchone()
            if not row:
                conn.commit()
                return _json_response(start_response, {"ok": True, "command": None})
            conn.execute("UPDATE commands SET status='running', updated_at=? WHERE id=?", (now, row["id"]))
            conn.commit()
            command = _row_to_command(row)
            command["status"] = "running"
            return _json_response(start_response, {"ok": True, "command": command})
    if path == "/api/agent/poll" and method == "POST":
        # 合并心跳 + 取下一条指令，减少免费云主机的请求数和 CPU 时间。
        now = _now()
        with _connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            _state_set(conn, "desktop_seen", str(now))
            row = conn.execute("SELECT * FROM commands WHERE status='queued' ORDER BY id ASC LIMIT 1").fetchone()
            command = None
            if row:
                conn.execute("UPDATE commands SET status='running', updated_at=? WHERE id=?", (now, row["id"]))
                command = _row_to_command(row)
                command["status"] = "running"
            conn.commit()
            info = _status(conn)
        info["command"] = command
        return _json_response(start_response, info)
    if path == "/api/agent/result" and method == "POST":
        try:
            command_id = int(body.get("id"))
        except Exception:
            return _json_response(start_response, {"ok": False, "error": "bad_id"}, "400 Bad Request")
        status = "done" if str(body.get("status") or "done") == "done" else "error"
        reply = str(body.get("reply") or "")[:20000]
        now = _now()
        with _connect() as conn:
            conn.execute("UPDATE commands SET status=?, reply=?, updated_at=? WHERE id=?", (status, reply, now, command_id))
        return _json_response(start_response, {"ok": True})
    if path == "/api/commands/clear" and method == "POST":
        with _connect() as conn:
            conn.execute("DELETE FROM commands WHERE status IN ('done','error')")
        return _json_response(start_response, {"ok": True})
    return _json_response(start_response, {"ok": False, "error": "not_found"}, "404 Not Found")


MOBILE_HTML = r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>OPA · 官方服务器</title>
<style>
:root{--bg:#f6f4ef;--card:#fffdf9;--text:#24222d;--muted:#7d7888;--line:#e9e4da;--accent:#6f4de0;--soft:#f0ebff;--danger:#c84a3f;--ok:#2f9154}
*{box-sizing:border-box}html,body{margin:0;height:100%;background:var(--bg);color:var(--text);font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Noto Sans SC",sans-serif;-webkit-font-smoothing:antialiased}
body{display:flex;flex-direction:column}.top{padding:18px 16px 10px;display:flex;align-items:center;gap:11px;background:var(--card);border-bottom:1px solid var(--line)}
.logo{width:42px;height:42px;border-radius:14px;background:linear-gradient(145deg,#f2f5ff,#e8e4fb);display:flex;align-items:center;justify-content:center;flex:0 0 42px}
.logo svg{width:32px;height:32px}.title{font-size:16px;font-weight:700;letter-spacing:-.02em}.sub{font-size:11.5px;color:var(--muted);margin-top:2px}
.pill{margin-left:auto;display:inline-flex;align-items:center;gap:6px;font-size:11.5px;padding:6px 10px;border-radius:999px;background:#f1f0ec;color:var(--muted);white-space:nowrap}
.pill::before{content:'';width:7px;height:7px;border-radius:50%;background:#aaa}.pill.online{background:#e8f7ee;color:var(--ok)}.pill.online::before{background:var(--ok)}
.pill.offline{background:#fff1ec;color:#b35c2e}.pill.offline::before{background:#d8804d}
main{flex:1;overflow-y:auto;padding:16px 14px 12px;display:flex;flex-direction:column;gap:12px;max-width:720px;width:100%;margin:0 auto}
.card{background:var(--card);border:1px solid var(--line);border-radius:20px;padding:16px;box-shadow:0 8px 24px rgba(35,30,20,.045)}
.card h2{margin:0 0 6px;font-size:15px}.desc{font-size:12px;line-height:1.65;color:var(--muted);margin:0 0 12px}
input,textarea{width:100%;border:1px solid var(--line);border-radius:13px;background:#fff;padding:12px 13px;font:inherit;font-size:14px;color:var(--text);outline:none}
input:focus,textarea:focus{border-color:#a88df5;box-shadow:0 0 0 3px rgba(111,77,224,.12)}
textarea{min-height:88px;resize:vertical}button{border:none;border-radius:13px;padding:12px 16px;font:inherit;font-size:14px;font-weight:600;cursor:pointer;background:var(--accent);color:#fff}
button.ghost{background:var(--soft);color:var(--accent);font-weight:600}button:disabled{opacity:.55;cursor:not-allowed}
.row{display:flex;gap:8px;align-items:center}.row input{flex:1}.hint{font-size:11.5px;color:var(--muted);line-height:1.6;margin-top:8px}
.msg{display:flex;flex-direction:column;gap:6px;margin-bottom:12px}.msg.user{align-items:flex-end}.bubble{max-width:88%;padding:10px 14px;border-radius:18px;font-size:14px;line-height:1.65;white-space:pre-wrap;word-break:break-word}
.msg.user .bubble{background:var(--accent);color:#fff}.msg.agent .bubble{background:#f1efe9;color:var(--text)}
.meta{font-size:10.5px;color:var(--muted);padding:0 4px}.empty{text-align:center;color:var(--muted);font-size:13px;padding:28px 0}
.chips{display:flex;gap:8px;flex-wrap:wrap;margin-top:10px}.chip{border:1px solid var(--line);background:var(--soft);color:var(--accent);border-radius:999px;padding:7px 11px;font-size:12px;font-weight:500;cursor:pointer}
.composer{background:var(--card);border-top:1px solid var(--line);padding:10px 14px calc(10px + env(safe-area-inset-bottom));display:flex;gap:8px;align-items:flex-end}
.composer textarea{min-height:46px;max-height:120px;border-radius:16px;padding:11px 13px}.composer button{height:46px;padding:0 18px;border-radius:16px;flex:0 0 auto}
.foot{text-align:center;font-size:10.5px;color:var(--muted);padding:8px 0 2px}
.hidden{display:none!important}
</style>
</head>
<body>
<header class="top">
  <div class="logo"><svg viewBox="0 0 128 128" fill="none"><path d="M107.73 38.75A50.5 50.5 0 1 1 86.93 19" stroke="#23212E" stroke-width="15"/><path d="M55.1 78.3Q64 85.2 72.9 78.3" stroke="#23212E" stroke-width="5.6" stroke-linecap="round"/><g fill="#23212E"><rect x="38.75" y="53.7" width="10.5" height="18.6" rx="5.25"/><rect x="78.75" y="53.7" width="10.5" height="18.6" rx="5.25"/></g><circle cx="103.86" cy="22" r="11.1" fill="#8E5AEC"/></svg></div>
  <div><div class="title">OPA · 官方服务器</div><div class="sub">手机发指令，电脑端 OPA 执行</div></div>
  <span id="statusPill" class="pill">连接中…</span>
</header>
<main id="main">
  <section id="authCard" class="card">
    <h2>输入访问令牌</h2>
    <p class="desc">这是你注册的 OPA 官方服务器。首次使用需要在 OPA 电脑端「设置 → 官方服务器」复制访问令牌，只保存在这台手机上。</p>
    <div class="row"><input id="tokenInput" type="password" placeholder="粘贴访问令牌" autocomplete="off"><button onclick="saveToken()">连接</button></div>
    <div id="authError" class="hint" style="color:var(--danger)"></div>
  </section>
  <section id="chatCard" class="hidden">
    <div id="messages"><div class="empty">还没有指令。发一条给电脑上的 OPA 吧。</div></div>
    <div class="chips">
      <button class="chip" onclick="fillCmd('查看当前工作区有哪些文件')">查看工作区</button>
      <button class="chip" onclick="fillCmd('打开 GitHub 仓库列表，告诉我最近更新了哪些项目')">查看 GitHub</button>
      <button class="chip" onclick="fillCmd('截图看看我的电脑屏幕')">看电脑屏幕</button>
    </div>
  </section>
  <div class="foot">OPA · 开源个人智能体 · 官方中转服务器</div>
</main>
<form id="composer" class="composer hidden" onsubmit="sendCommand(event)">
  <textarea id="cmdInput" placeholder="给 OPA 发指令…"></textarea>
  <button type="submit" id="sendBtn">发送</button>
</form>
<script>
const TOKEN_KEY='opa_official_relay_token';
let token=localStorage.getItem(TOKEN_KEY)||'';
let timer=null,lastCount=-1;
function $(id){return document.getElementById(id)}
function setStatus(text,cls){const p=$('statusPill');p.textContent=text;p.className='pill'+(cls?' '+cls:'')}
async function api(path,opts={}){opts.headers=Object.assign({'X-OPA-Token':token,'Content-Type':'application/json'},opts.headers||{});const r=await fetch(path,opts);let data={};try{data=await r.json()}catch(e){}if(r.status===401){localStorage.removeItem(TOKEN_KEY);token='';showAuth('访问令牌不正确，请重新输入');throw new Error('unauthorized')}if(!r.ok)throw new Error(data.error||('HTTP '+r.status));return data}
function showAuth(msg){$('authCard').classList.remove('hidden');$('chatCard').classList.add('hidden');$('composer').classList.add('hidden');if(msg)$('authError').textContent=msg;$('tokenInput').value=''}
function showChat(){$('authCard').classList.add('hidden');$('chatCard').classList.remove('hidden');$('composer').classList.remove('hidden')}
function saveToken(){const v=$('tokenInput').value.trim();if(!v){$('authError').textContent='请先粘贴访问令牌';return}token=v;localStorage.setItem(TOKEN_KEY,v);$('authError').textContent='';showChat();refresh()}
function esc(s){return String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))}
function timeText(ts){try{return new Date(ts*1000).toLocaleTimeString([], {hour:'2-digit',minute:'2-digit'})}catch(e){return ''}}
async function refresh(){if(!token)return;try{const st=await api('/api/status');setStatus(st.desktop_online?'电脑在线':'电脑离线',st.desktop_online?'online':'offline');const data=await api('/api/commands');render(data.commands||[])}catch(e){if(e.message!=='unauthorized')setStatus('连接失败','offline')}}
function render(commands){const box=$('messages');if(!commands.length){box.innerHTML='<div class="empty">还没有指令。发一条给电脑上的 OPA 吧。</div>';lastCount=0;return}const html=[];commands.slice().reverse().forEach(c=>{html.push('<div class="msg user"><div class="bubble">'+esc(c.text)+'</div><div class="meta">'+timeText(c.created_at)+'</div></div>');if(c.reply){html.push('<div class="msg agent"><div class="bubble">'+esc(c.reply)+'</div><div class="meta">OPA · '+({done:'已完成',error:'出错'}[c.status]||c.status)+'</div></div>')}else{html.push('<div class="msg agent"><div class="meta">'+({queued:'等待电脑端接收…',running:'电脑端执行中…'}[c.status]||c.status)+'</div></div>')}});box.innerHTML=html.join('');const m=$('main');if(commands.length!==lastCount){lastCount=commands.length;setTimeout(()=>{m.scrollTop=m.scrollHeight},30)}}
async function refreshLoop(){await refresh();timer=setTimeout(refreshLoop,2500)}
function fillCmd(t){$('cmdInput').value=t;$('cmdInput').focus()}
async function sendCommand(ev){ev.preventDefault();const input=$('cmdInput'),text=input.value.trim();if(!text)return;const btn=$('sendBtn');btn.disabled=true;try{await api('/api/command',{method:'POST',body:JSON.stringify({text})});input.value='';await refresh()}catch(e){alert(e.message)}finally{btn.disabled=false}}
if(token){showChat();refreshLoop()}else{showAuth('')}
$('tokenInput').addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();saveToken()}});
$('cmdInput').addEventListener('keydown',e=>{if(e.key==='Enter'&&!e.shiftKey){e.preventDefault();$('composer').requestSubmit()}});
</script>
</body>
</html>"""


def application(environ, start_response):
    method = environ.get("REQUEST_METHOD", "GET").upper()
    path = urlparse(environ.get("PATH_INFO") or "/").path or "/"
    try:
        if path == "/" and method in {"GET", "HEAD"}:
            return _html_response(start_response, MOBILE_HTML)
        if path == "/health":
            return _json_response(start_response, {"ok": True, "service": "opa-official-relay"})
        if path.startswith("/api/"):
            body = _read_body(environ) if method in {"POST", "PUT", "PATCH"} else {}
            return _handle_api(path, method, environ, body, start_response)
        return _json_response(start_response, {"ok": False, "error": "not_found"}, "404 Not Found")
    except Exception as exc:
        try:
            return _json_response(start_response, {"ok": False, "error": "server_error", "message": str(exc)[:300]}, "500 Internal Server Error")
        except Exception:
            start_response("500 Internal Server Error", [("Content-Type", "text/plain; charset=utf-8")])
            return [b"server error"]


if __name__ == "__main__":
    # 本地调试：python3 official_relay.py，默认监听 127.0.0.1:8080。
    from wsgiref.simple_server import make_server

    host = os.environ.get("OPA_RELAY_HOST", "127.0.0.1")
    port = int(os.environ.get("OPA_RELAY_PORT", "8080"))
    print(f"OPA official relay listening on http://{host}:{port}")
    make_server(host, port, application).serve_forever()
