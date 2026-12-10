# Design

## Context

动机与范围见 `proposal.md`。影响实现方式的既有事实：

- `execution.worker_instance` 已存在（`worker_id` 唯一、`hostname`、`status ∈ {ONLINE, OFFLINE}`、`max_concurrency`、`running_count`、`cpu_usage`、`memory_usage`、`last_heartbeat`），且**没有 `tenant_id`**——注释写明"平台级资源，不按租户隔离"。`WorkerInstanceRepository.list_all()` 与 `mark_stale_offline()` 已实现，缺的只有接口层。
- `workers/runner.py` 每 `worker_heartbeat_interval_s`（默认 15s）上报一次心跳，`psutil` 是**可选导入**（缺库时 `cpu_usage`/`memory_usage` 留空），且 `psutil.cpu_percent(interval=None)` 首次调用返回 `0.0`。
- 权限层：`AuthorizationService.require_permission()` 对 `actor.is_admin` 直接放行，而 `is_admin = roles ∩ {platform_admin, tenant_admin} ≠ ∅`；`BUILTIN_ROLE_PERMISSIONS[ROLE_ADMIN]` 由权限枚举列表推导，新增权限点会自动授予内置管理员角色。
- 登录响应 `LoginResponse` 只有 `permissions`，`GET /me` 才带 `roles`；前端 `session` store 只持久化 `permissions`，导航项只有 `permission` 一个过滤维度。
- Run 列表接口在 `insight` 上下文（`GET /runs`），只读 `execution.run` 与自身 `llm_call`/`tool_call`/`node_span`，**不读** `agent` 上下文；`RunSummaryItem` 已含 `agent_version_id`、`agent_release_id`。
- `TREND_BUCKET_MINUTES` 等前置能力已在观测变更中落地，本变更不触碰。

## Goals / Non-Goals

**Goals:**

- 一个只读接口把 Worker 池的容量、负载与健康一次性说清，且访问边界明确。
- 前端首次具备"角色"维度的可见性控制，为后续运维面入口铺路。
- Run 列表能回答"这次跑在哪台机器上、花了多少 token、用的是哪个版本"。

**Non-Goals:**

- 不做 Worker 的启停、排空、扩缩容、下线操作（只读观测）。
- 不做按租户裁剪的 Worker 视图。
- 不在列表解析 `version_no`（显示版本标识短码，详情页已有完整信息）。
- 不给 `q` 参数加 Agent 名称匹配（见 D7）。

## Decisions

### D1 访问控制用显式角色判断，不用权限点

新增 `require_platform_admin(actor)`：`roles` 含 `platform_admin` 才放行，否则 403 `FORBIDDEN`。

- 理由：`is_admin` 对 `tenant_admin` 短路，且新权限点会被自动授予内置管理员角色——两种机制都让"仅平台管理员"无法用权限点表达。这是本仓第一个角色判断，集中成一处 helper 并在测试里覆盖。
- 备选：新增 `worker:read` 权限点。否决，它会把面板同时开给所有租户管理员。

### D2 登录响应补 `roles`，前端只做体验

`LoginResponse` 增加 `roles: list[str]`；`session` store 持久化 `roles` 并提供 `hasRole()`；`NavItem` 增加可选 `role` 字段，导航过滤先判权限点再判角色。

- 理由：`restore()` 走 `/me` 已能拿到 `roles`，但登录当下没有，刷新前后会闪一下。补上后两端一致。
- 边界：前端隐藏只是体验，门禁在 D1；集成测试断言非平台管理员直连接口 403，前端无权页不渲染数据。

### D3 `/workers` 放在 execution 上下文，一次查询 + 内存汇总

路由 `GET /api/v1/workers` 挂在 execution；用 system session 读取（该表无 `tenant_id`，RLS 不适用），`list_all()` 后服务端聚合概览。

