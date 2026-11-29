# Design

## Context

动机见 `proposal.md — Why`。塑造方案的是下面这些现状与约束：

- **会话行的删除会断链**：`execution.run.execution_session_id` 是 `ON DELETE SET NULL`（`contexts/execution/infrastructure/tables.py:136-138`）。物理删除会话行的瞬间，运行记录与它的关联被清空，之后再也无法按会话定位要清理的内容。
- **正文散落在三处**：会话上下文在 `agent.checkpoints` / `checkpoint_writes` / `checkpoint_blobs`（无外键，靠 `thread_id = 'sess-{session.id}'` 约定关联）；运行记录在 `execution.run`（级联 `execution_event`、`checkpoint_ref`）；调用正文在 `insight.llm_call` / `insight.tool_call`（按 `run_id` 关联，无外键）。
- **追踪表只追加**：`grant_app_role(..., append_only_tables=[...])` 对 `insight` 两表收回了 UPDATE/DELETE（`shared/rls.py:29-42`），应用角色删不掉，只有平台级连接可以。
- **已有相同的删除流水线**：`scripts/purge_session_history.py` 已按"checkpoint → 追踪 → run → session"的顺序清理，本变更把范围从整租户收窄到单会话。
- **已有软删除先例**：`0011_agent_soft_delete` 用 `deleted_at` + 部分唯一索引实现"删除后编码立即可复用"，迁移写法可直接沿用。
- **已有常驻进程模式**：`agent_platform.workers.outbox` + `system_session_scope`，新增清理进程与它并列，不引入新基础设施。
- **`owned` 不能当删除依据**：`_session_item` 里 `owned = created_by is None or created_by == actor_id`（`contexts/execution/api/routes.py:69`），存量无主会话对所有人都是 `owned=true`。

## Goals / Non-Goals

**Goals:**

- 删除请求的响应时间与会话体量无关：同步阶段只改一行。
- 清理可重试、可幂等、可多副本并行，进程崩溃不产生永久残留。
- 删除后会话标识立即可复用，且新会话不继承任何被删上下文。
- 同一套回收逻辑同时覆盖"用户删除"与"过期即新会话"两条路径。

**Non-Goals:**

- 不提供回收站、撤销或管理员恢复入口（规格明确不可恢复）。
- 不做保留期自动清理（过期会话仍按现有规则保留可读）。
- 不改变 `insight` 两表的 append-only 授权，也不引入跨租户批量删除接口。
- 不改造 Agent 物理删除（`agent` 级联删会话）时的子数据清理，那是另一条链路。

## Decisions

### D1. 同步阶段只落墓碑（`deleted_at`），不物理删行

同步事务内：校验 → 写 `deleted_at` → 写审计 → 提交 → `204`。

- 替代方案 A：同步物理删行，删之前把全部 `run.id` 写进清理任务载荷。可行但脆弱——`SET NULL` 之后运行记录即成孤儿，载荷一旦丢失就永久残留，且载荷随轮数线性膨胀。
- 替代方案 B：单事务删完五类数据。会在请求内持有跨表长事务，且 `insight` 需要平台级连接，把超级用户连接搬进请求路径。
- 选墓碑的理由：回收任务永远能按 `session_id` 反查全部子数据；删除会话行放在回收的最后一步，任何中途失败都会在下一次扫描被重新捡起；同步事务只碰一行，锁定范围最小。

墓碑是**短暂中间态**（通常秒级），回收完成后会话行物理消失。

### D2. 回收由独立进程扫描墓碑，不新建任务表

`agent_platform.workers.session_purge` 循环：`select ... where deleted_at is not null and not 正在执行 order by deleted_at limit N for update skip locked`，逐会话在独立事务内回收。

