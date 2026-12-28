# Agent Platform

企业级 Agent 中台。一期落地「配置 → 不可变版本 → 环境发布 → 同步调用 → 全链路可追溯」的最小闭环：模型、Prompt、工具与 Agent 版本统一纳管，按环境发布指针切换，调用链路全程 trace 可查。

- 后端：Python 3.12 + FastAPI 模块化单体（5 个限界上下文），LangGraph 承载运行时
- 前端：Vue 3 + Vite + TypeScript + Element Plus 控制台
- 存储/中间件：PostgreSQL 16（单组织部署，无行级安全策略）、Redis 7（限流/缓存）、RabbitMQ 3.13（Outbox 事件）
- 当前版本：`0.1.0`

## 核心能力

| 能力 | 说明 |
| --- | --- |
| 组织与权限 | 单组织部署；部门树（`department`，仅作组织归属/筛选）+ 用户 / 角色 / 权限点 RBAC（22 个权限点 + 2 个内置角色 `admin` / `member`）+ 工具/Skill 级授权（`ToolGrant`/`SkillGrant`） |
| 密钥与审计 | 第三方凭据只存引用，密文用 AES-GCM 加密；关键操作全量审计留痕 |
| 模型注册 | OpenAI 兼容供应商接入、参数模板与范围校验、连通性探测、Redis 维度 RPM 与并发限流 |
| Prompt 注册 | 变量 Schema 校验、不可变版本、版本 diff、服务端渲染 |
| 工具注册 | HTTP 工具与 MCP 工具（`streamable_http` / `sse`）+ JSON Schema 入出参 + 风险等级 + 全局授权，受控执行 |
| Agent 版本与发布 | 逻辑身份 → 不可变 `AgentVersion` 快照（`config_hash`）→ `Release` + 环境指针（DEV/TEST/PROD）→ 回滚；发布事件经 Outbox 投递到 RabbitMQ |
| 同步调用 | `POST /api/v1/agents/{id}/invoke`：解析环境指针 → 固定版本 → LangGraph 执行（受步骤数 / 超时 / Token 预算约束） |
| 可观测 | `trace_id` 贯穿 Run / LLM 调用 / 工具调用，支持轨迹查询与成功率、P50/P95 指标聚合 |

## 目录结构

```
agent-platform/
├── backend/                 # FastAPI 后端（src-layout，包名 agent_platform）
│   ├── src/agent_platform/
│   │   ├── main.py          # 应用工厂 create_app()，/healthz
│   │   ├── settings.py      # pydantic-settings 配置
│   │   ├── bootstrap.py     # 权限点/角色/管理员幂等初始化
│   │   ├── api/v1/router.py # 聚合各上下文路由，挂 API_PREFIX
│   │   ├── contexts/
│   │   │   ├── platform/    # 用户、部门、角色权限、API Key、密钥、审计
│   │   │   ├── catalog/     # 模型、Prompt、工具、Skill 注册
│   │   │   ├── agent/       # Agent 身份、版本快照、发布/回滚
│   │   │   ├── execution/   # 运行时（LangGraph）、ModelPort/ToolPort、轨迹
│   │   │   └── insight/     # LLM/工具调用轨迹、指标聚合、内容保留策略
│   │   ├── shared/          # db、中间件、日志、ID、消息（Outbox/Envelope）
│   │   └── workers/         # outbox 事件发布、runner 异步执行、session_purge 内容回收
│   ├── alembic/versions/    # 0001_platform … 0023_drop_tenancy_org_rbac
│   ├── scripts/check_deps.py# PG / Redis / RabbitMQ 连通性自检
│   ├── tests/{unit,integration,e2e}/
│   └── .env.example
├── frontend/                # Vue 3 控制台（分组导航：首页 / Agent、Prompt、模型、工具、Skill、MCP、运行、监控 / 系统管理）
│   ├── src/views/           # Agent 与版本发布 / Prompt / ModelConfig / Tool / Skill / McpServer / Run / InvocationConsole / Playground / Monitoring / Worker / 系统管理（UserManagementView、DepartmentManagementView、RoleManagementView）
│   ├── src/components/prompt/  # 消息编辑、变量表、渲染预览、版本对比
│   ├── src/api/             # client.ts、endpoints.ts、schema.d.ts（由 OpenAPI 生成）
│   └── scripts/gen-api.mjs  # 类型生成
├── deploy/
│   ├── docker-compose.dev.yml    # PG 16 + Redis 7 + RabbitMQ 3.13（仅开发依赖）
│   └── postgres/init/01-app-role.sql
├── docs/
│   ├── dev-setup.md                       # 本地环境搭建（照抄可用）
│   └── enterprise_agent_platform_12_modules_prd.html   # 需求基线 PRD
└── openspec/                # 规格驱动开发工件（proposal / design / tasks / specs）
```

