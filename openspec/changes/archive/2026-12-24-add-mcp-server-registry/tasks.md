# Tasks

## 1. 后端：数据模型与迁移

- [x] 1.1 在 `backend/src/agent_platform/contexts/catalog/infrastructure/tables.py` 新增 `McpServer`（`code/name/description/transport/url/auth/headers/timeout_s/status/deleted_at`，`(tenant_id, code) where deleted_at is null` 部分唯一索引）与 `McpServerProbe`（`server_id/verdict/latency_ms/tool_count/error_summary/created_by`），并给 `Tool` 增加 `mcp_server_id`（可空，`ondelete="SET NULL"`）；验证：`python -c "from agent_platform.shared.metadata import metadata; assert {'catalog.mcp_server','catalog.mcp_server_probe'} <= set(metadata.tables)"` 通过，且 `pytest tests/unit/test_rls_hook.py -q` 通过
- [x] 1.2 在 `backend/src/agent_platform/contexts/catalog/infrastructure/repositories.py` 新增 `McpServerRepository`（`create/by_id/by_code/list/soft_delete/set_status`）与 `McpServerProbeRepository`（`append/latest_by_server/list_for_server`），查询强制带 `tenant_id` 且默认 `deleted_at is null`；验证：新增 `tests/integration/test_mcp_server_registry.py` 断言同 `code` 在软删后可重建、跨租户按 id 查询返回空
- [x] 1.3 新增 `backend/alembic/versions/0017_mcp_server_registry.py`（设计文档写作 0016，但 `0016_secret_code_category` 已占用该 revision 并成为 head，迁移顺延并指向它）：以 `metadata.create_all` 建两张表、`alter table catalog.tool add column if not exists mcp_server_id uuid` 加外键，补 `tenant_policies`，`mcp_server_probe` 走 `grant_app_role(append_only_tables=[...])`，`downgrade` 按"先删列再删表"顺序；验证：`alembic upgrade head` → `alembic downgrade -1` → `alembic upgrade head` 往返成功，且 `select has_table_privilege('agent_app','catalog.mcp_server_probe','UPDATE')` 为 false

## 2. 后端：接入点登记与探活

- [x] 2.1 新增 `backend/src/agent_platform/contexts/catalog/domain/mcp_server.py`：`validate_server_spec()` 直接调用既有 `validate_mcp_endpoint()`，并归一化 `code`（1~64，`[A-Za-z0-9_.-]`）、`name` 与 `description` 长度；验证：新增单测覆盖 `stdio`、非绝对地址、超时越界、未知 `auth` 类型、非法 `code` 五种输入，各自命中对应字段
- [x] 2.2 新增 `backend/src/agent_platform/contexts/catalog/application/mcp_server_service.py` 与 `api/routes.py` 的 `POST/GET /api/v1/mcp-servers`、`GET/PATCH/DELETE /api/v1/mcp-servers/{id}`（写操作 `TOOL_MANAGE`，读 `TOOL_READ`），删除为墓碑；验证：集成测试断言 `code` 冲突返回 409、软删后同 `code` 可重建、只读用户写操作返回 403
- [x] 2.3 新增 `POST /api/v1/mcp-servers/{id}/probe`：复用 `McpProbeService.probe()`，把结论写入 `mcp_server_probe` 并返回 `verdict/latency_ms/tool_count/error_summary`，失败不改变接入点状态；验证：对 `local_mcp_server()` 探活断言 `verdict="OK"`、`tool_count==1`，且 `tool`/`tool_version` 行数前后不变；对未监听端口断言 `MCP_PROBE_UNREACHABLE` 且 `mcp_server.status` 不变
- [x] 2.4 在 `api/schemas.py` 中定义接入点请求/响应模型，列表项携带最近一次探活摘要（`verdict` + `created_at`）与关联工具数；验证：`pytest tests/integration/test_mcp_server_registry.py -q` 通过，且重新导出的 `backend/openapi.json` 中出现 `/api/v1/mcp-servers` 路径

## 3. 后端：批量导入