- 墓碑本身就是待办记录：会话行还在，说明没回收完；删行是最后一步，因此天然幂等、天然可重试。
- `skip locked` 让多副本并行而不重复处理同一条会话。
- 替代方案 A：复用 `platform.outbox`。不选——outbox 的消费端是 RabbitMQ 投递进程（`shared/messaging/publisher.py`），内部清理事件会被当成外发事件标成 `SENT`，实际无人消费。
- 替代方案 B：`BackgroundTasks` / `create_task`。不选——进程重启即丢任务，无重试，且响应返回后无法保证执行完。
- 替代方案 C：独立 job 表 + 状态机。收益只是"单会话失败原因可查"，代价是多一张表与一套状态流转；用结构化日志（每会话打印各表删除行数）即可覆盖排障需求。

### D3. 唯一键改为部分唯一索引

```
drop constraint uq_execution_session_scope
create unique index uq_execution_session_scope_active
  on execution.execution_session (tenant_id, agent_id, env, kind, session_key)
  where deleted_at is null
create index ix_execution_session_deleted_at
  on execution.execution_session (deleted_at) where deleted_at is not null
```

墓碑仍占用 `session_key`。`by_scope` 过滤掉墓碑后若直接建新行，会撞上全量唯一约束并返回 500——这是本变更最容易漏掉的一处。

- 替代方案：识别到同 key 的墓碑后"复活"该行（清 `deleted_at` 并重新绑定）。不选——复活行与回收进程会争抢同一行，一旦回收先执行就会删掉刚复活的会话。
- 沿用 `0011_agent_soft_delete` 的 `if (not) exists` 写法，兼容全新库（`create_all` 已建表）与增量升级。

### D4. 权限与归属：`run:delete`，由服务端给出 `can_delete`

- 新增 `Permission.RUN_DELETE = "run:delete"`，加入 `BUILTIN_ROLE_PERMISSIONS[ROLE_MEMBER]`；`tenant_admin` 持有全部权限点，无需额外配置。
- 归属判定：`created_by == actor.actor_id` → 允许；`created_by is None` → 仅 `actor.is_admin` 允许；其余 → `NotFoundError`。
- 响应新增 `can_delete: bool`。**不能复用 `owned`**：无主存量会话的 `owned` 对所有成员都是 `true`，但只有管理员能删；若前端按 `owned` 渲染入口，普通成员会看到一个点了就 404 的按钮。
- 判定顺序照抄历史读取（`session_history_service.py:267-272`）：先按租户取行，再把"不存在 / 他人 / 无权"合并成同一个 404。

重复删除返回 404 而非 204：已删除会话在可见集合中就不存在，与"他人会话"保持同一响应，避免用状态码区分。

### D5. BUSY 口径复用 `SESSION_BUSY` 与 180 秒陈旧窗口

- 同步：`status = BUSY` 且 `busy_since >= now - STALE_BUSY_SECONDS`（`session_service.py:41`，180 秒）→ `409 SESSION_BUSY`，与 `SessionService.acquire` 同一个错误码与语义。
- 回收进程：用同一条件跳过，陈旧 BUSY 的墓碑照常回收，避免一次崩溃把会话永久卡在不可回收状态。
- 竞态容忍：置墓碑与运行收尾并发时，`release` / `record_turn` 的 UPDATE 命中 0 行而静默返回（`repositories.py:240-263` 未校验 rowcount），不会抛错。

### D6. 回收顺序与连接

单会话、单事务、平台级连接（`system_session_scope`，与清理脚本一致）：

1. `agent.checkpoint_writes` / `checkpoint_blobs` / `checkpoints`：`thread_id = 'sess-{id}'` **精确匹配**，不能用 `like`。
2. 取该会话的 `run.id` 列表；`insight.tool_call` / `insight.llm_call` 按 `run_id in (...)` 删除。必须先取 id——追踪表没有外键，删完 run 就找不到归属。
3. `execution.run`：`execution_session_id = :sid`，级联 `execution_event` 与 `checkpoint_ref`。
4. `execution.execution_session`：最后删除。

顺序反过来会立刻产生孤儿，因此顺序是硬约束而不是偏好。

### D7. "过期即新会话"改走同一条回收路径

