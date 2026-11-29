# Tasks

## 1. 数据模型与迁移

- [ ] 1.1 在 `platform/domain/enums.py` 新增 `SecretCategory(LLM="llm", MCP="mcp")`，在 `platform/infrastructure/tables.py` 给 `SecretRef` 加 `code: String(64)` 与 `category: Enum(SecretCategory, native_enum=False, length=16)`（可空），并加 `UniqueConstraint("tenant_id", "code", name="uq_secret_ref_tenant_code")`；验证：`python -c "from agent_platform.shared.metadata import metadata; t=metadata.tables['platform.secret_ref']; assert {'code','category'} <= set(t.c.keys())"` 通过，且 `pytest tests/unit/test_rls_hook.py -q` 通过
- [ ] 1.2 新增 `backend/alembic/versions/00NN_secret_code_category.py`（编号按 apply 时的 head 顺延，避开在途变更占用的 `0016`）：先加两列 nullable，`update platform.secret_ref set code = name where code is null`，按 `catalog.model_provider.secret_ref_id` 反推 `category='llm'`、按 `catalog.tool_version.spec -> 'auth' ->> 'secret_ref_id'` 反推 `'mcp'`（两域都引用保持 NULL），再 `set not null` 并建唯一索引；`downgrade` 只删索引与两列；验证：`alembic upgrade head` → `downgrade -1` → `upgrade head` 往返成功，且升级后 `select count(*) from platform.secret_ref where code is null` 为 0
- [ ] 1.3 在 `platform/infrastructure/repositories.py` 的 `SecretRepository` 增加 `by_code()`、`list_for_tenant(..., category=None)`、`update_identity()`（改 `name`/`category`），`create()` 增加 `code` 与 `category` 入参；查询一律带 `tenant_id`；验证：`tests/integration/test_secret_identity.py` 断言跨租户按 code 查询返回空、同 code 在同租户内只能存在一条

## 2. 凭据服务与接口

- [ ] 2.1 `SecretService.create` 改为按 `code` 查重并抛 `ConflictError`（删除"同名即轮换"分支），`SecretView` 增加 `code` / `name` / `category`，审计 detail 带 `code` 与 `category`；验证：集成测试覆盖首次创建返回 201、重复 code 返回 409 且既有凭据 `key_version` 不变
- [ ] 2.2 `rotate` / `disable` / `PATCH` 改为接受 `reference: str`，解析顺序为「先 `code`、再 UUID、都不中 404」，轮换不改 `code` / `name` / `category`；验证：集成测试分别用 code 与 UUID 调用同一端点均成功，且轮换后三个字段与轮换前一致
- [ ] 2.3 新增 `PATCH /secrets/{reference}`（`name`、`category` 均可选）：改 `category` 前调用反查，存在不兼容引用时返回 409 并附引用清单，成功则写 `secret.updated` 审计（detail 含变更前后取值）；验证：集成测试覆盖"空引用可改分类""被 `mcp` 工具引用时改 `llm` 被拒""改名成功且编码不变"
- [ ] 2.4 新增 `SecretService.resolve_for(*, tenant_id, use, secret_id=None, code=None)`：统一做定位、存在性、启用状态与分类匹配校验，保存期抛 `ValidationFailedError`、执行期抛 `ResourceUnavailableError`；`resolve()` 保留为 `use` 必传前的兼容封装；验证：单测覆盖四条失败分支各自的错误类型与字段定位，并断言错误信息不含密文
- [ ] 2.5 新增 `platform/infrastructure/secret_usage.py`（Core `select` 只读 `catalog.model_provider` 与 `catalog.tool_version`，按 `secret_ref_id` 与 `spec -> 'auth' ->> 'secret_ref_id'` 匹配，工具侧带出 `tool_code`、`version_no`、是否最新版本）与 `GET /secrets/{reference}/usages`（`SECRET_MANAGE`）；验证：集成测试断言被 2 个供应商 + 3 个工具版本引用时合计为 5，未被引用时为空清单与 0，且跨租户返回 404
- [ ] 2.6 `platform/api/schemas.py` 与 `routes.py` 同步：`SecretCreateRequest` 改为 `code/name/category/value`（`category` 必填），`SecretResponse` 加 `code/name/category`，新增 `SecretUpdateRequest` 与 `SecretUsageResponse`，`GET /secrets` 支持 `category` 过滤；验证：`pytest tests/integration/test_secret_identity.py -q` 通过，且重新导出的 `backend/openapi.json` 中出现 `/api/v1/secrets/{reference}/usages` 与 `PATCH /api/v1/secrets/{reference}`

## 3. 工具侧引用与分类校验

