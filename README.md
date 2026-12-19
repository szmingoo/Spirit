# Spirit AI Company 公告工作台

当前版本已经改为**公告网页**，不发送邮件；公告与讨论正式保存到 PostgreSQL。

入口文件：[`dist/index.html`](D:/Spirit/dist/index.html)

## 技术栈

### 后端（`webapp/`）

- **Python + FastAPI + Uvicorn**：提供 API 并托管前端静态页面（入口 `webapp/main.py`，兼容入口 `webapp/server.py`）
- **PostgreSQL 17 + psycopg2**：持久化公告与讨论数据
- **LangGraph**：多 Agent 工作流编排（市场调研、公告生成、讨论、老板审批、研发介入）
- **Guardrails AI**（0.11.0）：部门输出入库前的结构、公开来源与方案完整性校验
- **Langfuse + OpenTelemetry**（OTLP HTTP 导出）：部门节点、每轮模型请求及网页工具调用的 trace 观测
- **LM Studio 本地模型**：默认 `minicpm-v-4.6`，通过 OpenAI 兼容接口调用；使用 `OPENAI_BASE_URL` / `MODEL_NAME` 配置，`OPENAI_API_KEY` 在启用认证时填写
- **网页工具**：`search_web` 使用 DDGS 搜索公开网页，`read_webpage` 使用 lxml 提取 HTML / 纯文本正文；仅允许访问公网网页
- **定时任务**：市场部每天北京时间 08:00 自动调研，另可调用 `/api/workflows/daily-market-research` 立即补跑

### 前端（`frontend/`）

- **React 19**（TypeScript 源码）
- **Vite 7 + @vitejs/plugin-react**：开发与构建，产物输出到 `dist/`

### 基础设施

- **Docker + Docker Compose**：`spirit-backend` 与 `spirit-postgres` 两个容器，含健康检查与数据卷
- **pytest**（`tests/`）：后端测试

## 运行

推荐通过 Docker 启动（后端同时提供静态网页和 PostgreSQL API）。先启动本机 LM Studio API 并加载模型：

```powershell
& "$env:USERPROFILE/.lmstudio/bin/lms.exe" server start --port 1234 --bind 0.0.0.0
# 仅在模型尚未加载时执行：
& "$env:USERPROFILE/.lmstudio/bin/lms.exe" load minicpm-v-4.6 --context-length 32768 --parallel 4 --identifier minicpm-v-4.6 --yes
```

根目录 `.env.docker` 的模型配置为：

```dotenv
OPENAI_BASE_URL=http://host.docker.internal:1234/v1
OPENAI_API_KEY=
MODEL_NAME=minicpm-v-4.6
```

LM Studio 启用认证时，填写其真实 API Key。`host.docker.internal` 供本机 Docker Desktop 容器访问宿主机；直接用 Python 启动时，将地址改为 `http://127.0.0.1:1234/v1` 并设置相同模型环境变量。后端不会自动加载 `.env.example` 或 `.env.docker`，后者由 Compose 的 `--env-file` 读取。

```powershell
cd frontend
npm install
npm run build
cd ..
docker compose --env-file .env.docker up -d --build
# 仅第一次初始化时执行 --init-db，日常启动不再导入示例讨论。
docker compose --env-file .env.docker exec spirit-backend python -m webapp.server --init-db
```

然后访问 `http://127.0.0.1:4173/`。详细说明见 [`docs/POSTGRES.md`](D:/Spirit/docs/POSTGRES.md)。

本地模型先按需调用 `search_web` 搜索、`read_webpage` 阅读原文，再使用 JSON Schema 生成最终结果（最多 8192 token）。来源只能引用本次成功读取的网页；搜索摘要不能代替原文。每次部门任务最多调用网页工具 6 次、收集 4 轮，工具失败会返回模型说明原因，不会伪造检索结果。当前模型需支持标准 `tool_calls`。电脑重启后需确认 LM Studio API 已启动且模型已加载。

在 `.env.docker` 中将 `SPIRIT_GUARDRAILS_ENABLED` 设为 `0` 可关闭 Guardrails AI 校验，设为 `1` 可开启（默认）。修改后运行 `docker compose --env-file .env.docker up -d --no-deps spirit-backend` 应用配置。直接用 Python 启动时，设置同名环境变量后重启后端。

网页读取支持 HTML 和纯文本，不执行网页 JavaScript，不登录网站，不下载 PDF。Docker 构建支持把本机已信任的 HTTPS 代理根证书以 PEM `.crt` 文件放入 `webapp/certs/` 后重建；这些本机证书不会提交到 Git，TLS 证书验证保持开启。

## 功能

- 公告首页展示市场部调研标题卡片；支持按制造业、跨境电商、本地服务筛选。
- 点击卡片进入对应的调研结果详情页，包含消费人数口径、市场判断、盈利情景、竞争对手、风险和来源。
- 详情页提供市场部 / 研发部 / 老板三方讨论区；正常运行时消息写入 PostgreSQL，数据库离线时不会假装保存。
- Enter 发送，Shift+Enter 换行；老板的消息先保存并显示，部门在后台分析和回复，期间可继续输入。
- 启用 Guardrails AI 后，部门输出入库前会校验结构、公开来源和方案完整性。校验失败时重试一次，仍失败则提示失败并保留老板消息。
- 老板用 `@市场部` 或 `@研发部` 提问时，对应部门 Agent 会先结合公告上下文检索公开网页，再给出结论和来源；研发部仍只在老板审批后介入。
- 老板批准后，首页卡片显示“已审核”；研发 Agent 给出交付时间、费用和 TDD 技术设计文档，保存到 PostgreSQL 并在详情页展示。流程在文档产出后结束。
- 市场部每天北京时间 08:00 自动调研 3 个 2C/2B/2G 软件机会，生成公告并在讨论区给老板发送简短汇报；今天也可调用 `/api/workflows/daily-market-research` 立即补跑。
- “继续补充调研”会把输入焦点切到市场部讨论，不会自动触发研发。

旧的邮件驱动原型文档见 [`docs/ARCHITECTURE.md`](D:/Spirit/docs/ARCHITECTURE.md)，其对应代码已删除，不属于当前公告网页运行路径。

后端入口是 [`webapp/main.py`](D:/Spirit/webapp/main.py)，使用 FastAPI + Uvicorn；兼容启动入口是 [`webapp/server.py`](D:/Spirit/webapp/server.py)。React 前端源码在 [`frontend/src`](D:/Spirit/frontend/src)，Vite 构建产物输出到 `dist/`。

多 Agent 审批流程见 [`docs/AGENT_WORKFLOW.md`](D:/Spirit/docs/AGENT_WORKFLOW.md)：LangGraph 编排市场调研、公告生成、讨论、老板审批和研发介入，Langfuse 记录节点 trace。讨论区随时可以 `@研发部`；交付时间、研发费用和两份文档在老板点击批准后生成。
