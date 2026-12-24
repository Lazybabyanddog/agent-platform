# Design

## Context

动机见 `proposal.md — Why`。塑造方案的现状与约束：

- `catalog.tool` 没有 `deleted_at`；`uq_tool_tenant_id_code(tenant_id, code)` 是全量唯一约束；`ToolRepository` 的 `by_id` / `by_code` / `list` 只按 `tenant_id` 过滤。
- `catalog.tool_version` 与 `catalog.tool_grant` 都通过 `ON DELETE CASCADE` 外键挂到工具行。物理删工具行会连带清除版本与授权，而 `agent_version.snapshot`（冻结 `tool_id` / `tool_code` / `tool_version_id`）与 `agent_version_binding`（`resource_type = TOOL_VERSION`，RLS 标记 append-only）随即悬空，`release_service` 的发布复检会退化为 `not found`。
- `insight.tool_call` 只存 `tool_id` / `tool_version_id` / `tool_code`，无外键，RLS 收回了应用角色的 UPDATE/DELETE；`ToolCallService.overview` 按 `tool_id` 直接查该表，不 join `catalog.tool`。因此只要工具行还在、且调用记录不动，历史查询天然成立——不需要为「历史可查」新增任何表或接口。
- `agent_service._resolve_tools` 与 `release_service` 的复检路径是「`ToolVersionRepository.by_id` → `ToolRepository.by_id` → 判 `status`」。若 `by_id` 直接过滤墓碑，已删除会被误报成 `tool is disabled`；需要一条能取到墓碑的读取通道。
- `ToolService.check_invocable` 只校验 `status == ACTIVE` 与授权。删除不改动 `status`，因此墓碑若不显式判定，运行时仍会放行。
- Prompt 的删除范式是「物理删 + 引用计数 `409 PROMPT_IN_USE` + 先解引用」。`PromptRepository.count_agent_version_references` 统计 join 存活 Agent 的绑定行；工具的引用方是不可变 Agent 版本快照与 append-only 绑定表，使用者没有「从已发布版本上摘掉工具」的操作，照抄会得到一个永远报 409 且无解的入口。
- 项目已有两套墓碑范式：`0011_agent_soft_delete` 与 `0014_session_delete`，都用 `if (not) exists` 兼容「全新库 `create_all` 已按最新 metadata 建表」与「增量升级」两种情形；当前 head 是 `0014_session_delete`。
- 契约链：后端路由 → 导出 `backend/openapi.json` → `npm run gen:api` → `frontend/src/api/schema.d.ts`（当前 `/tools/{tool_id}` 是 `delete?: never`）。

## Goals / Non-Goals

**Goals:**

- 删除请求只改一行并同步返回，耗时与工具版本数、历史调用量无关。
- 删除后编码立即释放，旧标识的历史数据与同编码的新工具完全隔离。
- 所有「工具是否可用」的判定点对墓碑给出一致、可区分的结果。
- 历史调用与审计在删除后无需任何补偿逻辑即可继续查询。

**Non-Goals:**

- 不物理删除工具行、版本、授权、调用记录、Agent 快照与绑定。
- 不提供回收站、已删除工具列表、只读详情页或恢复入口。
- 不新增权限点，不改变内置角色映射。
- 不把删除实现为 `status = DISABLED`；停用继续是独立操作。
- 不引入 worker、任务表或墓碑回收进程；不改动 `insight` 只追加表的数据库授权。
- 不做引用阻断、解引用流程或跨租户批量删除。

## Decisions

### D1. 同步写墓碑 `deleted_at`，不物理删，也不做两阶段回收

事务内：存在性与租户校验 → 写 `deleted_at` → 写审计 `tool.deleted` → 提交 → `204`。工具行、版本、授权、调用记录一律不动。

- 替代方案 A：物理删工具行，仿 `prompt_service.delete`。不选——`ON DELETE CASCADE` 会清掉版本与授权，已发布 Agent 版本的快照与绑定永久悬空，发布复检只能报 `not found`，且 `insight.tool_call` 里的 `tool_id` 再也关联不到编码。
- 替代方案 B：软删 + 异步 worker 回收（`add-session-delete` 的 D1/D2）。不选——会话需要回收是因为正文散落在 checkpoint 三表与只追加追踪表里、量随轮数增长；工具没有这个体量，且历史明确要求保留，没有需要回收的东西。多一个常驻进程只增加部署与故障面。
- 选墓碑的理由：一行写入即可让管理面摘除，同时保留所有外键与弱引用的可解析性。

