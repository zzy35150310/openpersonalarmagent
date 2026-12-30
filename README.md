# OpenPersonalArmAgent（OPAA）

One Agent. Every Device. Your Own Intelligence.

OPAA 是面向个人使用的开源智能体运行与管理环境。本仓库从可运行的控制面 MVP 起步，逐步接入模型、受控执行节点和桌面/Web 客户端。

## 当前状态

当前切片提供 FastAPI 控制面、Agent 生命周期 API、OpenAI-compatible 模型适配器、显式工作区授权、文件变更记录与检查点、节点登记协议和 WebSocket 事件流。Docker 沙盒适配器会检测 daemon；Docker 不可用时返回明确错误。

## 本地启动

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -e '.[dev]'
uvicorn apps.server.opaa.main:app --reload
```

API 文档：`http://127.0.0.1:8000/docs`

默认状态保存在 `state/opaa.db`，工作区根目录为 `workspaces/`。模型密钥通过 API 请求提交后仅保存在服务进程内存，不会写入数据库或日志；生产部署需替换为加密密钥存储。
