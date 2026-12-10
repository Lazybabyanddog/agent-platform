# Design

## Context

当前是同步单体：`invocation_service.execute_snapshot` 在请求内同步跑完 LangGraph，Run 状态只有 `RUNNING/SUCCESS/FAILED`，超时靠 `asyncio.timeout` + `sync_max_timeout_s=120` 硬限制。

已有可复用的基础设施：

- **Transactional Outbox 已成熟**：`record_event`（事务内写）→ `claim_due_batch`（`SKIP LOCKED` 抢占）→ `OutboxPublisher` 按 `event_type` 作为 routing key 发布到 topic exchange → `mark_sent`/指数退避重试。
- **RabbitMQ 已接入**：topic exchange `agent_platform.events`，`EventEnvelope` 已携带 `trace_id`。
- **Checkpoint 已接入**：`checkpoint_store`（psycopg），`execution.checkpoint_ref` 记录定位，`executor` 用 `graph.ainvoke` + checkpointer 持久化。
- **会话互斥现状**：`session_service.acquire` 用 `execution_session` 的 `IDLE → BUSY` 原子更新，`busy_since` 超 180s 允许抢占，是进程内短锁语义。

动机见 proposal.md - Why。

## Goals / Non-Goals

**Goals:**

- 建立异步执行路径：受理即返回、队列投递、Worker 竞争消费、状态机推进。
- 支持取消、暂停/人工恢复（WAITING）与失效任务恢复。
- 保留同步入口，长耗时调用引导异步。

**Non-Goals:**

- Graph Node 级 span 采集（`ainvoke` → `astream_events`）与链路拓扑——属后续「全链路追踪补齐」变更，本变更只在 `executor` 中处理 `interrupt`/resume。
- 前端进度、取消、人工审批 UI——属后续变更。
- OpenTelemetry 跨服务传播；配置式 Agent 的通用审批节点编排。

## Decisions

### D1: 复用 Outbox + topic exchange 做任务投递，不引入任务框架

受理事务内写一条 `outbox_event(event_type="run.dispatch", payload={run_id, ...}, trace_id=...)`；`OutboxPublisher` 已按 `event_type` 作 routing key 发布到 topic exchange，无需改动发布逻辑。新增 Worker 消费进程声明一个绑定 `run.dispatch` routing key 的队列，消费后 ack。

可靠性分三层，职责分离：

```
outbox 事务        → DB 提交 ⟹ MQ 必有消息        （at-least-once 投递）
consumer ack + DLQ → 消息被 Worker 可靠消费        （消费确认）
Worker lease+fencing→ 崩溃后重调度，旧结果不覆盖    （所有权）
```

- **备选 1**：引入 Celery——新增依赖与 broker 概念，与现有 outbox/事件体系割裂，不选。
- **备选 2**：独立 `run_task` 表 + 独立 dispatcher——重复造 outbox 的轮子，不选。
- **备选 3**：DB 轮询队列——延迟高、扩展差，不选。

### D2: 状态机扩展

Run 状态从 3 值扩展为 `PENDING → QUEUED → RUNNING → SUCCEEDED/FAILED`，并新增 `WAITING` 与 `CANCELLED`。状态由显式动作驱动（受理、投递、claim、interrupt、resume、cancel、完成），终态不可逆。`execution.run` 新增 `worker_id`、`attempt_no`、`lease_expires_at`、`heartbeat_at`、`cancel_requested_at`、`cancel_reason`、`queued_at`、`dispatched_at`。

### D3: 两个独立租约

```
Worker lease（执行槽）  claim ──> 执行结束 / WAITING 暂停即释放
Session lease（会话互斥）首轮受理 ──> 该轮终态才释放，WAITING 期间保持 + 心跳续约
```

现有 `execution_session` 的 `busy_since` 180s 抢占是「进程内短锁」语义；异步化后锁持有周期跨越消息投递与 Worker 执行，长任务会被误抢。升级为「租约 + 心跳续约」：`acquire` 写 `lease_expires_at`，Worker 执行期间周期续约，`release` 释放；仅当租约过期且无心跳才允许抢占。

### D4: WAITING = 释放 Worker + checkpoint 恢复

LangGraph 的 `interrupt()` 点即 checkpoint 点。Worker 捕获 `GraphInterrupt` 后：Run 置 `WAITING`、落暂停原因与所需输入、释放 Worker lease（保留 session lease）。resume 时重新投递任务，Worker 以 `Command(resume=...)` 从 checkpoint 继续，前面步骤不重跑。

- **备选**：Worker 挂起等待 resume——人工等待可达分钟到天级，会饿死执行槽，不选。

### D5: 取消 = 协作式 + Redis pub/sub

Runtime API 与 Worker 分属不同进程，无法直接 `asyncio.cancel`。取消接口写 `cancel_requested_at` + `cancel_reason` 并 `Redis pub/sub` 通知；Worker 在每个 node 边界、每次模型/工具调用前检查取消标志，置 `CANCELLED` 并释放租约。`WAITING` 态取消最干净（直接置终态，无需协作）。

### D6: trace_id 复用 EventEnvelope.trace_id 跨进程传播

`EventEnvelope` 已带 `trace_id`。Worker 消费 `run.dispatch` 消息时读回 trace_id 绑定 contextvars，后续模型/工具调用沿用同一标识，无需引入 OTel。

### D7: 动态加载复用缓存 key `tenant:agent:release`

沿用需求文档 4.4.4：Worker 按 `tenant_id:agent_id:release_id` 缓存编译后的 Graph 与配置；Graph 复用，单次 Run 状态（`Run State`/上下文/中间态）必须隔离。新增 `execution.worker_instance` 表承载 Worker 注册、心跳、负载与资源指标。

## Risks / Trade-offs

- **至少一次语义导致外部副作用重复** → 外部工具调用幂等设计；spec 已声明不承诺 exactly-once。
- **会话租约长期持有** → WAITING 设超时，超时置终态并释放 session lease，避免会话被永久锁死。
- **任务与事件共用 exchange 的背压隔离** → 任务队列独立、可配 `prefetch`，避免慢任务阻塞事件投递。
- **多 Worker 时钟漂移影响 lease 判定** → lease 判定以数据库时间为准，Worker 侧用单调时间做本地超时。
- **旧 Worker 迟到结果覆盖新结果** → `attempt_no` + lease token 做 fencing，旧所有权写入被拒绝。

## Migration Plan

- 数据模型：`execution.run` 加列、新增 `execution.worker_instance`（alembic 迁移），旧列保持，同步路径不受影响。
- 部署：新增 Worker 常驻进程（`python -m agent_platform.workers.runner`），与现有 `outbox`/`session_purge` 并列；`outbox` 进程无需改动。
- 灰度：同步入口默认不变，异步入口新增；长任务逐步切换到异步路径。
- 回滚：停 Worker、关闭异步入口，同步路径照常；存量 RUNNING 任务由租约过期重调度兜底。

## Open Questions

- WAITING 超时与会话租约 TTL 的默认值——需结合业务压测确定，不影响本设计结构。
- resume 的鉴权粒度（谁可恢复某租户的等待任务）——实现期确认，spec 未限定。
- 进度推送通道（SSE/WebSocket）——需求文档列为待定，本期以查询接口先行，推送可延后。
