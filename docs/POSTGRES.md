# PostgreSQL 持久化

当前公告板的正式数据源是 PostgreSQL：

- `announcements`：市场部公告、调研标题、规模口径、盈利情景、竞争对手和验证门槛。
- `discussion_messages`：市场部、研发部和老板在每份公告下的讨论记录。
- `approvals`：老板在详情页批准研发后的 `RD-...` 项目登记。

## Docker 启动（推荐）

项目提供了单独的 PostgreSQL 容器配置，镜像是本仓库 `infra/postgres` 基于官方 `postgres:17` 打出来的 `spirit-postgres:17`。主机端口是 `55432`，容器内部仍使用 PostgreSQL 默认端口 `5432`，不会占用本机已有的 `5432`。数据在 Docker volume `spirit_postgres17_data`。

```powershell
docker compose --env-file .env.docker up -d
docker compose --env-file .env.docker ps
```

容器名是 `spirit-postgres`，数据保存在 Docker volume `spirit_postgres_data`。首次启动后初始化表和公告数据：

```powershell
$env:DATABASE_URL = "postgresql://spirit:spirit_local_dev_2026@127.0.0.1:55432/spirit_company"
python -m webapp.server --init-db
```

停止网站数据库容器但保留数据：

```powershell
docker compose --env-file .env.docker stop
```

删除容器但保留数据卷：

```powershell
docker compose --env-file .env.docker down
```

只有确认不再需要这套数据时，才删除数据卷：

```powershell
docker compose --env-file .env.docker down -v
```

## 非 Docker 启动

如果你改用其他 PostgreSQL 实例，设置连接串（不要把真实密码写入仓库）：

```powershell
$env:DATABASE_URL = "postgresql://postgres:postgres@localhost:5432/spirit_company"
python -m webapp.server --init-db
python -m webapp.server
```

浏览器打开 `http://127.0.0.1:4173/`。FastAPI 会同时提供 React 构建产物和 `/api/*` 接口。页面顶部显示 `PostgreSQL 已连接` 时，公告加载、讨论发送和研发批准都会写入数据库；数据库离线时，页面仍可展示内置的只读演示内容，但发送讨论和批准按钮会拒绝写入并提示连接 PostgreSQL。

## API

| 方法 | 路径 | 作用 |
| --- | --- | --- |
| GET | `/api/health` | 检查 PostgreSQL 连接 |
| POST | `/api/workflows/market-research` | 启动 LangGraph 市场调研并生成公告 |
| GET | `/api/announcements` | 读取公告卡片数据 |
| GET | `/api/announcements/:id` | 读取公告详情和审批状态 |
| GET | `/api/announcements/:id/messages` | 读取讨论记录 |
| POST | `/api/announcements/:id/messages` | 写入讨论；老板消息会路由到市场部或已批准的研发部 Agent |
| POST | `/api/announcements/:id/approve` | 写入老板批准、研发计划和 `RD-...` 项目号 |

后端只接受三个角色值：`市场部`、`研发部`、`老板`。SQL 使用参数化查询，表结构和索引见 [`webapp/schema.sql`](D:/Spirit/webapp/schema.sql)。

默认只绑定 `127.0.0.1`，适合老板在本机使用；当前版本没有登录系统和公网鉴权，不要把它直接暴露到公网。若要多人访问，需要在反向代理或应用层补充身份认证、CSRF 防护和角色权限。