`SessionService.bind`（`session_service.py:147-150`）现在是 `repo.delete()` 物理删行：运行记录被 `SET NULL` 成孤儿，checkpoint 永久留在 `agent.checkpoints` 里。改为置 `deleted_at` 后继续创建新行，由同一个 worker 回收。

- `ExecutionSessionRepository.by_scope` / `by_id` / `list_for_agent` 统一追加 `deleted_at is null`；`by_scope` 漏加会让续聊直接命中墓碑。
- 该路径不需要审计事件（不是用户操作），与现有语义一致。

### D8. 前端：局部移除，不重载列表

- `AgentSessionList.vue` 行内删除按钮：`@click.stop` 防止触发 `select`，`can_delete=false` 时不渲染，行级 loading 防重复点击。
- `PlaygroundView.vue`：`ElMessageBox.confirm` 二次确认 → 调用删除 → `sessions.splice(...)` 并按 `total -= 1` 更新总数。不调用 `loadSessions(true)`，否则当前选中态与滚动位置会被重建。
- 删除的是 `activeSession` 时复用 `clearSessionState()`（内含 `dropSessionInRoute()`），保证地址栏标识与对话区同步清空。
- 失败只提示不改变列表；`SESSION_BUSY` 时提示"会话正在执行，请稍后重试"。

## Risks / Trade-offs

- **不可恢复被误用** → 二次确认文案明确"不可恢复"；不做软删除的可见回收站。删除一个会话会连它的运行与追踪一起消失，事后只能靠审计事件证明"曾发生过删除"。
- **指标回溯性下降** → 按 Agent 的历史统计会因删除而减少。这是"彻底抹掉"的直接代价，在发布说明与追踪页文案中体现，不试图用汇总表抵消。
- **墓碑堆积**（worker 未部署或长期挂掉）→ 会话对用户不可见但数据仍在，是最坏的"以为删了其实没删"。缓解：部署清单把 worker 与 API 视为同一发布单元；worker 每轮打印扫描量与删除行数，便于发现长期非空的墓碑集合。
- **多副本竞争** → `for update skip locked` + 全链路 DELETE 幂等；最坏情况两个副本在同一事务里删同一会话，后者 0 行受影响。
- **BUSY 竞态** → 同步拒绝 + 回收跳过双保险；仍存在毫秒级窗口，此时那一轮的收尾写入命中 0 行而不报错，不会把已删会话写回可见。
- **清理大会话时的事务体量** → 单会话一个事务，checkpoint 行数随轮数与状态节点增长。若单会话体量过大（例如数千个 checkpoint），可按 checkpoint_id 分批提交；先按单事务实现，体量成为问题时再拆。
- **跨库依赖** → 回收需要 `migration_database_url`（平台级连接）可用。worker 本就运行在这一前提上（与 outbox worker 相同），不新增部署依赖。

## Migration Plan

1. 迁移 `0014_session_delete`：加 `deleted_at`（可空）、替换唯一约束为部分唯一索引、加墓碑扫描部分索引。此时旧代码不写 `deleted_at`，部分唯一索引与原先的全量约束等价，可安全先行。
2. 发布后端：删除接口、可见性过滤、`can_delete` 字段、过期路径改造。
3. 启动 `python -m agent_platform.workers.session_purge`，与 outbox worker 并列。
4. 发布前端删除入口。

回滚：先停 worker → 回滚应用 → 迁移 downgrade。**downgrade 前必须确认无墓碑残留**（`select count(*) from execution.execution_session where deleted_at is not null` 应为 0），否则重建全量唯一约束会因同一 `session_key` 的多行而失败。

## Open Questions

- 回收进程的批大小与轮询间隔：按实际墓碑量与单会话体量在实现时调整，不影响规格与任务拆分。
- 追踪页是否需要为"所属会话已被删除"的运行给出说明文案：当前实现下运行记录随会话一并消失，不会出现悬空链接；若后续出现，再补文案。
