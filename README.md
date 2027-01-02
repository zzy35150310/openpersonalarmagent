<div align="center">
  <img src="docs/assets/opa-header.png" alt="OPA — Open Personal Agent" width="100%">
  <h1>OPA — Open Personal Agent</h1>
  <p><strong>One personal AI agent. Desktop office. Cloud overtime. Phone command.</strong></p>
  <p>An open-source, local-first personal AI agent that keeps working from your phone even when your computer is off.</p>
  <p>
    <a href="https://github.com/zzy35150310/openpersonalarmagent/releases/tag/v0.1.4"><img src="https://img.shields.io/badge/Download-macOS%20DMG-00b4ff?style=for-the-badge" alt="Download macOS DMG"></a>
    <a href="https://github.com/zzy35150310/openpersonalarmagent"><img src="https://img.shields.io/badge/Star-GitHub-1f2a44?style=for-the-badge&logo=github" alt="Star on GitHub"></a>
    <a href="https://dev.to/hexnomai/show-dev-opa-014-one-personal-ai-agent-that-keeps-working-when-your-computer-is-off-5ak9"><img src="https://img.shields.io/badge/Read-DEV%20post-0a0a0a?style=for-the-badge&logo=devdotto" alt="Read DEV post"></a>
  </p>
</div>

## The 20-second version

Your laptop is the **office**. A small cloud VPS is the **overtime desk**. Your phone is the **chat window**.

- Local OPA is online → phone messages are handled locally.
- Local OPA is offline → the cloud worker takes over the same Agent and replies from the cloud.
- Your laptop comes back → the cloud result is mirrored into the same local Agent conversation, with the same memory and persona files.

![OPA flow: phone → cloud → desktop](docs/assets/opa-flow.gif)

## Quick start

### Download the app (macOS arm64)

