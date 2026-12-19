# LangGraph + Langfuse Agent 流程

后端现在使用 LangGraph 编排三个角色：市场部、研发部和老板审批门。FastAPI 负责 API 与 PostgreSQL 持久化，LangGraph 节点只返回结构化结果，由 FastAPI 写入数据库。

市场部和研发部是两个独立的部门 Agent，由 LangGraph 调用各自的角色定义，再通过本机 LM Studio 的 OpenAI 兼容接口调用 `minicpm-v-4.6`。Docker Desktop 后端使用 `http://host.docker.internal:1234/v1`，宿主机直接运行使用 `http://127.0.0.1:1234/v1`，未启用认证时密钥可留空。Agent 读取公告和最近讨论，针对老板问题分析；涉及现状、竞品和价格时，可调用 `search_web` 和 `read_webpage` 取得公开依据。老板的消息先保存并立即显示，对应部门再后台分析和回复；期间可继续输入和发送。模型启动及配置见根目录 README。

### 本地模型的网页工具

`webapp/web_tools.py` 只注册两个工具：`search_web(query, max_results=5)` 返回公开网页搜索结果；`read_webpage(url)` 返回网页最终地址、标题、正文、抓取时间和截断标志。搜索使用 DDGS，无需额外 API Key；网页正文使用 lxml 提取，不执行 JavaScript，也不登录网站。读取会校验 URL、DNS 地址及重定向，连接到已校验的公网 IP，拒绝内网、本机、认证 URL 和非网页文件。本机代理的 `198.18.0.0/15` fake-IP DNS 答案通过 Cloudflare DoH 重新解析为真实公网地址，仍不连接保留地址。

`webapp/agent_runner.py` 在资料收集阶段向模型提供工具定义，执行标准 `tool_calls` 并回传 `role=tool` 消息；资料收集完成后，移除工具定义，使用 JSON Schema 生成最终结果。每次部门任务最多 4 轮、6 次工具调用，单页最多读取 1 MB / 返回 5000 字符，总资料预算 18000 字符，所有操作共用部门任务超时。相同请求在本次任务内复用结果，校验重试保留已有证据。最终来源必须属于本次成功读取的网页；仅搜索到或读取失败的 URL 不能作为引用。工具异常返回给模型，由模型说明资料不足，完整调研仍需通过既有证据要求。

配置 Langfuse 后，两个工具以 `tool` 类型记录在部门调用链中；每轮模型请求以 `generation` 类型记录，资料收集名为 `llm-collect`，最终输出名为 `llm-final`。它们挂在同一个部门节点下，按时间可以查看模型请求、工具执行、结果回传和最终回答；模型响应中的 `tool_calls.id` 与下一轮输入中的 `tool_call_id` 对应。模型请求记录模型名、请求正文、响应、耗时及接口实际返回的 token 用量，不记录 API Key 或鉴权请求头。工具缓存命中和参数校验失败不会进入实际工具函数，其状态保留在输出校验记录中。计算、数据库操作、审批等能力不在工具列表内。

市场部覆盖各行业、社会需求和衣食住行，支持 2C、2B、2G 三类方向。筛选重点是“软件能解决什么问题、谁使用、谁决策、谁付费或采购、研发能否实现、收入与成本如何”。公告包括软件赋能方案和研发可行性，收益只按证据与假设估算。

市场部每天北京时间 08:00 自动启动三项调研；每项生成独立公告、PostgreSQL 工作流记录和一条市场部给老板的简短汇报。范围包括 2C、2B、2G、社会需求、衣食住行和产业服务。也可通过 `POST /api/workflows/daily-market-research` 立即触发当天批次；同一日期只运行一次。状态可通过 `GET /api/workflows/daily-market-research/status` 查询。

```text
市场调研 Agent
      ↓
公告生成 Agent
      ↓
公告详情页 + 市场部讨论
      ↓
老板拍板（审批门）
      ├─ 未批准：研发部保持待命
      └─ 已批准：首页卡片显示“已审核”
                 ↓
             研发 Agent 给出交付时间、费用和 TDD
                 ↓
             文档入库并展示，流程结束
```

核心实现：

- [`webapp/agent_graph.py`](D:/Spirit/webapp/agent_graph.py)：LangGraph 状态图和角色节点。
- [`webapp/main.py`](D:/Spirit/webapp/main.py)：FastAPI 路由、审批门、消息持久化和工作流运行记录。
- `workflow_runs`：记录每次市场调研、市场讨论、老板审批和研发介入的状态 JSON。
- `approvals.rd_plan`：保存研发部给出的 `RD ID`、交付时间、费用、范围与 TDD。

## 讨论规则

老板在公告详情页向部门提问时，后端在同一事务保存老板消息与 `agent_reply_jobs`，立即返回 `201`。后台工作线程调用 LangGraph，按配置完成校验后单独保存回复。前端轮询任务状态和新消息；失败时保留问题并支持重试回复。队列持久化在 PostgreSQL，进程重启后恢复未完成任务。单个数据库的 worker 使用 PostgreSQL advisory lock，避免多进程重复领取。

首次进入空讨论区，通过幂等的 `POST /api/announcements/:id/brief` 从当前公告提炼市场部简报并保存。刷新不会重复插入。清空讨论后不再回退显示内置假对话。

Enter 发送，Shift+Enter 换行，中文输入法选词中的 Enter 不发送。消息入库期间显示“发送中”，部门思考状态展示在聊天记录里。

讨论输入支持 `@市场部`、`@研发部`、`@老板`。老板在讨论区 `@研发部` 去做时，首页卡片从「待老板确认」变为「已交研发」，研发部只回复研发周期，不写 TDD。市场部和研发部的回复会使用 `@老板` 明确回指老板。