## 技术栈

**后端**：FastAPI、uvicorn、Pydantic v2 + pydantic-settings、SQLAlchemy 2.0 (async) + Alembic、asyncpg / psycopg、LangGraph + langgraph-checkpoint-postgres、langchain-openai（仅作 ModelPort 实现）、mcp（MCP 客户端）、uvicorn（测试内 MCP server）、aio-pika、redis、structlog、argon2-cffi、PyJWT、cryptography、orjson、httpx、jsonschema。

**前端**：Vue 3.5、vue-router 4、Pinia、Element Plus、TypeScript 5.7、Vite 6、vue-tsc、openapi-typescript。

**约定**：领域层禁止直接 import langchain / langgraph，全部通过 `ModelPort` / `ToolPort` 端口隔离；所有资源为单组织内全局唯一（编码全局唯一），不再有租户列与 RLS。

## 快速开始

前置要求：Docker、conda（或任意 Python 3.12 环境）、Node.js 20+。以下命令默认在仓库根目录执行。

### 默认测试账号

执行过 `python -m agent_platform.bootstrap` 后，可直接用内置管理员登录控制台（http://localhost:5172）：

| 项目 | 值 |
| --- | --- |
| 邮箱 | `admin@example.com` |
| 密码 | `ChangeMe123!` |

登录只需邮箱 + 密码，不再需要租户编码。该账号对应内置角色 `admin`（拥有全部 22 个权限点）。仅用于本地开发，生产环境务必替换。

### 1. 启动依赖服务

```bash
docker compose -f deploy/docker-compose.dev.yml up -d
docker compose -f deploy/docker-compose.dev.yml ps   # 三个容器应为 healthy
```

| 服务 | 宿主机端口 | 说明 |
| --- | --- | --- |
| PostgreSQL | 5432 | 库 `agent_platform`，超级用户 `agent/agent`，应用用户 `agent_app/agent_app` |
| Redis | 6380 | 避开本机已有 6379 |
| RabbitMQ | 5672 / 15672 | 管理台 http://localhost:15672（`agent/agent`） |

`agent_app` 为非超级用户应用账号，由 `deploy/postgres/init/01-app-role.sql` 首次初始化时创建。

### 2. 安装后端

```bash
conda create -n agent-platform python=3.12 -y
conda activate agent-platform
cd backend
pip install -e ".[dev]"
```

### 3. 配置环境变量

```bash
# backend/
cp .env.example .env          # PowerShell: Copy-Item .env.example .env
```

关键点：

- `DATABASE_URL` 使用 `agent_app`（非超级用户）作为应用连接；
- `MIGRATION_DATABASE_URL` 使用 `agent`（超级用户）执行迁移与引导；
- `ENVIRONMENT=prod` 时必须替换 `JWT_SECRET` 与 `SECRET_ENC_KEY`，否则启动报错。

### 4. 建表与初始化数据

```bash
# backend/
alembic upgrade head
alembic current                  # 应为 0023_drop_tenancy_org_rbac (head)
python -m agent_platform.bootstrap
```

