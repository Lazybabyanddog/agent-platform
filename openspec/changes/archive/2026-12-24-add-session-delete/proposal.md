# Proposal

## Why

调试台的历史会话只增不减：每次试错都会在列表里永久占位，用户无法清理自己的痕迹。而"彻底删除一条会话"并不是删一行就能完成——会话正文分散在执行上下文的 checkpoint 三表、运行记录与追踪记录里，其中追踪表是只追加（append-only）的，应用角色连 DELETE 权限都没有。若不做成"先摘除、后清理"，删除请求要么被跨表长事务拖住，要么在网络抖动时留下永远回收不了的残留。

## What Changes

- 新增 `DELETE /api/v1/sessions/{session_id}`：同步返回 `204`，该会话立即从列表与历史读取中消失；正文、运行记录与追踪记录由后台进程异步清理。
- 删除**不可恢复**：清理完成后会话标识立即释放，同一标识再次发起对话按新会话处理。
- 归属规则：创建者可删除自己创建的会话；未记录创建者的存量会话仅租户管理员可删除；其他成员的会话与不存在的会话统一返回 `404`，不泄露存在性。
- 新增权限点 `run:delete`，授予内置 `member` 角色；不复用 `run:read`，让"能看"与"能删"可以分别收回。
- 执行中的会话（`status = BUSY`）拒绝删除，返回 `409 SESSION_BUSY`；清理进程同样跳过仍在执行的会话。
- 新增清理进程 `python -m agent_platform.workers.session_purge`：按会话逐个清理 checkpoint、追踪与运行记录，最后删除会话行；幂等、可重试、失败不丢任务。
- 调试台会话列表增加删除入口：二次确认、失败给出可读原因、删除的是当前会话时同步清空对话区与地址栏标识。
- **BREAKING（数据语义）**：删除会让该会话的运行记录与追踪记录一并消失，按 Agent 聚合的历史指标随之减少；审计事件保留且不受清理影响。
- 统一"过期即新会话"的存量路径：不再在请求内物理删除会话行，改为标记后交给同一个清理进程回收，顺带修掉该路径当前遗留的 checkpoint 泄漏。

## Capabilities

### New Capabilities

无。删除是既有会话能力的行为扩展，不引入新的能力边界。

### Modified Capabilities

- `execution/session-history`: 增加会话删除的两阶段语义——同步不可见、异步清理、不可恢复、审计保留；并明确列表与历史读取排除已删除会话。
- `console/agent-debugging`: 会话列表增加删除入口与确认/失败反馈；改写"新建会话 MUST NOT 删除、隐藏或使既有会话不可访问"，把用户显式删除排除在该禁令之外。

## Impact

- **API**：新增 `DELETE /api/v1/sessions/{session_id}`；`GET /api/v1/sessions` 与 `GET /api/v1/sessions/{id}/history` 的可见集合收窄。
- **数据库**：`execution.execution_session` 新增 `deleted_at`；唯一约束改为仅约束未删除行的部分唯一索引；新增墓碑扫描索引。迁移 `0014_session_delete`（沿用 `0011_agent_soft_delete` 的 `if (not) exists` 写法）。
- **清理范围**：`agent.checkpoints` / `checkpoint_writes` / `checkpoint_blobs`、`insight.tool_call` / `insight.llm_call`、`execution.run`（级联 `execution_event`、`checkpoint_ref`）、`execution.execution_session`。追踪表需平台级连接，与 `scripts/purge_session_history.py` 同一口径。
- **部署**：新增常驻进程 `agent_platform.workers.session_purge`，需与 `agent_platform.workers.outbox` 并列启动。
- **前端**：`views/PlaygroundView.vue`、`components/agent/AgentSessionList.vue`、`api/endpoints.ts`。
- **权限**：新增 `run:delete`；内置 `member` 角色授予；`tenant_admin` 因持有全部权限点自动具备。
- **既有代码**：`SessionService.bind` 的过期分支、`ExecutionSessionRepository` 的 `by_scope` / `by_id` / `list_for_agent` 可见性条件、`SessionItemResponse` 新增可删除标记。
- **已知取舍**：`insight/execution-trace` 的追踪记录与运行指标会因删除而减少，这是"彻底抹掉"的直接代价；该能力不修改，但其可查询范围受本变更影响。
