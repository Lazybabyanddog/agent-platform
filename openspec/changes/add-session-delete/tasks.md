# Tasks

## 1. 数据模型、迁移与权限点

- [x] 1.1 在 `contexts/execution/infrastructure/tables.py` 为 `ExecutionSession` 增加 `deleted_at: Mapped[datetime | None]`，并把 `uq_execution_session_scope` 从全量唯一约束改为 `where deleted_at is null` 的部分唯一索引，同时为墓碑扫描加部分索引。验证：`alembic upgrade head` 后 `\d execution.execution_session` 显示新列与两个部分索引；现有 `tests/integration/test_agent_session.py` 全部通过。
- [x] 1.2 新建迁移 `alembic/versions/0014_session_delete.py`：`upgrade` 用 `if not exists` 加列、`drop constraint if exists` 去旧约束、建两个部分索引，`downgrade` 反向还原并保证无墓碑时能重建全量唯一约束。验证：空库 `upgrade head` → `downgrade 0013` → `upgrade head` 往返成功；在含墓碑数据时 `downgrade` 按预期报错而非静默丢失。
- [x] 1.3 在 `contexts/platform/domain/permissions.py` 增加 `RUN_DELETE = "run:delete"` 并加入 `BUILTIN_ROLE_PERMISSIONS[ROLE_MEMBER]`，在 `contexts/platform/application/defaults.py` 的 `PERMISSION_DEFS` 增加对应条目。验证：`tests/unit/test_authorization.py` 断言 member 权限集合含 `run:delete`、admin 仍为全量；重复执行 `ensure_platform_defaults` 不产生重复的角色权限链接。

## 2. 可见性收敛与可删标记

- [x] 2.1 `ExecutionSessionRepository.by_scope` / `by_id` / `list_for_agent` 统一追加 `deleted_at is null` 条件。验证：`tests/integration/test_session_history.py` 中置墓碑后，列表查询与按标识查询均不再返回该会话。
- [x] 2.2 `SessionItemResponse` 与 `_session_item` 增加 `can_delete`：`created_by == actor` 为真；`created_by is None` 时取 `actor.is_admin`；其余为假。**不要复用 `owned`**（无主存量会话的 `owned` 对所有成员为真）。验证：集成测试分别覆盖本人、他人、无主会话下的 member 与 admin 四种组合。
- [x] 2.3 确认 `GET /sessions/{id}/history` 对墓碑返回 404 且与"他人会话"响应不可区分。验证：集成测试比较两种情况的响应体与状态码完全一致。

## 3. 删除接口（同步阶段）

- [x] 3.1 在 `ExecutionSessionRepository` 增加 `mark_deleted(session, row, now)`：写入 `deleted_at`、把 `status` 复位为 `IDLE`、清空 `busy_since`。验证：集成测试断言列值写入且状态复位，不删除任何行。
- [x] 3.2 在 `SessionService` 增加 `delete(actor, session_id)`：按租户取行 → 归属判定（创建者 / 无主且管理员）→ `SESSION_BUSY` 冲突判定（复用 `STALE_BUSY_SECONDS = 180` 窗口）→ `mark_deleted` → 写审计 `session.deleted`（含租户、操作者、会话标识）。不存在、他人、无权统一抛 `NotFoundError`。验证：`tests/integration/test_session_delete.py` 覆盖成功、非创建者 404、管理员删无主成功、BUSY 409、陈旧 BUSY 可删。
- [x] 3.3 在 `contexts/execution/api/routes.py` 增加 `DELETE /sessions/{session_id}`，声明 `RUN_DELETE` 权限、返回 `204` 无响应体，并补 OpenAPI 描述。验证：`/openapi.json` 含该路径与 `run:delete` 依赖；重复删除返回 404 而非 204。

## 4. 会话内容回收进程（异步阶段）

- [x] 4.1 新建 `contexts/execution/application/session_purge_service.py`：在平台级连接下按 design D6 的顺序回收单个会话——checkpoint 三表用精确 `thread_id = 'sess-{id}'`、先取 `run.id` 列表再删 `insight.tool_call` / `insight.llm_call`、删 `execution.run`、最后删会话行；每步返回受影响行数并汇总。验证：集成测试构造带 run、事件、checkpoint 与追踪记录的会话，回收后四类表计数归零，且同租户其他会话数据不变。
- [x] 4.2 新建 `workers/session_purge.py`：仿 `workers/outbox.py` 的进程骨架，循环 `select ... where deleted_at is not null` + `for update skip locked`，跳过 `status = BUSY` 且未超过陈旧窗口的会话，逐会话独立事务提交，支持 `--once` 便于测试。验证：`python -m agent_platform.workers.session_purge --once` 在存在墓碑时处理完毕并以 0 退出，墓碑集合为空；无墓碑时立即退出。
- [x] 4.3 保证回收幂等与失败可续：会话行只在最后一步删除；中间步骤失败时回滚该会话事务并保留墓碑。验证：单测在第二步注入异常，断言会话行仍在、下一轮执行完成后数据清空且无重复删除报错。

## 5. 统一"过期即新会话"路径

- [x] 5.1 将 `SessionService.bind`（`session_service.py:147-150`）与预览分支（`session_service.py:241-243`）中的 `repo.delete(...)` 改为 `mark_deleted(...)`，让旧快照交由回收进程处理，且该路径不写审计。验证：`tests/integration/test_agent_session.py` 断言过期标识复用时旧行仍在且带 `deleted_at`、新会话为新行且 `thread_id` 不同、历史为空。
- [x] 5.2 复核改造后 `by_scope` 不会命中墓碑，且同一 `session_key` 立即复用时不再触发唯一约束冲突。验证：连续两次"过期 → 复用"得到两个不同 `session_id`，无 500。

## 6. 调试台前端

- [x] 6.1 `api/endpoints.ts` 增加 `deleteSession(sessionId)`，`SessionItem` 增加 `can_delete`；若类型来自生成物则先启动后端再执行 `npm run gen:api`。验证：`npm run typecheck` 通过。
- [x] 6.2 `components/agent/AgentSessionList.vue` 增加行内删除入口：仅在 `can_delete` 为真时渲染，`@click.stop` 阻止触发选中，行级 loading 防重复提交，通过 `emit('delete', item)` 上抛。验证：点击删除不改变选中项；无权限行不出现入口；点击后按钮进入 loading。
- [x] 6.3 `views/PlaygroundView.vue` 接入删除流程：`ElMessageBox.confirm`（文案标明不可恢复）→ 调用接口 → 成功后 `sessions.splice(...)` 且 `total -= 1`，不重新加载列表；若删的是 `activeSession` 则复用 `clearSessionState()` 清空对话区与地址栏标识；失败保留行并提示，`SESSION_BUSY` 提示稍后重试。验证：手工验收清单——删除非当前会话、删除当前会话、取消确认、删除失败、删除执行中会话、删除他人会话（无入口）六种情形逐一通过。

## 7. 端到端验证与交付

- [x] 7.1 补齐 `tests/integration/test_session_delete.py` 的端到端用例：建会话并产生轮次 → 删除 → 列表与历史均不可见 → 执行回收 → 追踪查询不再出现该会话的运行。验证：`pytest tests/integration/test_session_delete.py -q` 全绿。
- [x] 7.2 在部署说明中补充 `agent_platform.workers.session_purge` 的启动方式与"必须与 API 同批发布"的要求，写明回滚前需确认无墓碑残留。验证：按文档命令可启动进程；`select count(*) from execution.execution_session where deleted_at is not null` 在稳态下保持为 0。