`bootstrap` 幂等，默认写入 22 个权限点、内置角色 `admin` / `member` 及绑定，并创建初始管理员（账号见上方「默认测试账号」）。可用 `BOOTSTRAP_ADMIN_EMAIL`、`BOOTSTRAP_ADMIN_PASSWORD`、`BOOTSTRAP_ADMIN_NAME` 覆盖。

> 迁移 `0023_drop_tenancy_org_rbac` 不可逆：从多租户版本升级时请先备份或直接重建开发库，升级后再执行 `bootstrap` 重建权限与角色种子。

### 5. 启动后端

```bash
# backend/
uvicorn agent_platform.main:app --reload --port 8010
```

自检：

```bash
curl http://localhost:8010/healthz
curl -X POST http://localhost:8010/api/v1/auth/login \
  -H "Content-Type: application/json" \
  -d '{"email":"admin@example.com","password":"ChangeMe123!"}'
```

登录返回的 `access_token` 用于后续请求：`Authorization: Bearer <token>`。

### 会话内容回收进程

删除调试台会话分两阶段：`DELETE /api/v1/sessions/{id}` 只写墓碑，会话立即从列表与历史消失；正文（checkpoint）、运行与追踪记录由常驻进程回收，另开一个终端：

```bash
# backend/
python -m agent_platform.workers.session_purge           # 常驻，默认每 5s 扫一批墓碑
python -m agent_platform.workers.session_purge --once    # 排障：处理完当前墓碑即退出
```

该进程必须与 API **同批发布**：API 负责写墓碑，worker 负责清内容；只发 API 不启 worker 时墓碑会持续堆积，磁盘与追踪记录不会被释放。

回滚到不带墓碑语义的版本前，先停 worker，并确认无墓碑残留：

```sql
select count(*) from execution.execution_session where deleted_at is not null;  -- 应为 0
```

否则迁移 `0014_session_delete` 的 `downgrade` 会因同一 `session_key` 存在多行而无法重建全量唯一约束。

### 异步执行 Worker 进程

异步调用 `POST /agents/{id}/runs` 只做受理与投递，真正执行在常驻 Worker 里；另开两个终端：

```bash
# backend/
python -m agent_platform.workers.outbox     # 把 outbox_event 投递到 RabbitMQ
python -m agent_platform.workers.runner     # 消费 run.dispatch / run.resume 并执行
python -m agent_platform.workers.evaluation_coordinator  # 离线评估协调器（加 --once 单次推进，常用于排障/测试）
```

离线评估任务未进入终态且单元一直停在 `PENDING` 时，请确认 `evaluation-coordinator` 进程在线（轮询间隔由
`EVALUATION_COORDINATOR_POLL_INTERVAL_S` 控制，默认 2 秒）。Windows 也可运行
`pwsh -File scripts\start-worker.ps1 -Role evaluation-coordinator` 在独立窗口启动。

只起 API 时任务停在 `PENDING`（事件未投递），只起 API + outbox 时停在 `QUEUED`（无人消费）。
进程拓扑、RabbitMQ 拓扑（`agent_platform.events` / `agent_platform.tasks` / DLQ）、
联调脚本与故障排查见 [`docs/async-run-ops.md`](docs/async-run-ops.md)：

```bash
# backend/ —— 进程级联调（API + outbox + runner 均已启动）
python scripts/async_run_smoke.py --agent-code support-bot
```

#### Worker 管理页

控制台「运行 → Worker 管理」（`/workers`）展示执行池现状：实例总数 / 在线 / 执行中任务 / 离线四项池级概览，
以及每个实例的主机名、实例标识、在线状态、执行中/最大并发、CPU 与内存占用、心跳距今时间。

- **可见性按权限点判定**：只有持有 `worker:manage` 权限点的账号能看到入口；`GET /api/v1/workers` 在服务端同样校验该权限点，
  仅隐藏入口不构成访问控制，缺少权限点直连会得到 `403`。
