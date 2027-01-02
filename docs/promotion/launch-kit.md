# OPA 0.1.4 推广发布包

目标不是“发一篇就等爆”，而是用同一套素材，在一个周末里完成 3 个有人的地方投放，拿到第一批真实反馈。

- 仓库：https://github.com/zzy35150310/openpersonalarmagent
- Release：https://github.com/zzy35150310/openpersonalarmagent/releases/tag/v0.1.4
- DEV 文章：https://dev.to/hexnomai/show-dev-opa-014-one-personal-ai-agent-that-keeps-working-when-your-computer-is-off-5ak9
- README 头图：`docs/assets/opa-header.png`
- 流程动画：`docs/assets/opa-flow.gif`

---

## 1. 20 秒 Demo 视频分镜

竖屏 9:16 版本适合 B站/Shorts/小红书；横屏 16:9 版本放 README 和 Reddit。全程不需要露脸，录屏幕 + 字幕即可。

| 时间 | 画面 | 字幕 / 旁白 | 录制要点 |
| --- | --- | --- | --- |
| 0–3s | 手机浏览器打开 OPA 手机中继页，电脑屏幕是黑的/合盖 | “我的电脑关着。” | 先拍电脑合盖或黑屏，再切手机，3 秒内建立冲突 |
| 3–6s | 手机输入消息并发送：“帮我查一下今天的任务状态” | “我还是给同一个 Agent 发了条消息。” | 手指点击发送要有特写，字幕大一点 |
| 6–11s | 云端终端或状态页：`local_online=false`、`relay_online=true`、worker 认领任务并处理 | “本地离线，云端 OPA 自动接管。” | 用真实状态页/终端，不要做成假 UI；关键字段用高亮框圈出 |
| 11–15s | 手机收到回复，显示 `CLOUD_RELAY_OK` 或真实回复内容 | “回复来自云端，还是同一个 Agent。” | 停留 2 秒让观众看清回复 |
| 15–18s | 打开电脑，启动 OPA，切到同一个 Agent 对话：用户消息和云端回复已经出现在本地对话里 | “电脑回来，云端结果自动回写同一个对话。” | 这是全片最重要的镜头，必须清楚展示“同一个 Agent 对话” |
| 18–20s | OPA Logo + 仓库地址 + “One Agent. Same memory.” | “开源，免费，自己部署。” | 结尾放 `github.com/zzy35150310/openpersonalarmagent`，不要只放二维码 |

录制建议：

- 1080p / 30fps 起录，最后导出 MP4；README 用 GIF 控制在 5 MB 以内。
- 每个镜头只讲一件事，不要边操作边解释菜单。
- 字幕用中英双语或纯英文，海外平台发英文版。
- 如果真实云端回复不够稳定，可以多录几条挑最顺的一条，但不要伪造不存在的功能。
- 视频结尾不要说“最强”“颠覆”；说“开源、可以自己部署、欢迎反馈”更可信。

---

## 2. README 首屏改版

已经改好，核心结构：

1. 头图 `docs/assets/opa-header.png`：一句话卖点 + 版本号 + 仓库地址。
2. “20-second version”：办公室 / 加班工位 / 微信 三段比喻。
3. `opa-flow.gif`：手机 → 云端 → 桌面 三格动画。
4. Quick start：macOS DMG 下载 + 源码启动命令。
5. What's new in 0.1.4：只列 6 个能感知的变化。
6. Honest status：明确写清楚测试范围与限制，降低“又是吹的”反感。

---

## 3. Reddit 帖子

Reddit 不要同一段复制到所有 sub，按社区语气改写。先看每个 sub 的 self-promotion 规则，通常要求说明“我是作者”。

### r/selfhosted

标题：

> I built an open-source personal AI agent that keeps working from your phone when your computer is off

正文：

