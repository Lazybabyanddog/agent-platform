# Tasks

## 1. 数据模型与状态机

- [x] 1.1 扩展 `execution.run`：新增 `PENDING`/`QUEUED`/`WAITING`/`CANCELLED` 状态（保留现有 `RUNNING`/`SUCCESS`/`FAILED` 值以兼容同步路径），并加列 `worker_id`/`attempt_no`/`lease_expires_at`/`heartbeat_at`/`cancel_requested_at`/`cancel_reason`/`queued_at`/`dispatched_at`。验证：alembic 升级后新列存在，存量 run 状态值不变。
- [x] 1.2 新增 `execution.worker_instance` 表（`worker_id`/`hostname`/`status`/`max_concurrency`/`running_count`/`cpu_usage`/`memory_usage`/`last_heartbeat`/`created_at`），作为平台级资源不套租户 RLS（Worker Pool 跨租户共享）。验证：迁移后表存在且 agent_app 可读写。
- [x] 1.3 给 `execution.execution_session` 加 `lease_expires_at`/`heartbeat_at` 列。验证：迁移后新列存在。

## 2. 任务投递通道

- [x] 2.1 受理事务内写 `run.dispatch` 事件到 outbox（复用 `record_event`，payload 含 `run_id`，携带 `trace_id`），与 run 记录同事务提交。验证：单测断言受理成功后 `outbox_event` 出现一条 `run.dispatch` PENDING 记录，且与 run 原子提交。
- [x] 2.2 新增 Worker 消费进程 `workers/runner.py`：声明绑定 `run.dispatch` routing key 的队列，消费后 ack，失败 nack 进死信。验证：进程启动后队列声明成功并能消费测试投递的 `run.dispatch` 消息。
- [x] 2.3 配置任务队列参数（`prefetch`、ack 超时、DLQ）。验证：手工投递一条坏消息后落入 DLQ。

## 3. 异步受理入口

- [x] 3.1 新增 `POST /runs`：解析发布快照、校验入参、创建 `PENDING` Run 并写 `run.dispatch` outbox（同事务），返回 `run_id`/`trace_id`。验证：集成测试断言合法请求返回 `run_id` 且状态 `PENDING`，不等待执行完成。
- [x] 3.2 长耗时调用引导异步：`invocation_service` 对超过同步阈值的请求返回指向异步入口的指引（复用 `SYNC_TIMEOUT_EXCEEDED` 语义，message 指向异步 API）。验证：单测断言超阈值请求被拒绝并提示异步入口。
- [x] 3.3 异步受理的输入校验与无发布环境拒绝，均不创建任务记录。验证：单测覆盖缺必填、类型不符、无发布三种情况，均不建 run。

## 4. Worker 领取与执行推进

- [x] 4.1 Worker 消费 `run.dispatch` 后 claim：`PENDING/QUEUED → RUNNING`，写 `worker_id`/`lease_expires_at`/`attempt_no`，trace_id 贯穿到模型/工具调用。验证：单测断言 claim 后状态与租约字段正确。
- [x] 4.2 Worker 按 `tenant:agent:release` 动态加载执行图并缓存快照复用。验证：单测断言同 release 复用缓存、不同 release 重新加载、单次 Run 状态隔离。
- [x] 4.3 执行 Graph 并在成功/失败后落终态（抽离现有 `execute_snapshot` 复用）。验证：集成测试断言异步任务从 `RUNNING` 推进到成功/失败终态且输出或错误正确落库。

## 5. 租约与失效恢复

- [x] 5.1 会话租约升级：`acquire` 写 `lease_expires_at`，执行期间周期续约，`release` 释放；仅租约过期且无心跳才允许抢占。验证：单测断言长任务不会被原 180s 逻辑误抢。
- [x] 5.2 失效任务扫描：识别 lease 过期且 `RUNNING` 的任务，重新投递并递增 `attempt_no`。验证：单测模拟 Worker 崩溃后任务被重新投递。
- [x] 5.3 fencing：旧 Worker 迟到写入被 `attempt_no`/lease token 拒绝。验证：单测断言旧所有权结果不覆盖新状态。

## 6. 取消

- [x] 6.1 新增 `POST /runs/{id}/cancel`：写 `cancel_requested_at`/`cancel_reason`（非终态任务；`RUNNING` 留标志由 Worker 轮询检查）。验证：单测断言取消标志落库。
- [x] 6.2 Worker 协作式取消：执行期间在续约循环检查取消标志，置 `CANCELLED` 并中断执行。验证：集成测试断言 `RUNNING` 任务取消后终态 `CANCELLED` 且已产生的调用记录保留。
- [x] 6.3 `WAITING` 任务取消：直接置 `CANCELLED` 并释放 session lease。验证：单测断言 `WAITING` 取消立即终态。

## 7. 暂停与恢复

- [x] 7.1 `executor` 捕获 LangGraph `GraphInterrupt`：Run 置 `WAITING`，落暂停原因与所需输入，释放 Worker lease。验证：单测断言 interrupt 后状态 `WAITING` 且暂停原因可查。
- [x] 7.2 新增 `POST /runs/{id}/resume`：校验 `WAITING` 态与鉴权，重新投递 resume 任务。验证：单测断言非 `WAITING` 态 resume 被拒绝。
- [x] 7.3 Worker 以 `Command(resume=...)` 从 checkpoint 恢复，前面步骤不重跑。验证：集成测试断言 resume 后从暂停点继续且已完成步骤不重跑。

## 8. Worker 运行时监控

- [x] 8.1 Worker 注册与心跳：启动写 `worker_instance`，周期更新 `last_heartbeat`；超阈值判定离线。验证：单测断言心跳超时后 Worker 被标记离线。
- [x] 8.2 Worker 负载与资源指标：上报 `running_count`/`cpu_usage`/`memory_usage`。验证：单测断言查询返回各 Worker 当前执行数、最大并发与资源使用情况。

## 9. 任务查询接口

- [x] 9.1 新增 `GET /runs/{id}`：返回状态、起止时间、耗时、输出或失败原因。验证：单测覆盖进行中与终态两种查询。

## 10. 集成验证

- [x] 10.1 端到端链路：异步受理 → Worker 执行 → 查询终态，含取消与 resume 两条支线。验证：集成测试全链路通过（`tests/integration/test_async_run.py`）；另在本地三进程（API + outbox + runner）对真实 RabbitMQ 跑通 `scripts/async_run_smoke.py`，主链路 `PENDING -> RUNNING -> SUCCESS`、取消 `PENDING -> CANCELLED`（Worker 记 `worker.claim_skipped`）、队列排空且 DLQ 为空、outbox 无积压；resume 仅验证状态机拒绝（`409`）+ 绑定存在，正向 `WAITING` 链路需具备人工确认节点的 Agent，见 `docs/async-run-ops.md §5.4` 与 §8。
- [x] 10.2 同步路径回归：确认 `POST /agents/{id}/invoke` 行为不变。验证：现有同步调用测试全部通过。

## Workflow follow-up

- 实现完成并评审通过后，运行 `/opsx:apply` 后的归档流程。
- 全链路追踪补齐（node span 采集、链路拓扑、指标趋势）与前端进度/审批 UI 在后续变更中跟进。