- **资源采样依赖 `psutil`**：安装缺失或容器内不可见时，`cpu_usage` / `memory_usage` 为 `null`，页面显示"未知"而不是 `0%`。
- **刷新节奏**：页面可见时每 15 秒自动刷新（不短于 `WORKER_HEARTBEAT_INTERVAL_S` 的两倍判定窗口），
  切到后台暂停、回到前台立即补拉一次；心跳超过 `stale_after_s` 的在线实例会标为"可能失联"。
- **空池**：没有任何实例上报心跳时展示引导文案，提示先启动 `python -m agent_platform.workers.runner`。

### 运行指标聚合进程与口径

工作台与监控中心的**趋势图**读的是小时预聚合桶，不是实时查询，需要另开一个终端：

```bash
# backend/
python -m agent_platform.workers.metrics_aggregation           # 常驻，默认每 60s 重算最近 180 分钟
python -m agent_platform.workers.metrics_aggregation --once     # 排障/回填：跑完即退出
```

不启动该进程时：概览 KPI（`/metrics/overview`）仍正常（实时聚合），趋势区块会提示"暂无趋势数据，需要指标聚合任务运行"。
需要回填更长历史时，临时放大 lookback 再跑一次 `--once`，例如 `METRICS_AGGREGATION_LOOKBACK_MINUTES=10080`（7 天）。

指标口径（`/metrics/runs`、`/metrics/overview`、`/metrics/runs/trend` 一致）：

| 字段 | 含义 |
| --- | --- |
| `total` | 窗口内全部运行，含在途（待执行 / 排队 / 执行中 / 等待人工输入） |
| `completed` | 终态运行量：成功 + 失败 + 已取消 |
| `success_rate` | `succeeded / completed`，在途运行不进分母 |
| `failure_rate` | `failed / completed`，已取消运行不进失败数 |
| `p50` / `p95` / `avg_latency_ms` | 只用已结束运行计算 |

趋势接口另有 `has_data`：为 `false` 表示窗口内没有任何预聚合桶，前端据此提示"聚合任务未运行"，而不是把补位的 0 画成"零调用"。

### 6. 启动前端

```bash
cd frontend
npm install
npm run dev        # http://localhost:5172 ，/api 代理到 8010
```

后端不在 8010 时：`VITE_API_TARGET=http://localhost:8000 npm run dev`（PowerShell 用 `$env:VITE_API_TARGET="..."`）。

控制台五个入口：Agent 列表 → Prompt 管理（列表 + 详情：消息模板与变量编辑、渲染预览、版本历史与对比）→ 版本与快照（含 diff）→ 发布与回滚 → 调试台（会话列表 + 回放续聊 + 轨迹）。

Prompt 页面以 `/auth/me` 返回的权限集合为准：只有 `prompt:read` 的只读账号仍可查看模板、变量、版本与渲染预览，但「新建 / 保存为新版本」等写入口不显示（写操作对应 `prompt:manage`）。

生成后端类型（后端需已启动，默认读取 `http://localhost:8010/openapi.json`）：

```bash
npm run gen:api    # 可用 OPENAPI_URL 覆盖
npm run typecheck
```

## 环境变量

完整清单见 [`backend/.env.example`](backend/.env.example)，分组如下：