```text
Hi r/selfhosted,

I've been building OPA (Open Personal Agent), an open-source, local-first personal agent. The problem I wanted to solve: most "personal agent" setups stop working the moment your laptop sleeps or closes.

OPA runs a local agent on your computer and a small worker on a cheap cloud VPS. The idea is one Agent identity across three places:

- Desktop = the office (local workspace, files, approvals)
- Cloud VPS = the overtime desk (takes over when the local node is offline)
- Phone = the chat window (send commands through a relay page or email)

What's new in 0.1.4 is the offline handoff:

1. If my laptop is online, the phone message is handled locally.
2. If the laptop heartbeat disappears, the cloud worker claims pending relay tasks, runs them in the cloud workspace, and replies to the phone.
3. When the laptop comes back, the cloud result is mirrored into the same local Agent conversation.

What I actually tested: macOS app + free Uppcoder container + PythonAnywhere relay page. I closed the local app completely, sent a phone message, got a cloud reply, then restarted the local app and saw the same user/assistant turn in the same Agent conversation. Unit tests: 29 passed.

Honest limitations:
- Only the macOS arm64 DMG is tested for 0.1.4. Windows/Android builds are older and need testers.
- Two local computers sharing one cloud workspace is not supported yet.
- The mobile page is a hosted web relay, not a native push app yet.

Repo: https://github.com/zzy35150310/openpersonalarmagent
Release: https://github.com/zzy35150310/openpersonalarmagent/releases/tag/v0.1.4

I'd love feedback on the architecture and on what would make this actually useful for self-hosted setups.
```

### r/LocalLLaMA

标题：

> OPA 0.1.4 – a local-first personal agent with cloud takeover when your computer is off

正文重点放在本地优先、模型配置和记忆文件，不要只发链接：

```text
I'm building OPA, an open-source local-first personal agent runtime. It uses OpenAI-compatible model providers, keeps API keys in a local 0600 config file (not the database), and stores persona/memory in SOUL.md / USER.md / MEMORY.md.

The new 0.1.4 feature is a handoff between the local node and a cloud worker:

- Local online → phone task runs locally.
- Local offline → cloud worker claims the task via the relay and replies.
- Local comes back → cloud result is mirrored into the same local Agent conversation.

I tested it end-to-end with my local macOS app closed, a free cloud container doing the takeover, and a hosted relay page. It's still early; Windows/Android builds need testing and multi-local-node sync isn't done.

Repo + details: https://github.com/zzy35150310/openpersonalarmagent

Curious whether this local/cloud split is useful to people running Ollama or other local OpenAI-compatible servers, and what you'd change about the memory/handoff model.
```

### r/SideProject

标题：

> I built an open-source personal AI agent that keeps working when my laptop is closed

正文短一些，讲 build story 和 demo：

```text
I got tired of personal AI agents that die when the laptop sleeps. So I built OPA: the laptop is the office, a small cloud VPS is the overtime desk, and your phone is the chat window.

The 20-second demo: phone sends a message while the computer is off → cloud worker replies → computer comes back → the same conversation appears in the local Agent.

Open source, macOS DMG available, source runs with FastAPI. Early build, honest limitations listed in the README.

Repo: https://github.com/zzy35150310/openpersonalarmagent
```

---

## 4. Hacker News（Show HN）

发布时间建议：美国东部工作日上午 8–10 点（北京时间晚上 9–11 点左右），发完至少守评论 2 小时。

标题：

> Show HN: OPA – one personal AI agent across desktop, cloud and phone

URL 填仓库地址。

首条评论：

```text
Author here. I built OPA because I wanted one personal agent that doesn't stop when my laptop closes.

The setup: a local-first agent runs on my computer; a small cloud worker runs on a cheap VPS; my phone talks to a relay page. When the local heartbeat disappears, the cloud worker takes over pending phone tasks and replies. When the local app comes back, it mirrors the cloud result into the same Agent conversation.

It's Python/FastAPI locally and a single-file standard-library cloud daemon. v0.1.4 was tested end-to-end on macOS + a free cloud container + a hosted relay page. It is not production-ready: only macOS arm64 is tested for this release, multi-local-node sync is missing, and the mobile relay is a web page rather than push notifications.

Repo and demos: https://github.com/zzy35150310/openpersonalarmagent

Happy to answer questions about the handoff design or what I got wrong.
```

HN 注意事项：

- 不要买票、不要找朋友集体 upvote，容易被反噬。
- 标题不要写 “revolutionary”“best”；`Show HN:` 开头，后面一句话说清楚。
- 评论里有人质疑时先承认限制，再解释设计，不要争辩。

