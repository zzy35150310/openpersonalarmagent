# OPA 架构参考与引用边界

本文件记录设计参考，不表示这些项目为 OPA 背书，也不表示 OPA 复制了它们的代码。

| 项目 | 许可证 | 参考点 | OPA 的处理方式 |
|---|---|---|---|
| [earendil-works/pi](https://github.com/earendil-works/pi) | MIT | 极简 Agent loop、上下文转换、运行/轮次/工具事件、扩展边界 | 用 Python 自研等价机制；保留 OPA 自己的四档授权与工作区安全层 |
| [OpenHands/OpenHands](https://github.com/OpenHands/OpenHands) | MIT | 开发任务事件流、隔离执行 | 继续强化检查点、Diff、Docker/本机工作区执行 |
| [midea-ai/SemaClaw](https://github.com/midea-ai/SemaClaw) | MIT | 个人 Agent 的权限桥、插件/Skill/MCP 分层 | 参考默认关闭与按需启用原则，不引入其运行时 |
| [langchain-ai/langgraph](https://github.com/langchain-ai/langgraph) | MIT | 有状态编排、检查点、人机中断 | 作为后续可恢复长任务的参考，当前不增加重型依赖 |
| [crewAIInc/crewAI](https://github.com/crewAIInc/crewAI) | MIT | planner/worker/reviewer 分工 | 后续仅做可选 Reviewer，不改变默认单 Agent 体验 |
| [ZJU-REAL/HugAgentOS](https://github.com/ZJU-REAL/HugAgentOS) | Apache-2.0 + Additional Terms（GitHub 标为 NOASSERTION） | 持久任务、租约恢复、防重复执行、审查闭环 | 只参考公开架构思想；未复制代码，引用代码前必须单独审查附加条款 |

## 当前实现对应关系

- `core/agent/context.py`：确定性的上下文整理，不生成虚构摘要。
- `apps/server/opaa/main.py`：运行、轮次、工具调用事件与权限检查；保留 OPA 自有协议。
- `runtime/cloud/supervisor.py`：自研云端单实例监督、崩溃重启与心跳。
- `runtime/cloud/agent_daemon.py`：自研纯标准库邮件通道、危险命令拦截、人格与最近对话。
- `runtime/nodes/cloud_deploy.py`：自研 SSH 暂存部署、版本切换、cron 自愈与健康检查。

OPA 的“控制面 + 本机节点 + 官方手机中继 + 个人 SSH 云电脑”、四档授权、中文桌面控制与低资源本地模型适配均保持自研。若后续复制任何 MIT 项目代码，必须同时保留原版权声明和许可证文本，并在此注明具体文件。