| 分组 | 变量 |
| --- | --- |
| 应用 | `APP_NAME`、`ENVIRONMENT`、`DEBUG`、`API_PREFIX` |
| 数据库 | `DATABASE_URL`、`MIGRATION_DATABASE_URL`、`DB_POOL_SIZE`、`DB_MAX_OVERFLOW`、`DB_ECHO` |
| 缓存/消息 | `REDIS_URL`、`RABBITMQ_URL`、`EVENTS_EXCHANGE`、`OUTBOX_POLL_INTERVAL_S`、`OUTBOX_BATCH_SIZE`、`OUTBOX_PUBLISHER_ENABLED` |
| 会话回收 | `SESSION_PURGE_POLL_INTERVAL_S`、`SESSION_PURGE_BATCH_SIZE` |
| 异步执行 | `WORKER_ENABLED`、`WORKER_ID`、`WORKER_MAX_CONCURRENCY`、`WORKER_LEASE_TTL_S`、`WORKER_HEARTBEAT_INTERVAL_S`、`WORKER_LEASE_RENEW_INTERVAL_S`、`WORKER_RECOVERY_POLL_INTERVAL_S`、`TASK_QUEUE_NAME`、`TASK_ROUTING_KEYS` |
| 安全 | `JWT_SECRET`、`JWT_ALGORITHM`、`JWT_TTL_SECONDS`、`SECRET_ENC_KEY`、`API_KEY_PREFIX` |
| 执行预算 | `SYNC_MAX_TIMEOUT_S`、`DEFAULT_MAX_STEPS`、`DEFAULT_TIMEOUT_S`、`DEFAULT_TOKEN_BUDGET` |
| 模型调用 | `MODEL_PROBE_TIMEOUT_S`、`DEFAULT_MODEL_RPM_LIMIT`、`DEFAULT_MODEL_CONCURRENCY_LIMIT` |
| 日志/隐私 | `LOG_LEVEL`、`LOG_JSON`、`RETAIN_PROMPT_CONTENT` |
| 引导脚本 | `BOOTSTRAP_ADMIN_EMAIL`、`BOOTSTRAP_ADMIN_PASSWORD`、`BOOTSTRAP_ADMIN_NAME` |
| 前端构建期 | `VITE_API_TARGET`（Vite 代理）、`OPENAPI_URL`（`gen:api`） |

## 常用命令

```bash
# 后端（backend/）
pytest                                   # 全量测试（单元 + 集成 + 端到端）
pytest tests/e2e                         # 端到端验收
ruff check src tests                     # 静态检查（当前质量门槛）
alembic revision --autogenerate -m "msg"
python -m agent_platform.workers.outbox  # 启动 Outbox 事件发布进程
python -m agent_platform.workers.runner  # 启动异步执行 Worker 进程
python -m agent_platform.workers.session_purge  # 启动会话删除内容回收进程
python -m agent_platform.workers.metrics_aggregation  # 启动运行指标小时桶聚合进程
python -m agent_platform.workers.evaluation_coordinator  # 启动离线评估协调器进程（支持 --once）
python scripts/check_deps.py             # 依赖连通性自检
python scripts/async_run_smoke.py --agent-code <code>  # 异步执行进程级联调

# 前端（frontend/）
npm run dev / build / preview / typecheck / gen:api
```

## API 概览

所有业务路由统一挂载在 `API_PREFIX`（默认 `/api/v1`），`/healthz` 位于根路径。

| 上下文 | 主要路由 |
| --- | --- |
| platform | `/auth/login`、`/auth/me`、`/users`（`/users/{id}`、`/users/{id}/roles`、`/users/{id}/reset-password`）、`/departments`（含 `/{id}`）、`/permissions`、`/roles`（`/roles/{id}`、`/roles/{id}/permissions`）、`/api-keys`、`/secrets`、`/audit-logs` |
| catalog | `/model-providers`、`/models`（含 `/probe`、`/validate-params`）、`/prompts`、`/prompt-versions`、`/tools`、`/tool-versions/{id}/execute` |
| agent | `/agents`（分页）、`/agents/{id}/copy`、`/agents/{id}/activate`、`/agents/{id}/deactivate`、`/agents/{id}/archive`、`/agents/{id}`（DELETE）、`/agents/{id}/versions`、`/agents/{id}/versions/{version_id}/readiness`、`/agent-versions/diff`、`/agents/{id}/releases`、`/agents/{id}/pointers/{env}`、`/agents/{id}/rollback` |
| execution | `/agents/{agent_id}/invoke`（同步，响应头返回 `X-Trace-Id`）、`/agents/{agent_id}/runs`（异步受理）、`/runs/{run_id}`、`/runs/{run_id}/cancel`、`/runs/{run_id}/resume`、`/sessions`、`/workers`（Worker 池，需 `worker:manage`） |
| insight | `/runs/{run_id}/trace`、`/metrics/runs`、`/metrics/runs/trend`、`/metrics/overview` |

后端启动后可访问 `/docs`（Swagger UI）与 `/openapi.json`。