---

## 5. 中文社区

### V2EX（分享创造节点）

标题：

> 我做了一个开源个人 Agent：电脑关机后还能用手机指挥，开机后对话自动同步回来

正文：

```text
最近在做 Open Personal Agent（OPA），开源地址：https://github.com/zzy35150310/openpersonalarmagent

核心想法：一个个人 Agent，不要因为电脑关机就失联。

- 电脑是办公室：本地工作区、文件、权限审批
- 云服务器是加班工位：本地离线时接管手机发来的任务
- 手机是微信：通过网页中继发指令、收回复

0.1.4 做了离线接力：本地在线时本地处理；本地心跳消失后云端 worker 认领任务并回复手机；电脑重新开机后，云端结果回写到本地同一个 Agent 的对话里。

目前真实测过：macOS 客户端 + 免费云容器 + PythonAnywhere 手机中继页。关掉本地 App，用手机发消息能收到云端回复；重新打开本地 App，同一条对话会出现在原来的 Agent 里。单测 29 个通过。

限制也写清楚：0.1.4 只测了 macOS arm64，Windows/Android 是旧包还需要测试；两台本地电脑共享一个云端工作区还不支持；手机中继是网页，不是原生推送。

想请教下：这种“本地 + 云端 + 手机同一个 Agent”的形态，你们会用在什么场景？欢迎拍砖。
```

### 少数派 / 即刻短文案

> 做了个开源个人 Agent「OPA」：电脑是办公室，云服务器是加班工位，手机是下命令的微信。电脑关着也能用手机指挥，云端会接管；电脑再开机，同一条对话自动回到本地同一个 Agent。v0.1.4 已发布，macOS 包可下，源码开源。仓库：https://github.com/zzy35150310/openpersonalarmagent

### B站视频标题 / 简介

标题：

> 我做了一个电脑关机也能用的开源个人 Agent：手机下命令，云端加班，开机自动同步

简介：

```text
开源仓库：https://github.com/zzy35150310/openpersonalarmagent
Release：https://github.com/zzy35150310/openpersonalarmagent/releases/tag/v0.1.4

这个视频演示 OPA 0.1.4 的离线接管：电脑关着 → 手机发消息 → 云端同一个 Agent 接管回复 → 电脑开机 → 对话回到本地同一个 Agent。
目前只实测了 macOS arm64，Windows/Android 还在找测试者，欢迎反馈。
```

---

## 6. 发布节奏

- **第 1 天**：DEV 已发；发 r/selfhosted，间隔 5–6 小时发 r/LocalLLaMA，避免同一时间刷屏。
- **第 2 天**：发 Hacker News Show HN；同一天晚上发 V2EX。
- **第 3 天**：发 B站/即刻/小红书短视频版；给所有评论和 issue 回一轮。
- **第 4–7 天**：把高频问题补进 README 的 FAQ，再发一条“根据反馈修了什么”的更新帖。

## 7. 常见问题回复模板

**“这跟普通聊天机器人有什么区别？”**

> 普通聊天机器人只在网页里；OPA 有本地工作区、文件权限、检查点和本机/云端执行节点。0.1.4 的重点是本地离线时云端接管手机任务，回来后写回同一个 Agent 对话。

**“和 OpenClaw 比呢？”**

> OpenClaw 很强，社区也大；OPA 目前更聚焦“同一个 Agent 在本地和云服务器之间接力”这个点，尤其是电脑关机后手机仍能下命令、开机后对话回写。它还很早期，欢迎具体的功能对比反馈。

**“为什么只有 macOS 包？”**

> 0.1.4 只实测了 macOS arm64 DMG；Windows/Android 是旧版本构建，需要测试者帮忙验证。源码本身可以直接在本地跑。

## 8. 不要做

- 不买 Star、不找机器人刷评论。
- 不在同一个时间把同一段文案复制到所有社区。
- 不宣称“生产可用”“完全替代某某”，把限制写清楚反而更容易获得信任。
- 不把“Star 数”当唯一指标；先看访客、clone、issue 和陌生人的真实反馈。