墓碑是**终态**，不是中间态。删除不改动 `status`，避免把「停用」与「已删除」两个正交状态混在一个枚举里。

### D2. 不阻断 Agent 版本引用

删除接口不做引用计数，也不返回 `TOOL_IN_USE`。

- 依据：Agent 版本不可变、`agent_version_binding` append-only，使用者无法解除历史版本的引用；`count_agent_version_references` 只排除软删 Agent，任何存活 Agent 的历史版本一旦绑定就永久占用。
- 替代方案：照抄 Prompt 的 409 阻断。不选——它要求用户删掉所有引用该工具的 Agent 才能删工具，与「列表里清理掉」的目标冲突，且老数据会让功能不可用。
- 代价转移到「使用侧」：已删除工具不能被新建 Agent 版本选用，发布复检给出 `tool is deleted`，运行时拒绝调用（见 D4）。历史快照保持原样、可回放，只是不能再被重新发布执行。

### D3. 部分唯一索引释放编码，并同步收敛 `by_code`

```
drop constraint uq_tool_tenant_id_code
create unique index uq_tool_tenant_id_code_active
  on catalog.tool (tenant_id, code) where deleted_at is null
create index ix_tool_deleted_at
  on catalog.tool (deleted_at) where deleted_at is not null
```

- 全量唯一约束会让墓碑继续占用 `code`；`ToolRepository.by_code` 也必须加 `deleted_at is null`，否则 `create` 的查重会把墓碑误判为冲突、或在复用编码时命中旧行。
- 同编码的新工具是新行新标识；`insight.tool_call` 按 `tool_id` 存储，因此新旧工具的历史天然隔离，无需回填或改 `tool_code`。
- 沿用 `0011` / `0014` 的 `if (not) exists` 写法，迁移 `0015_tool_delete`，`down_revision = 0014_session_delete`。
- `downgrade` 先重建全量唯一约束再删列：存在「墓碑 + 同编码新行」时会以唯一冲突失败，而不是静默丢掉删除标记，与 `0014` 的处理一致。

### D4. 可见性采用「默认过滤 + 显式含墓碑」双通道

- 默认通道：`ToolRepository.by_id` / `by_code` / `list` 全部追加 `deleted_at is null`。这样 `get` / `list` / `set_status` / `grant` / `revoke` / `list_versions` / `add_version` / `execute` 等所有以工具标识为入口的 service 方法都会自动对墓碑返回 `NotFoundError`，无需逐个改业务方法，重复删除自然得到 `404`。
- 显式通道：提供 `include_deleted=True` 的内部读取，仅供发布复检与 Agent 版本解析使用。它们仍走 `ToolVersionRepository.by_id`（版本行保留），拿到墓碑后返回 `reason = "tool is deleted"`，与 `tool is disabled` / `not found` / `tool is not granted` 区分开。
- `check_invocable` 在 `status` 判定之前先判 `deleted_at`，抛 `TOOL_DELETED`；该检查在任何外部请求之前完成，失败按现有调用记录链路记为失败调用。
- 替代方案：给 `ToolStatus` 增加 `DELETED` 枚举。不选——会让停用开关、列表状态标签与所有 `status` 判定点都要处理第三种值，且无法表达「删除前是启用还是停用」；`deleted_at` 与 `status` 正交更符合现有 `0011` / `0014` 的建模。

### D5. 权限复用 `TOOL_MANAGE`，审计与墓碑同事务

- 新建、启停、授权、探测、测试调用统一使用 `TOOL_MANAGE`，`console/tool-management` 的「写操作按权限降级」需求已覆盖；不新增 `tool:delete`。
- 与 `add-session-delete` 新开 `run:delete` 的差别：会话需要让「能看」与「能删」分别授予 member；工具的所有写操作本来就只对 `TOOL_MANAGE` 开放，没有这个诉求。
- 审计 `audit_service.record(action="tool.deleted", resource_type="tool", resource_id=..., detail={code, name})` 在同一 `session_scope` 内写入，与 `prompt_service.delete` 一致；审计表是弱引用，不依赖工具行继续可见。

### D6. 「历史可查」落在数据层与 API 层，控制台不新增入口

