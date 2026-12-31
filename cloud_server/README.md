# OPA 官方中转服务器

OPA（OpenPersonalArmAgent）的手机远程操控后端：纯 Python 标准库 WSGI 应用，不依赖 Flask / Django，可直接部署到免费支持 WSGI 的平台（如 PythonAnywhere、PythonAnywhere 免费 Web 应用、任何支持 WSGI 的服务器）。

## 工作原理

```
手机浏览器（官方服务器网页）
        │  发指令 / 看回复（X-OPA-Token 鉴权）
        ▼
官方中转服务器（official_relay.py，SQLite 存指令队列）
        ▲  轮询取指令 + 回传执行结果（每 8 秒）
        │
电脑上的 OPA（设置 → 官方服务器，保持运行）
```

- 手机不需要和电脑在同一局域网，也不需要内网穿透。
- 电脑关机/离线时，指令会在服务器排队，电脑重新上线后继续执行。
- 访问令牌保存在服务器同目录 `config.json`，请勿提交到 Git。

## 文件

- `official_relay.py`：WSGI 入口 `application`，包含手机端网页 UI 与 JSON API。
- `config.example.json`：配置样例；复制为 `config.json` 并替换随机令牌。
- 运行后自动生成 `data/relay.db`（SQLite）。

## API

除 `GET /` 与 `GET /health` 外，所有 `/api/*` 都需要请求头 `X-OPA-Token: <token>`（或查询参数 `?token=`）。

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/` | 手机端网页：输入令牌、发送指令、查看回复、电脑在线状态 |
| GET | `/health` | 健康检查 |
| GET | `/api/status` | 电脑在线状态、排队/执行中数量 |
| POST | `/api/command` | 手机/客户端提交指令 `{ "text": "..." }` |
| GET | `/api/commands` | 最近 40 条指令与回复 |
| POST | `/api/commands/clear` | 清空已完成的指令 |
| POST | `/api/agent/heartbeat` | 电脑端心跳 |
| POST | `/api/agent/next` | 取最老的一条排队指令并标记 running |
| POST | `/api/agent/poll` | 合并心跳 + 取指令（桌面端默认使用，省请求数） |
| POST | `/api/agent/result` | 电脑端回传结果 `{ "id": 1, "status": "done", "reply": "..." }` |

## 部署到 PythonAnywhere（免费版可用）

1. 注册并确认邮箱，在 Dashboard 的 Web 页新建一个 Web App（选 Manual configuration，Python 3.12+）。
2. 把本目录上传到 `/home/<用户名>/opa_relay/`，并将 `config.example.json` 复制为 `config.json`，把 `token` 改成一串随机字符。
3. 编辑 Web 应用对应的 WSGI 配置文件（如 `/var/www/<用户名>_pythonanywhere_com_wsgi.py`）：

   ```python
   import sys
   sys.path.insert(0, "/home/<用户名>/opa_relay")
   from official_relay import application  # noqa: F401
   ```

4. 在 Web 页面点 Reload，打开 `https://<用户名>.pythonanywhere.com/health`，返回 `{"ok": true, "service": "opa-official-relay"}` 即部署成功。
5. 在电脑端 OPA 的「设置 → 官方服务器」填入服务器地址和同一个访问令牌，保存连接；电脑端会每 8 秒轮询一次。
6. 手机浏览器打开该网址，粘贴访问令牌即可发送指令。

> 免费账户每天有 CPU 时间限制，桌面端默认每 8 秒合并轮询一次（`poll_seconds` 可在连接配置中调整）；纯标准库 + SQLite 的单次请求开销很小。

## 本地测试

```bash
export OPA_RELAY_DATA=/tmp/opa-relay-data
export OPA_RELAY_CONFIG=/tmp/opa-relay-config.json
python3 -c 'import json; json.dump({"token":"test123"}, open("/tmp/opa-relay-config.json","w"))'
python3 official_relay.py  # 或使用 wsgiref / gunicorn 加载 application
```
