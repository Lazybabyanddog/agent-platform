# Proposal

## Why

工具注册后没有任何移除手段：控制台只能停用，`status = DISABLED` 的行仍永久占据列表与 `(tenant_id, code)` 唯一键，误建的测试工具既清不掉、编码也无法复用。而工具又被 Agent 版本快照与只追加的调用记录引用，物理删除会直接断链。因此需要的不是「删掉一行」，而是「管理面摘除、数据面留痕」。

本变更按已确认的方向落地：列表里清理掉、编码可复用、历史记录还能查；不采用「删除 = 停用」的替代方案。

## What Changes

- 新增 `DELETE /api/v1/tools/{tool_id}`：同步标记墓碑 `deleted_at` 并返回 `204`，工具立即从列表与详情读取中消失；不物理删除任何行。
- 编码立即释放：`uq_tool_tenant_id_code` 改为仅约束未删除行的部分唯一索引，同一租户可用原 `code` 重新注册（新行、新标识），旧工具的历史数据不会串到新工具上。
- 历史全部保留：`tool_version`、`tool_grant`、`insight.tool_call`、Agent 版本快照与绑定、平台审计事件均不删除；`/api/v1/tool-calls?tool_id=...` 与审计查询对已删除工具仍返回原有记录。
- 删除不因 Agent 版本引用而阻断；改为在新建 Agent 版本与发布复检时明确报告「工具已删除」，运行时调用返回可识别的 `TOOL_DELETED` 错误。
- 权限复用 `TOOL_MANAGE`，与新建、启停、授权、测试调用等工具写操作一致，不新增权限点；重复删除按不存在处理返回 `404`。
- 删除写入 `tool.deleted` 审计事件，与墓碑在同一事务提交。
- 控制台工具列表与详情页增加删除入口，仅对具备 `tool:manage` 的用户可见：二次确认文案说明「列表不再显示、编码释放、不可恢复、历史调用与审计仍保留」；成功后回到列表并刷新，失败保留当前行并给出可读原因。
- 可见集合收窄：`GET /tools`、`GET /tools/{id}`、版本/授权/测试调用等以工具标识为入口的读取，对已删除工具返回 `404`；控制台不提供回收站或恢复入口。

## Capabilities

### New Capabilities

- `console/tool-management`: 控制台工具管理的删除入口——按权限显示、二次确认、不可恢复与历史保留的明确文案、成功与失败反馈。该路径已由 `mcp-tool-console`、`add-contract-context-console` 等未归档变更规划并沿用，本变更只新增删除相关需求，与既有需求集不重叠。

### Modified Capabilities

- `catalog/tool-registry`: 新增「工具删除」需求——墓碑式摘除、编码释放、历史与授权数据保留、不因 Agent 版本引用阻断、运行时拒绝与审计留痕。

## Impact

- **API**：新增 `DELETE /tools/{tool_id}`；所有以工具标识为入口的读取与写操作对墓碑返回 `404`；重新导出 `backend/openapi.json` 并执行 `npm run gen:api` 更新 `frontend/src/api/schema.d.ts`（当前 `delete?: never`）。
- **数据库**：`catalog.tool` 新增可空 `deleted_at`，全量唯一约束改为 `where deleted_at is null` 的部分唯一索引，另加墓碑部分索引；迁移 `0015_tool_delete`（沿用 `0011` / `0014` 的 `if (not) exists` 写法）。
- **后端**：`catalog/infrastructure/tables.py`、`catalog/infrastructure/repositories.py`、`catalog/application/tool_service.py`、`catalog/api/routes.py`；`agent/application/agent_service.py` 与 `release_service.py` 的工具复检需给出「已删除」而非「已停用/不存在」的原因。
- **前端**：`api/endpoints.ts` 增加 `deleteTool()`；`views/ToolListView.vue`、`views/ToolDetailView.vue` 增加删除入口与确认流程。
- **测试**：`backend/tests/integration/test_catalog.py`（删除后不可见、编码复用、二次删除 404、越权、历史调用与审计仍可查）、`test_authorization.py`、后续 e2e 工具流程回归、`npm run typecheck`。
- **不改动**：不新增表、不新增权限点、不引入异步回收进程、不改变 `insight` 只追加表的数据库授权；`execution` 运行时只增加对墓碑的拒绝判定。