- 池级口径：`total` = 全部实例；`online` = `status == ONLINE`；`running` = Σ`running_count`；`offline` = `status == OFFLINE`。
- 响应同时返回 `stale_after_s`（取 `2 × worker_heartbeat_interval_s`，与 `mark_stale_offline` 实际判定同源），供前端判断"在线但心跳过旧"并给出警示，避免阈值在前端硬编码两份。
- 备选：放在 platform 上下文。否决，数据与仓储都在 execution，跨上下文搬运只会多一层转发。

### D4 `psutil` 进依赖，并预热 CPU 采样

把 `psutil` 加入后端依赖；runner 启动时先调用一次 `psutil.cpu_percent(interval=None)` 丢弃结果，后续采样才有意义。

- 理由：不预热时首个心跳上报 `0.0%`，页面会把"刚起的机器"画成空载。
- 缺库路径保留：字段为 null，前端显示"未知"（spec 已要求不得用 0 冒充）。

### D5 Run 列表的 Worker 与 Token：一次聚合，不做 N+1

`GET /runs` 响应增加 `worker_id`、`input_tokens`、`output_tokens`：对当前页 run 集合做一次 `group by run_id` 的 `llm_call` 聚合，再与 run 行拼装。

- 代价：新增一条按 `run_id IN (...)` 的聚合查询（≤ page_size 个 id，走既有索引）。
- 版本列显示 `agent_version_id` 短码（D-非目标），不引入跨上下文解析。

### D6 搜索只匹配运行标识

`GET /runs` 增加 `q`，匹配运行标识（大小写不敏感、按文本包含）；Agent 继续用既有 `agent_id` 筛选，前端搜索框提示"运行 ID"。

- 理由：按 Agent 名称搜索需要 `insight` join `agent` 表或新增跨上下文端口，为一个搜索框破坏单向依赖不值得。
- 与原型差异：原型写的是"搜索 Run ID 或 Agent 名称"，本变更拆成"搜索运行标识 + Agent 下拉筛选"，已记录在 `proposal.md`。

### D7 页面刷新节奏与暂停

进入页面加载一次，之后每 15s 轮询（与默认心跳间隔一致）；`document.visibilityState !== 'visible'` 时暂停轮询，页面重新可见时立即补一次。

- 理由：Worker 指标本身就按 15s 粒度变化，更快没有信息增量，只增加查询。

### D8 不新增权限点

沿用 `run:read` 作为"能看运维数据"的门槛，再叠加 `platform_admin` 角色；不新增 `worker:read`。

- 理由：见 D1；新增权限点会自动进入内置管理员角色，制造"看起来有权限但被角色拦住"的双重否定，难解释。

## Risks / Trade-offs

- [角色字符串 `platform_admin` 硬编码在前后端两处] → 后端集中成常量并在测试中断言；前端只在导航与路由守卫使用一次。
- [worker_instance 无 `tenant_id`，集群一旦被多租户共用，画像天然跨租户] → 由 D1 的访问边界兜住；若将来要租户视角，需另开变更（按 run 归属聚合，而非展示实例资源）。
- [前端隐藏与后端校验不一致会导致"入口消失但接口可选"] → 集成测试覆盖 403；接口层校验是唯一事实来源。
- [Run 列表聚合查询在超大租户下有成本] → 只对当前页 id 集合聚合；若变慢，再考虑把 token 落到 run 行（需要迁移，本变更不做）。
- [`psutil` 采样依赖容器可见的宿主机指标] → 容器内看到的是 cgroup 视角，值可能偏低；页面文案避免表述为"机器负载"，用"Worker 进程所在环境"。

## Migration Plan

- 无数据库迁移（不新增表、不加列）。
- 依赖：`psutil` 进入 `pyproject.toml`，部署需重装依赖或重建镜像；未装时功能降级为"未知"，不阻塞发布。
- 契约：登录响应与 `/runs`、`/workers` 均为 additive，重新生成 `openapi.json` 与 `schema.d.ts` 后发前端。
- 回滚：前端回滚即失去两个入口与新列；后端新增字段与接口保留无破坏。
