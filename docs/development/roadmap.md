# 开发计划

## 已实现（当前迭代）

- Agent 对话历史持久化到本地 SQLite，可通过 `GET /api/agents/{id}/messages` 读取并支持清空（「新对话」）。
- 工作台刷新后恢复当前 Agent 的对话历史；WebSocket 实时推送模型流式文本增量（`agent.delta`）与工具调用状态。
- 模型 Provider 配置持久化到 `state/providers.json`（`0600`），服务重启后自动恢复；列表不返回 API Key，支持删除。
- 对话支持 OpenAI-compatible SSE 流式输出（`capabilities` 包含 `stream` 时启用），支持流式分片中的工具调用参数累积。
- 桌面可选依赖补充 Pillow，修复 pyscreeze 无法截图的问题；已在 macOS 上用已配对 Local Node 完成真实桌面截图端到端验证。
- macOS 安装包：`packaging/macos/build_dmg.sh` 生成带图标、背景、Applications 拖拽布局与卷图标的 DMG；`OPAA.app` 使用 Swift + WKWebView 壳，内置 PyInstaller 打包的控制面与节点 CLI；退出 App 自动结束内置服务。
- 长期记忆（P1）：按 Agent 保存在 SQLite `memories` 表，工作台可查看、添加、删除；对话时最近 50 条注入系统提示词；内置 `memory_save` 工具允许模型在用户要求时主动记录长期偏好。
- OpenAI-compatible 工具调用循环；内置工作区读取、工作区写入、Docker 沙盒命令。
- 工具执行层检查工作区和终端权限；路径逃逸拒绝；工作区写入和沙盒命令之前自动创建检查点。
- 模型目录预设 OpenAI、DeepSeek、Kimi、GLM 与自定义兼容服务，并显式声明各 Provider 能力。
- 模型 API Key 不进入普通 API 响应，只在当前服务进程内存中保存。
- 浏览器管理页可以选择常见模型服务、自动填写服务地址/模型名，并按服务能力启用工具调用。
- Cloud/Local 节点一次性配对、令牌认证、资源/能力/工作区登记、心跳、任务轮询、事件回传、结果回传、撤销及离线任务重新排队。
- Local Node 可选桌面扩展支持屏幕截图、坐标点击、文字输入、单键与组合键、滚动和拖拽；分别受 `desktop.view` 与 `desktop.control` 权限保护。节点面板提供不依赖模型的截图连通性检查。当前没有真实桌面环境的端到端验收记录。
- 工作台展示最近 8 项节点任务状态；已开始任务遇节点失联时标为结果未知，不自动重放。
- 工作区检查点可列出并从 Web 工作台恢复；恢复要求 `workspace.write`，恢复前创建可再次回滚的安全检查点。
- 工作区写入事件携带文件路径、unified diff 与前置检查点，可在工作台展开查看。
- 节点终端命令在原执行节点创建本地工作区快照并返回文件差异；恢复任务定向发回同一节点，要求 `workspace.write` 和节点 `workspace.restore` 能力。
- Skills 使用声明式 `skill.json` 与 `SKILL.md`；按 Agent 启用，启用前核对权限，内容只作为指令注入对话，不执行 Skill 文件代码。
- MCP 支持按 Agent 配置本地标准输入输出服务；自动发现工具、复用单次聊天会话并逐次检查 `mcp.call`，服务管理单独要求 `mcp.configure`。
- Python Node 连接器支持在显式映射的工作区通过 Docker 沙盒执行命令任务。

## P0 切片

1. 建立 FastAPI 控制面、Agent 生命周期和事件持久化。
2. 接入 OpenAI-compatible Provider Adapter，并验证模型切换不改变 Agent Runtime。
3. 加入授权工作区文件读写、Diff、检查点与恢复。
4. 加入权限策略和 Docker Sandbox 适配器，Docker 不可用时拒绝执行。
5. 定义 Cloud/Local 共用 Node Protocol 与节点状态 API。
6. 提供最小 Web 管理入口和部署配置，再补齐安全隔离与集成验收。

## P1

长期记忆、定时任务、手机审批、VPS 安装器、图形云桌面、远程 HTTP MCP、MCP 工具审批和文件同步。

## P2

Multi-Agent、能力图谱、技能与插件市场、开发者 SDK 和评估系统。

## 当前阻塞

Docker daemon 未启动，因此终端沙盒命令（`sandbox_command`）仍不可用；启动 Docker 后 Local Node 心跳会自动上报 `sandbox.command` 能力。控制面本地开发暂用 SQLite，尚无用户认证与多租户隔离。模型目录默认值会随 Provider 官方发布调整；用户仍可编辑 API 地址和模型名称。审批队列（`WaitingApproval` 的实际审批流程）、流式 responses 格式、跨设备工作区同步尚未实现。MCP stdio 子进程没有强制沙盒，配置只适用于信任的本地服务；配对码与用户认证/API 授权尚需生产级身份层保护，因此配对 API 只能在可信的本地或受保护环境使用。