### Agent 创建、配置版本与复制

**带初始配置创建**：`config` 可选，提供时在同一事务内装配并生成版本 1，任一引用不可用则整体回滚，不会留下无配置的 Agent。

```bash
curl -X POST http://localhost:8010/api/v1/agents \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{
    "code": "support-bot",
    "name": "Support Bot",
    "config": {
      "model_id": "'$MODEL_ID'",
      "prompt_version_id": "'$PROMPT_VERSION_ID'",
      "tool_version_ids": ["'$TOOL_VERSION_ID'"],
      "params": {"temperature": 0.3},
      "policy": {"max_steps": 6, "timeout_s": 30, "token_budget": 8000, "session_ttl_h": 168, "history_token_limit": 4000}
    }
  }'
```

**保存新版本**：只提交引用与策略。可选 `base_version_id` 声明本次编辑所依据的版本；它不是最新版本时返回 `409 AGENT_VERSION_CONFLICT`，`details[0]` 含 `base_version_no`、`latest_version_no` 与 `diff`（基准到最新的差异摘要）。用户确认后省略 `base_version_id` 重新提交即可覆盖保存。

```bash
curl -X POST http://localhost:8010/api/v1/agents/$AGENT_ID/versions \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{
    "model_id": "'$MODEL_ID'",
    "prompt_version_id": "'$PROMPT_VERSION_ID'",
    "tool_version_ids": [],
    "policy": {"max_steps": 8},
    "base_version_id": "'$BASE_VERSION_ID'"
  }'
```

**复制 Agent**：必须提供未被占用的新编码。复制来源最新快照为新 Agent 的版本 1，配置摘要与来源一致；不复制发布记录、发布指针与运行历史，来源无版本时只创建身份。

```bash
curl -X POST http://localhost:8010/api/v1/agents/$AGENT_ID/copy \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"code": "support-bot-copy", "name": "Support Bot (copy)"}'
```

**分页列表与发布体检**：`GET /agents` 返回 `{items,total,page,page_size}`，支持 `status`、`type`、`tag`、`q` 筛选，每项附 `environments`（DEV/TEST/PROD 当前生效版本，未发布为 `null`）。发布前的 `readiness` 接口逐个绑定返回可用性与原因，并附最近一次同 `config_hash` 的预览摘要（无预览为 `null`）。

```bash
curl "http://localhost:8010/api/v1/agents?page=1&page_size=20&status=ACTIVE" \
  -H "Authorization: Bearer $TOKEN"

curl http://localhost:8010/api/v1/agents/$AGENT_ID/versions/$VERSION_ID/readiness \
  -H "Authorization: Bearer $TOKEN"
```

**调试预览**：`POST /agents/{id}/preview` 只提交引用与本次输入，复用保存版本的同一装配管线，返回 run id、输出、`config_hash` 与错误。不产生版本、不改发布指针；同一组引用得到的 `config_hash` 与保存的版本一致。权限点 `agent:invoke` 即可调用（成员可预览，不能保存）。

```bash
curl -X POST http://localhost:8010/api/v1/agents/$AGENT_ID/preview \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{
    "model_id": "'$MODEL_ID'",
    "prompt_version_id": "'$PROMPT_VERSION_ID'",
    "tool_version_ids": [],
    "params": {"temperature": 0.2},
    "policy": {"max_steps": 4},
    "input": {"question": "hello"}
  }'
```

**调试台会话历史**：每次 `preview` 可带 `preview_session_id`（最长 128，任意客户端生成的稳定标识）串联多轮。调试台左侧按 Agent + 环境列出会话，选中后先回放历史再原地续聊。