[**Download OPA 0.1.4 for macOS**](https://github.com/zzy35150310/openpersonalarmagent/releases/tag/v0.1.4) — DMG, ad-hoc signed. Right-click → Open on first launch.

### Run from source

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -e '.[dev]'
uvicorn apps.server.opaa.main:app --reload
```

Open `http://127.0.0.1:8000/docs` for the API, or use the desktop app. Source runs keep state in `state/opaa.db`; the macOS app keeps app data in `~/Library/Application Support/OPAA`.

## What's new in 0.1.4

- **Cloud takeover for offline computers** — phone relay tasks are claimed by the cloud worker only when the local node is offline.
- **Same Agent, same conversation** — cloud results are mirrored back into the original local Agent with its memory and persona files.
- **One-click cloud deploy** — only server address, SSH user, and password; the rest is automatic.
- **Mobile relay page** — starts polling immediately after the token is pasted, with cache disabled.
- **Email fallback** — EmailJS over HTTPS for hosts where outbound SMTP is blocked.
- **Agent selection** — the desktop UI remembers the selected Agent and defaults to the one bound to the phone/cloud relay.

**Honest status:** the macOS arm64 DMG is the tested build for 0.1.4. Windows and Android packages come from the earlier release and still need testers. Two local computers sharing one cloud workspace is not supported yet.

---

## 中文详细介绍

**大名：Open Personal Agent；常用名：Open-Pagent；短名：OPA。**

Open Personal Agent 是面向个人使用的开源智能体运行与管理环境。本仓库从可运行的控制面 MVP 起步，逐步接入模型、受控执行节点和桌面/Web 客户端。


## 功能亮点

- **一键部署云电脑**：首次启动或「电脑与文件 → 云服务器 SSH」只需服务器地址、SSH 用户名和密码；自动上传、语法校验、切换版本并启动云端 OPA。支持单实例锁、崩溃自动重启、双心跳、真实健康检查；服务器提供 cron 时还会安装开机恢复与每两分钟自愈，断开时自动清理。
- **同一个 AI 无缝接力**（0.1.4）：手机任务进入统一收件箱；本地在线且可执行时原子认领并接管，本地离线后云端接管。执行租约避免重复执行，掉线任务可恢复；长期记忆、最近对话和结果双向接续，云端结果回写原来的 Agent。
- **远程邮箱与人格文件**：QQ / 163 / 126 / Gmail / Outlook 通用 IMAP / SMTP；云端保留 `SOUL.md`、`USER.md`、`MEMORY.md` 和最近邮件历史。远程邮箱配置与执行模型独立保存，普通状态接口不回显授权码。
- **GitHub 绑定**：设置 → 插件里粘贴 GitHub Token 后，可查看仓库/Issue、创建 Issue，并管理 GitHub Codespaces 免费云电脑。
- **内置插件**：GitHub、Computer Use（本机桌面操作）、Pi 提示词优化，默认启用，可停用不可卸载。
- **AGENTS.md**：设置 → AGENTS.md 可直接编辑全局指令；每个 Agent 工作区中的 AGENTS.md 只对该 Agent 生效。
- **外观配色**：设置 → 外观与配色，支持跟随系统、白底黑字、黑底白字、紫黑、蓝黑、绿黑、暖纸和自定义颜色。
- **官方服务器手机远程操控**：纯标准库 WSGI 中转后端已开源在 `cloud_server/`；电脑端 OPA 在 设置 → 官方服务器 自动轮询，手机浏览器打开服务器网页输入访问令牌即可发指令（Android APK 也已改为直连官方服务器）。
- **多端安装包**：GitHub Releases 提供 macOS DMG、Windows ZIP（含 .exe 启动器）与 Android APK。

## 当前状态

当前切片提供 FastAPI 控制面、Agent 生命周期 API、OpenAI-compatible 模型适配器（含 SSE 流式输出）、显式工作区授权、文件变更记录与检查点、节点登记协议和 WebSocket 事件流。新增 `agent.run_started / agent.turn_started / agent.turn_finished / agent.run_finished` 运行事件与带调用 ID 的工具事件；模型请求会按完整回合裁剪旧历史，保留系统指令、当前任务和工具调用链，避免对话越长越慢。文件工具支持目录列表、分段读取、精确局部编辑和完整覆盖；命令优先使用 Docker，Docker 不可用时会在已经授权的本机工作区执行。桌面工具支持无视觉读屏、按控件文字点击、中文输入、打开应用、逻辑坐标截图与鼠标键盘操作；吉祥物只随真实任务状态变化。模型服务配置保存在 `state/providers.json`（文件权限 `0600`，不写入数据库或普通日志），服务重启后自动恢复，API 列表不回显 API Key。对话记录按 Agent 持久化，工作台刷新后可恢复历史消息并支持「新对话」清空。长期记忆按 Agent 保存在 SQLite `memories` 表，可在工作台增删，并在每次对话时注入系统提示词；内置 `memory_save` 工具允许模型按用户要求主动记录。

## 本地启动

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -e '.[dev]'
uvicorn apps.server.opaa.main:app --reload
```

API 文档：`http://127.0.0.1:8000/docs`

默认状态保存在 `state/opaa.db`，工作区根目录为 `workspaces/`。模型密钥保存在本机状态文件 `state/providers.json`（权限 `0600`，仅服务运行用户可读），请勿把该文件提交到版本库或分享给他人；生产部署需替换为系统密钥库等加密密钥存储。

## macOS 安装包（DMG）

`packaging/macos/build_dmg.sh` 会生成独立的 `Open Personal Agent.app`（常用名 Open-Pagent，Swift + WKWebView 壳应用，内置 PyInstaller 打包的控制面服务与 `node` 子命令）并制作 DMG 安装包：安装窗口带背景图与使用提示，App 与 `Applications` 快捷方式按固定位置排布，卷和 App 均带图标。

```bash
packaging/macos/build_dmg.sh "$HOME/Desktop/Open-Pagent-0.1.4-macOS-arm64.dmg"
```

打开 DMG 后将 `Open Personal Agent.app` 拖入 `Applications` 即可。双击启动后 App 会自动拉起内置服务（默认 `http://127.0.0.1:8000`，端口占用时顺延到 8001 等）并在窗口内打开工作台，退出 App 时自动结束内置服务。应用数据保存在 `~/Library/Application Support/OPAA`，服务日志位于 `~/Library/Logs/OPAA/server.log`。安装包为 ad-hoc 签名，若首次打开提示无法验证开发者，请在 `Open Personal Agent` 上点右键 → 打开。菜单「工具」→「显示本地节点命令」可查看用内置二进制启用本地节点（桌面截图/控制）的方法。

## 云服务器一键部署

只填 **服务器地址、SSH 用户名、密码**，端口和远程目录收在高级选项中。连接成功后会自动部署纯标准库云端运行时，不要求 Docker、pip 或 sudo。云端配置（含邮箱授权码与在线模型 Key）以 `0600` 保存；本机 Ollama 等局域网模型不会被误同步到云服务器。

部署使用暂存目录完成解压和语法检查后再切换 `runtime`，保留云端的 `state/`、`workspace/`、人格文件和历史。`supervisor.py` 负责 worker 崩溃重启、指数退避和优雅停止；worker 与 supervisor 都有单实例文件锁，避免 cron 和手动启动造成重复执行。支持 cron 的服务器会安装 `@reboot` 与每两分钟一次的健康拉起；不支持 cron 时仍保留进程级自动重启，并在界面明确标注。

「电脑与文件 → 检查真实心跳」通过 SSH 重新读取 `worker.status.json` 与 `state/supervisor.status.json`，显示在线状态、心跳、累计处理数和自动恢复次数，不把本机缓存当成云端在线证据。断开云服务器时会停止两类进程并清理 OPA 的 cron 项，不会删除用户其他 cron 配置。

云端可通过 `SOUL.md`（人格与回复风格）、`USER.md`（用户画像）、`MEMORY.md`（长期记忆）保持个性化；最近 6 轮邮件对话保存在 `state/history.jsonl` 并带入下一轮。附件仍只写入云端工作区 `inbox/`，危险命令拦截和 45 秒超时继续生效。

## Cloud/Local Node

控制面生成一次性配对码：`POST /api/nodes/pairing-codes`。在对应电脑上使用连接器配对，并明确映射授权工作区：

```bash
python -m runtime.nodes.connector pair --server http://127.0.0.1:8000 --code '<配对码>' --node-type local --workspace '<workspace-id>=/绝对工作区目录'
python -m runtime.nodes.connector run
```

配对前可运行 `python -m runtime.nodes.connector doctor --node-type local` 检查 Python、Docker、桌面依赖和图形会话。没有配对节点时，内置服务也能直接操作本机。连接器可提供无视觉读屏、截图、按文字点击、中文输入、打开应用、单键与组合键、滚动和拖拽；桌面任务只调度到 Local Node。「设置 → 电脑与文件」可直接验证文字读屏和截图，并可打开 macOS 系统权限设置。Agent 获取的截图会在节点任务列表提供查看入口，并通过受 `desktop.view` 保护的接口按需读取。配对与心跳会报告依赖和权限诊断文本；macOS、Windows 或 Linux 仍可能要求授予辅助功能或屏幕录制权限。读屏需要辅助功能权限，截图需要屏幕录制权限。服务端保存节点令牌哈希，连接器凭据文件使用当前用户权限（`0600`）。跨设备工作区同步尚未完成；Local Node 必须映射一个明确授权且本机可访问的工作区目录。

工作台会列出所选 Agent 最近 8 项节点任务及排队、执行、完成、失败或结果未知状态。运行中节点失联时，任务不会自动重放；请先检查设备实际状态再决定是否重新发起操作。

工作区检查点可以在工作台查看并恢复。恢复需要 Agent 的「修改文件」权限；每次恢复前都会保存当前状态作为安全检查点，因此恢复后仍能回到恢复操作前的文件状态。

Agent 通过工作区写入工具修改文本文件时，执行事件会记录文件路径、统一差异（unified diff）和前置检查点；在工作台点击「查看 Diff」可展开修改内容。

节点上的终端命令会在节点本地授权工作区创建最多 128 MiB 的快照，并返回文件差异。最近节点任务中可查看 Diff，或将恢复任务发回原节点；恢复同样先保存节点当前状态。节点快照保存在连接器凭据文件旁的 `checkpoints/` 目录，与服务端工作区检查点分开管理。

## Skills

Skills 是可选指令包，不需要插件运行时。内置 Skill 可在工作台「Skills」区按 Agent 启用；用户 Skills 放入 `skills/<skill-id>/skill.json` 和 `skills/<skill-id>/SKILL.md`。清单字段为 `id`、`name`、`description`、`required_permissions` 和 `entrypoint`（当前固定为 `SKILL.md`）。启用前必须授予所需权限；Skill 只提供工作指引，不会执行其中的代码，所有工具仍由执行层逐次检查权限。

## MCP

MCP 可按 Agent 添加本地标准输入输出服务。先在权限区分别启用「管理 MCP 服务」和「调用 MCP 工具」，然后填写服务名、可执行命令、参数 JSON，以及可选的子进程环境变量映射。映射只保存环境变量名，不保存密钥值；例如 `{"API_KEY":"OPAA_MCP_API_KEY"}` 会把服务进程环境中的 `OPAA_MCP_API_KEY` 传给子进程并命名为 `API_KEY`。OPA 不经过 shell 启动命令，添加时会启动配置的服务做连接检查。

MCP 服务由用户明确选择，按 Agent 保存配置；每次聊天期间只为该 Agent 建立服务会话，工具调用逐次检查 `mcp.call`。只添加信任的服务命令。当前支持本地标准输入输出传输，不包含远程 HTTP MCP、工具审批队列或强制 MCP 子进程沙盒；服务子进程仍以 OPA 服务账户运行。
