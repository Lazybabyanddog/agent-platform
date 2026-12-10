# Proposal

## Why

Worker 池是平台级共享资源，但控制台完全看不到它：心跳、并发占用、CPU/内存只有日志和数据库里能看到，出现"任务排队但没人知道是不是 Worker 挂了"的情况只能靠翻进程。同时运行列表缺 Worker 归属与 Token 消耗，"哪个实例慢、这次跑了多少 token"要在两个上下文之间手工串联。这是观测三件套里最后一块空白。

## What Changes

- 新增 **Worker 管理页**：池级 KPI（实例总数、在线数、执行中任务数、异常实例数）+ 实例卡片（主机名、状态、CPU/内存、执行 x/y、心跳距今），支持手动刷新与自动轮询。
- 新增 **Worker 实例查询接口**：一次返回实例清单与池级汇总，数据源为既有的 Worker 心跳表；新增**服务端显式平台管理员校验**——该数据跨租户，只对平台管理员开放。
- 新增 **角色维度的前端契约**：登录响应补 `roles`，会话存储持久化角色，导航项支持"仅限某角色可见"的过滤条件（此前只有权限点维度）。Worker 入口据此只对平台管理员显示。
- **Run 任务列表增强**：新增 Worker 归属列、Token 列（输入/输出汇总）、版本标识列；支持按运行标识搜索与按时间范围筛选；Agent 仍用既有下拉筛选。
- **依赖**：后端显式依赖 `psutil`，否则 CPU/内存永远为空（当前是可选导入，缺库时静默跳过）。

不涉及：Worker 的启停、排空（draining）、扩缩容等写操作；Run 列表的导出；跨租户任务视角；Worker 管理页的租户自服务版本。

## Capabilities

### New Capabilities

- `console/worker-management`: Worker 管理页的行为契约——谁可以打开、页面展示哪些池级与实例级指标、资源或心跳缺失时如何呈现、刷新与轮询语义。

### Modified Capabilities

- `console/navigation`: "运行"组新增"Worker 管理"入口；首次引入"仅限特定角色可见"的入口可见性规则（此前只有权限点维度）。
- `console/run-management`: 运行任务列表新增 Worker 归属、Token 汇总与版本标识，并支持按运行标识搜索与时间范围筛选。
- `execution/worker-runtime`: 明确 Worker 实例清单的查询口径与访问边界（平台级跨租户数据，仅平台管理员可读），并要求资源指标不可用时如实标注。

## Impact

- 后端（`execution` 上下文）：新增 `GET /workers`（列表 + 汇总）与平台管理员校验；`worker_instance` 表与仓储方法已存在，无需迁移。
- 后端（`insight` 上下文）：`GET /runs` 响应补 `worker_id` 与 Token 汇总（按当前页 run 集合聚合 `llm_call`，单查询非 N+1），新增 `q`（运行标识）与时间范围参数。
- 后端（`platform` 上下文）：登录响应补 `roles`；配置项与依赖增加 `psutil`。
- 前端：新增 `WorkerView.vue` 与 Worker 卡片/仪表组件；`session` store 增加 `roles`；`NavItem` 增加角色过滤；`RunListView` 增列与搜索。
- 契约：`backend/openapi.json` 与 `frontend/src/api/schema.d.ts` 重新生成。
- 权限模型：`is_admin` 对 `tenant_admin` 短路放行，新增权限点也会自动授予内置管理员角色，因此"仅平台管理员"必须用显式角色判断实现，不能靠权限点表达。
- 部署：需确认 `psutil` 随依赖安装；未安装时页面资源指标显示"未知"而非 0。