- `GET /sessions?agent_id=...&env=DEV&page=1&page_size=20` 列出会话，响应新增 `title`、`turn_count`、`owned`、`expired`、`preview_config_hash`。
- `mine_only` 默认 `true`：只返回本人创建（`created_by` = 自己）或未记录创建者的存量会话；传 `false` 可看其他成员会话（仍要求 `run:read`）。
- `include_expired` 默认 `true`：过期会话照常返回并标记 `expired=true`。过期只影响“能否继续发送”，历史始终可读；同一 `session_key` 再次被受理时会回收旧行、换新会话。
- `GET /sessions/{session_id}/history?turns_limit=50` 回放该会话：直接读 LangGraph checkpoint 的 `messages`，不新建消息表、不产生运行。`turns_limit` 上限 200，超出时返回最近 N 轮并置 `truncated=true`；轮次 `index` 仍按全局编号。
- 接口要求 `agent:read`；访问他人会话与不存在会话统一返回 404。删除会话需 `run:delete` 权限点；正文按会话归属返回：创建者回放自己的会话即可拿到原文，不要求额外权限。
- 续聊沿用会话首轮固化的快照：即使请求携带了新的引用或参数，也只作用于新会话；列表行的 `preview_config_hash` 可用来核对绑定是否变化。

```bash
# 列出当前 Agent 在 DEV 的本人会话
curl "http://localhost:8010/api/v1/sessions?agent_id=$AGENT_ID&env=DEV&mine_only=true" \
  -H "Authorization: Bearer $TOKEN"

# 回放最近 50 轮（不产生运行）
curl "http://localhost:8010/api/v1/sessions/$SESSION_ID/history?turns_limit=50" \
  -H "Authorization: Bearer $TOKEN"
```

实现约束与升级检查项见 [`docs/session-history.md`](docs/session-history.md)。

## 工具接入（HTTP / MCP）

面向业务方的接入规范、工具粒度约定与验收清单见 [`docs/mcp-tool-onboarding.md`](docs/mcp-tool-onboarding.md)；本节只描述字段与接口用法。

注册工具时用 `type` 声明接入类型：`HTTP`（缺省）或 `MCP`。MCP 工具指向远端 MCP server 的某一个工具，契约在注册时校验，运行期失败只返回稳定错误码，不透传远端原始响应。

- 传输只支持远程 HTTP 类：`streamable_http`（缺省）与 `sse`；声明 `stdio` 会被拒绝（平台不托管远端进程）。
- `spec.url` 必须是绝对 `http(s)` 地址，`spec.tool_name` 为远端工具名，`spec.timeout_s` 上限 60 秒。
- `input_schema` / `output_schema` 可选；填写后入参在执行前校验、出参在返回后校验，不符则分别返回 `VALIDATION_FAILED` / `TOOL_OUTPUT_INVALID`。
- 鉴权复用密钥引用：`"auth": {"type": "bearer" | "header", "secret_ref_id": "<secret id>"}`，密钥不会出现在轨迹里。
- 失败映射：远端 `isError`、连接/协议异常 → `TOOL_MCP_ERROR`；超时 → `TOOL_TIMEOUT`。平台不做自动重试。

```bash
curl -X POST http://localhost:8010/api/v1/tools \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{
    "code": "knowledge.search",
    "name": "知识检索",
    "type": "MCP",
    "spec": {
      "transport": "streamable_http",
      "url": "https://knowledge.example.com/mcp",
      "tool_name": "search_documents",
      "timeout_s": 10,
      "input_schema": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]},
      "output_schema": {"type": "object", "properties": {"hits": {"type": "integer"}}, "required": ["hits"]}
    }
  }'

# 全局授权（未授权的调用会被拒绝）
curl -X POST http://localhost:8010/api/v1/tools/{tool_id}/grant -H "Authorization: Bearer $TOKEN"
```

## 组织与权限体系

单组织部署，无租户维度与 RLS。认证后的请求上下文只有 `actor_id`、权限点集合与角色编码。

