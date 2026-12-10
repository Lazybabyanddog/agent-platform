# Proposal

## Why

当前平台是一个同步单体：`POST /agents/{id}/invoke` 在请求内同步跑完 LangGraph 后返回，没有任务队列、没有 Worker、没有任务级生命周期。这导致无法支持长耗时任务、无法取消运行中的任务、无法在流程中途暂停等待人工输入，也无法监控承载执行的工作进程。需求文档（`docs/agent-worker设计/agent设计.md`）要求平台提供「异步任务执行 + 全链路任务监控」，本变更落地其异步执行骨架。

## What Changes

- 新增异步执行路径：Runtime API 受理调用时创建 Run（`PENDING`），在同一事务内写入 Outbox，由独立进程搬运到 RabbitMQ，Worker 竞争消费并执行，业务系统通过查询/事件获取进度与结果。
- 保留现有同步入口 `POST /agents/{id}/invoke` 不变；新增异步受理入口 `POST /runs`，长耗时调用（超时超过同步阈值）由「拒绝 + 提示」升级为「引导到异步路径」。
- 扩展 Run 状态机：`PENDING → QUEUED → RUNNING → SUCCEEDED / FAILED`，并新增 `WAITING`（等待人工输入/外部条件）与 `CANCELLED`（取消）。
- 引入执行 Worker 池：进程注册、心跳、动态加载 Agent Release、失效任务识别与恢复、资源指标上报。
- 支持任务取消：跨进程的取消请求与执行中的协作式取消。
- 支持暂停与恢复：代码式 Agent 通过 LangGraph `interrupt()` 暂停执行，人工决策后经 resume 从 checkpoint 恢复，前面步骤不重跑。
- 采用至少一次投递与执行语义，通过 Outbox + 消费确认 + Worker 租约（lease + attempt_no/fencing）保证可靠性。

## Capabilities

### New Capabilities

- `execution/async-run`: 一次 Agent 调用的异步任务生命周期——受理排队、Worker 领取执行、暂停/恢复（人工输入）、取消与终态，以及至少一次投递语义与任务租约。
- `execution/worker-runtime`: 执行 Worker 池的注册、心跳、动态加载、失效任务恢复与资源指标。

### Modified Capabilities

- `execution/agent-invocation`: 在现有同步调用入口之外新增异步受理契约，长耗时调用不再只是拒绝，而是引导到异步路径。

## Impact

- **后端**：`contexts/execution`（`invocation_service`、`executor`、`session_service`、`repositories`、`tables`、`enums`）扩展；新增 Worker 常驻进程（`workers/`）；`shared/messaging` 复用 Outbox 作为任务投递通道。
- **数据模型**：`execution.run` 状态机与租约字段扩展；新增 `execution.worker_instance`；`execution.execution_session` 从短互斥锁升级为跨 Worker 租约。
- **基础设施**：RabbitMQ 新增任务队列；Redis 承担心跳/短期锁。
- **API**：新增 `POST /runs`、`GET /runs/{id}`、`POST /runs/{id}/cancel`、`POST /runs/{id}/resume`；`POST /agents/{id}/invoke` 保留。
- **前端**：异步进度、取消与人工审批的 UI 在后续变更（全链路追踪补齐）中跟进，本变更聚焦后端契约。