- [x] 3.1 新增 `POST /api/v1/mcp-servers/{id}/import-tools`，请求体为 `{tools: [{remote_name, code}], risk_level}`：服务端在事务外调用一次 `list_tools()`，用接入点的 `transport/url/auth/headers/timeout_s` 与远端的 `name/description/input_schema` 拼出自足 `spec`，再在单事务内创建工具与首版本，逐条返回 `created/skipped/failed` 与原因；验证：对 `local_multi_tool_server()` 导入 2 个工具后断言工具 `type=MCP`、最新版本 `spec.url` 等于接入点 `url`、`spec.input_schema` 等于远端返回
- [x] 3.2 覆盖冲突、远端缺失、超限三个分支：`code` 已存在时 `skipped` 且既有工具版本未变；所选远端工具名不在当前清单时 `failed` 并说明远端未声明；单批超过 50 时整批 400 且零写入；验证：`pytest tests/integration/test_mcp_server_import.py -q` 通过
- [x] 3.3 确保导入后工具为 `ACTIVE` 且无 `tool_grant`：授权前 `POST /tool-versions/{id}/execute` 返回权限失败，授权后返回成功；验证：集成测试断言两次调用的状态码差异，并断言授权前 `tool_grant` 行数为 0
- [x] 3.4 新增 `GET /api/v1/mcp-servers/{id}/tools`：返回 `mcp_server_id` 指向该接入点的工具，含远端工具名、风险等级、授权状态、最新版本时间与 `url_drift`（最新版本 `spec.url` ≠ 接入点 `url`）；验证：把一个关联工具的新版本地址改成另一个地址后 `url_drift` 为 true，且该工具版本内容未被修改
- [x] 3.5 在 `docs/mcp-tool-onboarding.md` 追加「接入点批量导入」一节（导入接口字段、单批上限、逐条结果语义、导入后必须授权），该文件由 `add-mcp-onboarding-guide` 交付，若尚未落地则按其章节结构写在「手工登记流程」之后；验证：按文档字段构造的请求能成功导入，文中字段名与 `api/schemas.py` 一致

## 4. 前端：接入点页签与探活

- [x] 4.1 运行 `npm run gen:api` 更新 `frontend/src/api/schema.d.ts`，并在 `frontend/src/api/endpoints.ts` 增加接入点 CRUD、探活、导入、关联工具的封装与类型导出；验证：`npm run typecheck` 通过，且 `schema.d.ts` 中出现 `/api/v1/mcp-servers` 与 `/api/v1/mcp-servers/{server_id}/import-tools`
- [x] 4.2 在 `frontend/src/views/ToolListView.vue` 顶部改为「工具 / 接入点」双页签（不新增侧栏入口），接入点页签展示 `code`、名称、传输方式、地址、状态、最近探活结论与时间、关联工具数，含空状态；新建与探活入口仅对 `TOOL_MANAGE` 可见；验证：`npm run typecheck` 通过，只读账号看不到新建/探活按钮，租户无接入点时展示空状态
- [x] 4.3 新增 `frontend/src/components/tool/McpServerForm.vue`（传输方式固定 `streamable_http` 并标注不支持 `stdio`、地址、鉴权与凭据、请求头、超时），按后端规则做字段级校验；验证：填非绝对地址时在地址字段提示且不发请求，后端 409 时在 `code` 字段提示并保留已填内容
- [x] 4.4 新增 `frontend/src/views/McpServerDetailView.vue` 与路由 `/mcp-servers/:serverId`（面包屑只显示文字，不出现占位图标），展示接入点配置、最近探活结论、探活入口、关联工具列表与漂移标记；验证：`npm run typecheck` 通过，探活后结论与时间即时更新且无需刷新整页

## 5. 前端：批量导入向导

- [x] 5.1 新增 `frontend/src/components/tool/McpImportWizard.vue`：选择接入点 → 探活拉取远端清单 → 多选（已导入项标注「已导入」且默认不勾选）→ 设置 `code` 前缀与默认风险等级 → 提交；验证：勾选 2 个未导入项提交后结果区出现 2 条成功，工具列表出现对应新工具
- [x] 5.2 向导交互约束：提交中禁止重复提交、超过单批上限阻止提交并提示、逐条结果（成功/跳过/失败及原因）在提交后保留；验证：构造「一条 `code` 冲突 + 一条成功」的提交，结果区两类结果同时可见且失败原因可读
- [x] 5.3 导入结果区与工具列表对未授权工具标注「未授权」并提供跳转授权入口；验证：从入口完成授权后返回列表，该标识消失

## 6. 端到端与回归

- [x] 6.1 在 `backend/tests/integration/mcp_server.py` 增加 `local_multi_tool_server()`（至少 3 个确定性工具），不修改既有 `build_server()`；验证：`pytest tests/integration/test_tool_mcp_probe.py -q` 仍通过（该用例对工具清单做了有序等值断言）
- [x] 6.2 新增 `backend/tests/e2e/test_mcp_registry_flow.py`：登记接入点 → 探活 → 导入 3 个工具 → 逐个授权 → 绑定 Agent 版本 → 发布 → invoke，断言调用轨迹中出现远端工具名与耗时；验证：`pytest tests/e2e/test_mcp_registry_flow.py -q` 通过
- [x] 6.3 全量回归；验证：`pytest -q`（`backend/` 下）与 `npm run typecheck && npm run build`（`frontend/` 下）均通过

## Workflow follow-up

- 建议先归档 `add-mcp-onboarding-guide`，再归档本变更，避免同一份文档的两处增量交错。
- 评审通过后归档本变更，并确认 `catalog/mcp-server-registry` 成为新主规格、`console/tool-management` 的接入点与导入向导要求已合入。
- 后续独立需求（不在本期）：定时巡检、OpenAPI/Swagger 导入、tool-hub 出网收敛、用户级身份透传。