- **部门**：树形结构（`parent_id` 可为空，同级名称唯一，支持 `sort`）；用户至多归属一个部门。部门只用于组织归属与筛选，不做数据隔离。
- **角色**：`admin`（内置，拥有全部 22 个权限点）与 `member`（内置）；支持创建自定义角色并勾选权限点。角色编码全局唯一；内置角色不可删除、编码不可修改，权限点可调整。用户可分配多个角色，最终权限取权限点并集；授权只看权限点，不存在管理员短路。
- **用户**：由管理员创建（默认分配 `member`），可编辑显示名/部门/状态、重置密码、替换角色；禁用后既有令牌立即失效。公开注册已关闭。
- **资源授权**：工具与 Skill 仍保留全局授权（`/tools/{id}/grant`、`/skills/{id}/grant`），旧的 `ResourceGrant` 与 `/grants` 已移除。

### 权限点清单

| 权限点 | 说明 | `member` 默认 |
| --- | --- | --- |
| `user:manage` | 用户管理（列表/创建/编辑/分配角色/重置密码） | 否 |
| `department:manage` | 部门管理 | 否 |
| `role:manage` | 角色与权限点管理 | 否 |
| `worker:manage` | Worker 池查看 | 否 |
| `agent:read` / `agent:manage` / `agent:publish` / `agent:invoke` | Agent 查看 / 编辑 / 发布 / 调用 | 仅 read、invoke |
| `model:read` / `model:manage` | 模型查看 / 管理 | 仅 read |
| `prompt:read` / `prompt:manage` | Prompt 查看 / 管理 | 仅 read |
| `tool:read` / `tool:manage` | 工具查看 / 管理 | 仅 read |
| `skill:read` / `skill:manage` | Skill 查看 / 管理 | 仅 read |
| `secret:manage` | 凭据管理 | 否 |
| `apikey:manage` | API Key 管理 | 否 |
| `audit:read` | 审计查看 | 否 |
| `run:read` / `run:delete` | 运行记录查看 / 会话删除 | 是 |
| `insight:read_content` | 轨迹正文查看 | 否 |

### 管理接口示例

以下接口按权限点鉴权：用户管理需 `user:manage`，部门需 `department:manage`，角色与权限点需 `role:manage`。

```bash
# 权限点清单
curl http://localhost:8010/api/v1/permissions -H "Authorization: Bearer $TOKEN"

# 创建部门
curl -X POST http://localhost:8010/api/v1/departments \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"name": "研发部", "parent_id": null, "sort": 1}'

# 创建自定义角色并勾选权限点
curl -X POST http://localhost:8010/api/v1/roles \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"code": "operator", "name": "运营人员", "permission_codes": ["agent:read", "run:read"]}'

# 设置角色权限点（替换）
curl -X PUT http://localhost:8010/api/v1/roles/$ROLE_ID/permissions \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"permission_codes": ["agent:read", "agent:invoke", "run:read"]}'

# 创建用户（默认 member；可指定部门与角色编码）
curl -X POST http://localhost:8010/api/v1/users \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"email": "alice@example.com", "password": "Passw0rd!123", "display_name": "Alice", "department_id": "'$DEPT_ID'", "role_codes": ["member"]}'

# 按部门筛选用户
curl "http://localhost:8010/api/v1/users?department_id=$DEPT_ID&page=1&page_size=20" \
  -H "Authorization: Bearer $TOKEN"

# 替换用户角色（传 role_ids）
curl -X PUT http://localhost:8010/api/v1/users/$USER_ID/roles \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"role_ids": ["'$ROLE_ID'"]}'

# 禁用用户 / 重置密码
curl -X PATCH http://localhost:8010/api/v1/users/$USER_ID \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"status": "DISABLED"}'
curl -X POST http://localhost:8010/api/v1/users/$USER_ID/reset-password \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"password": "NewPassw0rd!123"}'
```

`GET /departments`、`GET /roles` 返回 `{items, total}`；`GET /users` 返回 `{items, total}` 并支持 `department_id`、`page`、`page_size`。控制台「系统管理」分组（用户管理 / 部门管理 / 角色管理）对应上述接口。

把 `/api/v1/tools/{tool_id}/versions` 返回的版本 id 绑进 Agent 版本（`tool_version_ids`）并发布，即可在调用中触发该 MCP 工具；轨迹里会记录远端 `tool_name`、耗时与状态。