- `GET /api/v1/tool-calls?tool_id=...` 与审计查询既不校验工具可见性、也不 join `catalog.tool`，因此对已删除工具继续返回原记录；本变更**不改动** `insight` 侧的查询与授权。
- 已删除工具不再出现在列表，详情页按 D4 返回 `404`；符合「列表里清理掉」「不可恢复」。历史调用记录仍通过既有调用查询接口按 `tool_id` 获取（调用方持有标识即可），不依赖工具在控制台可见。
- 替代方案：保留一个只读的「已删除工具详情页」或在列表加「已删除」筛选，让界面上也能点进去看调用记录。不选——那实质是回收站，会与「不提供恢复入口」「列表清理掉」冲突，也让 `canManage` 降级与详情页的编辑态需要处理大量只读分支。
- 这是本变更对「历史记录还能查」的明确口径：**记录不丢、接口可查、界面不新增已删除工具入口**。若期望的是控制台上点开已删除工具查看调用记录，需要另行扩展范围。

### D7. 前端沿用 Prompt 的确认范式，但按工具语义改写

- 列表操作列（当前宽度 90，只有「详情」）与详情页页头增加 `v-if="canManage"` 的删除按钮；`ElMessageBox.confirm` 文案覆盖「不可恢复 + 编码释放 + 历史保留」三件事，不像 Prompt 那样说「全部版本一并清除」（本变更不删版本）。
- 成功：列表页重新 `load()`（与 `toggleStatus` 失败后的处理一致）；详情页 `router.push('/tools')`。失败：`ElMessage.error(describeError(err))`，保留当前行/页面，不做乐观删除。
- 行级 `deletingId` 防重复提交；`404`（工具已被他人删除）给出可读提示后刷新列表，不需要 `PROMPT_IN_USE` 那种专门错误码分支——本变更没有阻断型冲突码。
- `deleteTool()` 走 `api.delete<void>('/tools/${id}')`；`schema.d.ts` 由 `npm run gen:api` 重新生成，不手改生成物。

## Risks / Trade-offs

- **墓碑永久堆积** → 本变更不提供清理进程，`catalog.tool` 行数只增不减。缓解：`ix_tool_deleted_at` 部分索引让按墓碑扫描的成本只与墓碑数相关；默认查询全都走 `where deleted_at is null`，不受墓碑增长影响；后续若需要合规清理，作为独立变更评估（届时仍须保留 `insight` 历史与审计）。
- **同编码新旧工具混淆** → 用户看到两个时期同 `code` 的工具，但历史记录按 `tool_id` 归属。缓解：确认文案明确编码会被释放；调用记录始终按标识而非编码关联；不做按编码回填。
- **发布复检误报** → 默认过滤会让已删除退化成 `tool is disabled` 或 `not found`。缓解：D4 的显式通道 + 集成测试断言 `reason` 字面值。
- **迁移回滚撞唯一约束** → 删除后又用同编码注册过工具时，`downgrade` 重建全量唯一约束会失败。缓解：与 `0014` 一致地让失败显式暴露；回滚前先确认 `select count(*) from catalog.tool where deleted_at is not null` 以及同编码重复情况。
- **与在途变更冲突** → `add-model-tool-calling-foundation`（29/31）与 `agent-console`（39/43）仍在进行中，`mcp-tool-console`、`add-contract-context-console` 已完成但未归档且共用 `console/tool-management` 路径。缓解：实现前复核这些变更对 `tool_service.py`、`routes.py`、`endpoints.ts` 与两个工具视图的改动；本变更的 delta 只新增删除相关 requirement，不修改既有需求，归档时按需求集合并。
- **详情页删除后浏览器后退** → 已删除工具详情按 `404` 处理，界面须给出可读的空状态而非报错空白页。缓解：沿用 `ToolDetailView` 现有的 `statusCode` / `error` 分支。
- **软删不改变 `insight` 授权** → 应用角色仍不能删调用记录。这是「历史保留」的既有保障，不是本变更引入的限制。

## Migration Plan

1. 应用迁移 `0015_tool_delete`：加 `deleted_at`、替换唯一约束为部分唯一索引、加墓碑部分索引。此时旧代码不写 `deleted_at`，部分唯一索引与原先的全量约束等价，可安全先行。
2. 发布后端：表模型、仓库默认过滤与显式通道、`ToolService.delete`、`DELETE /tools/{tool_id}`、发布复检与运行时拒绝。
3. 重新导出 `backend/openapi.json`，执行 `npm run gen:api` 更新 `frontend/src/api/schema.d.ts`。
4. 发布前端删除入口。

回滚：先回滚前端与后端，再执行 `downgrade`；`downgrade` 前须确认没有「墓碑与同编码新行」共存，否则重建全量唯一约束会失败。墓碑行本身不随回滚消失，回滚后旧代码会重新看到它们——如需彻底回退数据，须先人工清理墓碑并评估历史引用。