- [ ] 3.1 在 `catalog/application/tool_service.py` 增加「解析认证引用」步骤（`create`、`create_version`、`probe_mcp` 三处共用）：若 `spec.auth` 带 `secret_code`，调用 `secret_service.resolve_for(use=TOOL, code=...)` 并把解析出的 `secret_ref_id` 与 `secret_code` 一起回填；若只带 `secret_ref_id`，按 id 校验存在性与分类后补上 `secret_code` 副本；验证：新增单测覆盖"编码不存在→字段错误""分类为 llm→拒绝""只带 id 的旧载荷仍可保存并回填 code"
- [ ] 3.2 `catalog/domain/tool.py` 的 `validate_spec()` 放宽 `secret_ref_id` 的强制 UUID 校验：允许只声明 `secret_code`，二者都缺时拒绝；保持 `header` 类型的 `name` 必填；验证：`pytest tests/unit/test_tool_spec_auth.py -q` 覆盖四种组合（只有 code、只有 id、两者都有且一致、都缺）
- [ ] 3.3 `build_auth_headers()` 改用 `resolve_for(use=TOOL, secret_id=...)`，分类不匹配或凭据不可用时在发起请求前抛错；验证：单测断言分类错配时 `httpx.MockTransport` 未被调用，且 MCP 探测路径返回可识别的凭据错误而非 `PROTOCOL_ERROR`
- [ ] 3.4 更新 `docs/tool-contract.md`：写明 `spec.auth` 的 `secret_code` 为写入入口、`secret_ref_id` 为权威引用、`mcp` 分类约束与错误码；验证：文档中示例载荷可直接用于 `POST /tools` 并通过保存

## 4. 模型供应商侧引用与分类校验

- [ ] 4.1 `catalog/application/model_service.py`：`create_provider` / `update_provider` 接受 `secret_code`（`secret_id` 继续可用），通过 `resolve_for(use=MODEL)` 做存在性、启用状态与分类校验，存储仍只写 `secret_ref_id`；验证：集成测试覆盖"编码不存在→400""分类为 mcp→400 且字段定位到凭据""编码与 id 同时给出且冲突→400"
- [ ] 4.2 列表与详情响应补 `secret_code`：在 service 层用一次 `WHERE id IN (...)` 批量解析并填充，避免逐行查询；验证：`tests/integration/test_provider_secret_code.py` 断言 3 个供应商只产生 1 次凭据查询（用 SQL 计数 fixture），且未绑定凭据时 `secret_code` 为 null

## 5. 前端控制台

- [ ] 5.1 `npm run gen:api` 重新生成 `frontend/src/api/schema.d.ts`，在 `api/endpoints.ts` 增加 `getSecret`/`updateSecret`/`getSecretUsages` 与 `SecretCategory` 类型，`createSecret` 入参改为 `code/name/category/value`；验证：`npm run typecheck` 通过，且 `schema.d.ts` 中出现 `secret_usages`
- [ ] 5.2 `views/SecretListView.vue`：新增「编码」「分类」列与分类筛选，新建对话框采集 `code/name/category/value` 并做编码正则前置校验，删除"同名将被轮换"确认改为冲突提示 + 「去轮换」入口，行内新增「引用」抽屉展示反查结果（供应商、工具编码 + 版本号 + 是否最新版本、合计），停用确认文案带上引用合计；验证：`npm run typecheck` 通过；手测新建重复编码时提示冲突且能一键跳到轮换，未分类凭据显示「未分类」标记
- [ ] 5.3 `components/tool/ToolSpecEditor.vue`：`Secret ID` 改为「凭据」，选项 `label` 用 `code`、副标题用 `name`，`value` 绑定 `code`，按 `category` 过滤为 `mcp` 或未分类，校验由 `UUID_PATTERN` 改为编码正则，无 `secret:manage` 时降级为手填编码并同步提示文案；验证：手测选择凭据后保存，`spec.auth` 同时含 `secret_ref_id` 与 `secret_code`；手填不存在的编码时字段报错且不发请求
- [ ] 5.4 `components/model/ProviderForm.vue` 的凭据选项改为「编码 + 显示名」、`value` 绑定 `code`、初值取响应 `secret_code`；`views/ToolDetailView.vue` 的版本对比字段清单加入 `spec.auth.secret_code`；验证：`npm run build` 通过；手测编辑既有供应商时凭据预选正确，工具版本对比能看到编码而非 UUID

## 6. 集成验证

- [ ] 6.1 端到端（MCP）：建 `category=mcp` 凭据 → 建 MCP 工具并探测（`local_mcp_server()`）→ 存首版本 → 授权 → 试调用成功；随后把该凭据 `PATCH` 为 `llm` 应被拒（有引用），停用后试调用返回凭据不可用且未发起远端请求；验证：`pytest tests/integration/test_mcp_secret_flow.py -q` 通过
- [ ] 6.2 端到端（模型）：建 `category=llm` 凭据 → 建供应商 → 供应商探测成功；用同一凭据建 MCP 工具应被分类校验拒绝；验证：`pytest tests/integration/test_provider_secret_flow.py -q` 通过
- [ ] 6.3 兼容性回归：对只有 `secret_ref_id` 的既有 `tool_version` 执行一次调用，断言仍能解析凭据并成功；对旧入参 `provider.secret_id` 提交一次更新，断言仍被接受；验证：`pytest tests/integration -q` 全量通过
- [ ] 6.4 迁移回填核对：在含存量数据的库上执行迁移后，抽查 5 个凭据的 `code` 等于原 `name`、`category` 与引用关系一致（`provider` 引用为 `llm`、仅工具引用为 `mcp`）；验证：执行 `docs/dev-setup.md` 中的迁移命令并留存查询结果

## Workflow follow-up

- 实现完成并通过评审后归档本变更，归档前确认 `add-mcp-server-registry` 的接入点鉴权已改为复用 `resolve_for(use=TOOL)`，未引入第三套凭据规则。