老板点击批准后，审批接口启动 `owner_approval → rd_execution`，自动写入研发部首条消息，并给出：

- 针对当前公告产品的交付时间和费用估算，注明人天和成本假设；
- TDD 技术设计文档：架构、数据、接口、流程、测试和风险。

不设置 TDD 二次审核门、编码按钮或自动编码动作。再次点击批准不会重复生成文档和消息。

## Guardrails AI

`SPIRIT_GUARDRAILS_ENABLED=1` 启用以下规则。设为 `0` 时跳过 Guardrails AI 校验和它触发的重新生成，审计记录为 `skipped`。后端仍解析模型的结构化 JSON。LM Studio 路径会从 `sources` 移除未经本次读取的网页引用，并保留回复正文。

使用 `guardrails-ai==0.11.0`，在后端进程中运行；校验在本机进行，不需要 Guardrails 云服务。`webapp/output_guards.py` 是结构与业务规则的唯一来源，LM Studio 请求中的 JSON Schema 和兼容 Codex 路径的输出 schema 从同一组 Pydantic 模型生成。

- 所有回复：严格 JSON 类型、长度和必填字段，必须面向 `@老板`，拦截已知空泛确认模板。
- 来源：只接受无内嵌账号密码的公开 HTTP/HTTPS 链接，拒绝本地地址和非网页协议。
- 完整市场调研：必须填写购买者、规模口径、盈利、竞品、风险、软件方案、研发可行性并提供来源；普通知识问答不强制来源。
- 首次研发方案：必须给交付时间、费用、范围和 TDD。
- 失败时由原部门根据错误重新生成一次，最多两次调用，共用总超时；仍不通过则标记任务失败，不入库为部门消息。校验状态及重试摘要保存在工作流/任务 JSON 中，可通过 Langfuse 节点追踪。

这些本地规则校验结构和明确约束，不等于事实核查，也不能证明来源内容真实或保证项目盈利。

## Langfuse

LangGraph 节点使用 Langfuse `observe` 记录 trace/span。配置以下环境变量后启用远程追踪；没有密钥时，业务流程仍可运行，只跳过远程观测：

```powershell
$env:LANGFUSE_PUBLIC_KEY = "pk-lf-..."
$env:LANGFUSE_SECRET_KEY = "sk-lf-..."
$env:LANGFUSE_HOST = "https://cloud.langfuse.com"
```

不要把 Langfuse 密钥写入前端。`webapp/department_agents.py` 定义两个角色，`webapp/agent_runner.py` 执行真实模型调用。`SPIRIT_AGENT_TIMEOUT` 控制超时（普通问答默认 240 秒，完整调研默认 600 秒）。未配置 `OPENAI_BASE_URL` 的非 Docker 启动仍可回退到本机已登录的 Codex CLI，`SPIRIT_CODEX_EXECUTABLE` 可指定执行器；该路径使用只读权限和公开检索。

### 本地 Docker Langfuse

项目已在 `.infra/langfuse` 放置 Docker Compose 配置和本地登录网关。启动：

```powershell
cd D:\code\Spirit\.infra\langfuse
docker compose -f docker-compose.yml up -d
```

本地界面是 `http://127.0.0.1:3000`，Langfuse 自用 PostgreSQL 是 `127.0.0.1:55433`，Redis 是 `127.0.0.1:16379`，ClickHouse 是 `127.0.0.1:18123`，不会占用项目 PostgreSQL 的 `55432`。停止容器使用 `docker compose ... down`；不要在没有备份确认时使用 `down -v`。

FastAPI 使用根目录 `.env.docker` 中的本地 `LANGFUSE_HOST`、`LANGFUSE_PUBLIC_KEY` 和 `LANGFUSE_SECRET_KEY`。这些密钥只给后端使用，不放到 React 前端。

Docker Desktop 中的后端通过 `LANGFUSE_HOST=http://host.docker.internal:3000` 访问宿主机上的 Langfuse；在宿主机直接运行 Python 时使用 `http://127.0.0.1:3000`。修改 `.env.docker` 或后端代码后，在项目根目录运行 `docker compose --env-file .env.docker up -d --build --no-deps spirit-backend` 更新后端。

追踪界面为 `http://127.0.0.1:3000/project/spirit-agent`。本地 Langfuse v4 使用 `GET /api/public/v2/observations` 查询观测记录；查询时限定起止时间，并按 `traceId` 聚合、按 `parentObservationId` 还原父子关系。旧版 `/api/public/traces` 在 v4 的 `events_only` 模式下返回 404，不代表服务离线。

若追踪中只有 `llm-collect` / `llm-final` 而没有工具节点，检查模型响应的标准 `tool_calls` 字段。把工具名或参数写在普通 `content` 文本里不会执行工具，也不会产生工具节点；需要本地模型及 LM Studio 的工具调用格式支持。

登录入口 `http://127.0.0.1:3000/auth/sign-in` 使用用户名 `admin` 和本地密码 `123456`，无需输入邮箱。网关提供独立的用户名登录页，获取 CSRF token 后，把用户名映射为内部账户 `admin@spirit.local`，交由 Langfuse 原有认证接口校验密码和建立会话；登录后只跳转至本站页面。登录页及逻辑分别为 `.infra/langfuse/login.html` 和 `.infra/langfuse/local-login.js`。原始端口 `3001` 仅用于本机诊断。

本地网关提供常用菜单、按钮和标签的中文显示，右下角可切换 English。它是本地界面词典，不是官方完整中文语言包；追踪正文、提示词、代码和模型输出保持原文。文件为 `.infra/langfuse/local-zh.js`。
