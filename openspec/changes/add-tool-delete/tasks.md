# Tasks

## 1. 数据模型与迁移

- [x] 1.1 在 `contexts/catalog/infrastructure/tables.py` 为 `Tool` 增加可空 `deleted_at`，把 `uq_tool_tenant_id_code` 从全量唯一约束改为 `where deleted_at is null` 的部分唯一索引 `uq_tool_tenant_id_code_active`，并增加 `ix_tool_deleted_at` 墓碑部分索引；在表定义注释中写明墓碑为终态、无回收进程。验证：`alembic upgrade head` 后查看 `catalog.tool` 结构显示新列与两个索引，且现有 `tests/integration/test_catalog.py` 工具相关用例全部通过。
- [x] 1.2 新建迁移 `alembic/versions/0015_tool_delete.py`（`down_revision = 0014_session_delete`）：`upgrade` 用 `if (not) exists` 加列、`drop constraint if exists` 去旧约束、建两个索引；`downgrade` 先重建全量唯一约束再删列。迁移 docstring 记录回滚前提（须先确认无「墓碑 + 同编码新行」）。验证：空库 `upgrade head` → `downgrade 0014` → `upgrade head` 往返成功；构造墓碑与同编码新行后 `downgrade` 按预期以唯一冲突报错而非静默丢失删除标记。
- [x] 1.3 在 `tests/integration/test_catalog.py` 增加数据层用例：删除其一后同租户可用同一编码新建工具、不同租户同编码互不影响、新建工具为新标识。验证：`pytest tests/integration/test_catalog.py -q` 全绿，且断言新工具标识不等于被删工具标识。

## 2. 可见性收敛与权限

- [x] 2.1 改造 `ToolRepository`：`by_id` / `by_code` / `list` 默认追加 `deleted_at is null`，并提供 `include_deleted=True` 的显式读取通道供发布复检使用；确认 `by_code` 在同编码有墓碑时命中新行而不是旧行。验证：集成测试断言墓碑在默认通道不可见、在显式通道可取到、创建工具时不会把墓碑误判为编码冲突。
- [x] 2.2 逐个确认以工具标识为入口的 service 方法（`get` / `list_versions` / `add_version` / `set_status` / `get_grant` / `grant` / `revoke` / `execute`）在墓碑上统一返回 `404`，不产生写操作。验证：参数化集成测试覆盖这些端点，断言响应体与操作一个不存在的工具完全一致。
- [x] 2.3 在 `tests/integration/test_authorization.py` 增加越权用例：仅具备 `tool:read` 的 member 调用删除被拒绝，工具仍可见且状态、版本、授权不变；admin 调用成功。验证：`pytest tests/integration/test_authorization.py -q` 通过，且用例断言删除前后工具视图一致。

## 3. 删除接口、运行时拒绝与历史回归

- [x] 3.1 在 `ToolService` 增加 `delete(actor, tool_id)`：按租户取行 → 不存在抛 `NotFoundError` → 写 `deleted_at` → 同事务写审计 `tool.deleted`（含 `code` / `name`）→ 提交；不删除任何行、不改动 `status`、不做引用计数。验证：集成测试断言墓碑列值、审计事件可查、`tool_version` / `tool_grant` / `insight.tool_call` 行数与删除前一致、二次删除返回 `404`。
- [x] 3.2 在 `contexts/catalog/api/routes.py` 增加 `DELETE /tools/{tool_id}`：声明 `TOOL_MANAGE`、返回 `204` 无响应体，description 写明不可恢复、编码释放、历史调用与审计保留。验证：导出的 `openapi.json` 含该路径与权限依赖；调用二次删除返回 `404` 而非 `204`。
- [x] 3.3 在 `ToolService.check_invocable` 的 `status` 判定之前增加墓碑判定，返回可识别的 `TOOL_DELETED` 错误；让 `agent_service._resolve_tools` 与 `release_service` 的发布复检走 `include_deleted=True`，把已删除工具的 `reason` 报为 `tool is deleted`。验证：集成测试断言执行拒绝发生在任何外部请求之前且记为失败调用、发布复检 problems 的 `reason` 字面值为 `tool is deleted`、旧 Agent 版本快照与绑定未被修改。
- [x] 3.4 补历史可查回归用例：删除前产生若干工具调用与审计事件，删除后 `GET /api/v1/tool-calls?tool_id=...` 与审计查询仍返回删除前的记录与统计；用同编码新建工具后，分别按新旧 `tool_id` 查询互不串数据。验证：`pytest` 断言两次查询的记录集合分别等于删除前集合与空集合，且 `insight` 查询路径无需改动即通过。

## 4. API 契约与控制台

- [x] 4.1 重新导出 `backend/openapi.json` 并在 `frontend/` 执行 `npm run gen:api`，使 `src/api/schema.d.ts` 中 `/api/v1/tools/{tool_id}` 出现 delete 操作（当前为 `delete?: never`）；不手工编辑生成物。验证：生成物 diff 仅包含该新增操作，`npm run typecheck` 通过。
- [x] 4.2 在 `frontend/src/api/endpoints.ts` 增加 `deleteTool(toolId)`，并在删除类接口处注释语义（软摘除、不可恢复、历史保留）。验证：`npm run typecheck` 通过，且接口路径与生成物一致。
- [x] 4.3 在 `frontend/src/views/ToolListView.vue` 操作列增加删除按钮：加宽操作列、仅 `canManage` 可见、`ElMessageBox.confirm` 文案覆盖「列表不再显示 / 编码可复用 / 不可恢复 / 历史调用与审计仍保留」、行级 `deletingId` 防重复提交、成功后 `await load()`、失败保留行并 `ElMessage.error(describeError(err))`、对 `404` 给出可读提示。验证：`npm run typecheck` 通过；手工验收覆盖确认成功、取消、删除失败、无权限行无入口、进行中重复点击五种情形。
- [x] 4.4 在 `frontend/src/views/ToolDetailView.vue` 页头增加删除按钮（`v-if="canManage"`、同一套确认与错误反馈），成功后 `router.push('/tools')`；已删除工具的详情地址沿用现有 `statusCode` / `error` 分支显示可读空状态而非空白页。验证：`npm run typecheck` 通过；手工验收覆盖详情页删除后回到列表、浏览器后退到已删除详情时不空白。

## 5. 端到端集成检查

- [x] 5.1 运行后端工具相关测试集与前端检查：`pytest tests/integration/test_catalog.py tests/integration/test_authorization.py tests/e2e/test_tool_console_flow.py tests/integration/test_tool_calling_foundation.py -q`、`npm run typecheck`、`npm run build`。验证：全部通过，既有工具注册、授权、执行与 MCP 流程无回归。
- [x] 5.2 复核在途变更（`add-model-tool-calling-foundation`、`agent-console`）与未归档的 `mcp-tool-console`、`add-contract-context-console` 对 `tool_service.py`、`routes.py`、`endpoints.ts` 及两个工具视图的改动，确认本变更未覆盖他人改动；运行 `openspec validate add-tool-delete --type change`。验证：`git diff` 复核无意外覆盖，`openspec validate` 通过且 `console/tool-management` 的 delta 与本变更需求集不重叠。

## Workflow follow-up

- 评审通过后归档变更，并确认 `catalog/tool-registry` 与 `console/tool-management` 的增量已合入主规格；注意其它共用 `console/tool-management` 路径的变更尚未归档，归档时按需求集合并。
