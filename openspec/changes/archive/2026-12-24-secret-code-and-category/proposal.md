# Proposal

## Why

凭据现在只有一个 `name`，同时兼任"机器标识"和"人看的名字"：它被正则限成 `[A-Za-z0-9_.-]`，所以凭证名写不了「生产-商汤-主 Key」这种给人看的描述；而引用侧暴露的是 UUID——没有 `secret:manage` 的账号只能手抄 UUID（`ToolSpecEditor.vue:782-788`），版本对比与审计里也全是 UUID。

更麻烦的是没有分类：模型密钥与 MCP 工具的密钥混在同一个下拉里，把一个 `sk-...` 模型 Key 配给第三方 MCP 服务端，平台不会拦，密钥就发出去了。停用或轮换一个凭据时，影响面只能靠人记——代码里没有任何反查。

## What Changes

- **凭据拆出编码与显示名**：`platform.secret_ref` 新增 `code`（1~64 位，`[A-Za-z0-9_.-]`，租户内唯一，创建后不可改）与 `category`（`llm` | `mcp`，可空表示历史未分类）；`name` 降级为显示名，允许中文、允许修改。
- **BREAKING：新建不再"同名即轮换"**：`POST /secrets` 改为 `code` 唯一校验，冲突返回 409；轮换只走 `POST /secrets/{ref}/rotate`。原前端依赖"同名自动轮换"的便捷语义，需要在界面上改成"冲突提示 → 引导轮换"。
- **凭据定位改用编码**：`rotate`、`disable`、`usages`、`PATCH` 的路径参数接受 `code` 或 UUID（先按 `code` 解析，未命中再按 UUID），管理页面不再需要让人抄 UUID。
- **分类参与约束而非仅做标签**：`llm` 分类的凭据只能被模型供应商引用，`mcp` 分类只能被工具（含 MCP 接入点）引用；保存、探测与执行三处都校验，分类不匹配拒绝并指明字段。
- **凭证引用反查**：新增 `GET /secrets/{ref}/usages`，返回引用该凭据的模型供应商、工具版本（含工具编码、版本号、是否最新版本）与合计；停用前的确认文案与 `PATCH category` 的可行性判断都基于它。
- **工具与供应商以编码引用**：工具 `spec.auth` 与供应商请求体接受 `secret_code`，保存时由后端解析成 `secret_ref_id` 并回填 `secret_code` 副本（`secret_ref_id` 仍是权威引用，旧的只带 `secret_ref_id` 的请求继续可用）；顺带补上工具侧缺失的"凭据存在且可用"校验。
- **控制台**：凭据页新增「编码 / 分类」列与分类筛选、新建对话框采集编码与分类、行内「引用」抽屉展示反查结果；工具与供应商的凭据选择器只展示编码与显示名，不再暴露 UUID。

## Capabilities

### New Capabilities

（无：本变更只改既有能力的行为，不引入新能力边界。）

### Modified Capabilities

- `platform/audit-and-secrets`：凭据的身份从单一 `name` 变为 `code` + `name` + `category`；新增编码唯一性、分类约束与引用反查要求；"凭据轮换与失效"中"同名新建视为轮换"的语义被唯一校验取代。
- `catalog/tool-registry`：工具认证配置的凭据引用由 UUID 改为编码（`secret_code` 为写入入口，`secret_ref_id` 为权威副本），并新增保存期存在性/分类校验与执行期分类不匹配的失败关闭。
- `catalog/model-registry`：供应商的凭据引用同样改为编码入口，并新增分类必须为 `llm` 的校验。

## Impact

- **数据库**：`platform.secret_ref` 加两列（`code` 唯一索引、`category`），一次迁移；存量回填 `code = name`、按现有引用反推 `category`。
- **后端**：`platform/application/secret_service.py`、`platform/api/{schemas,routes}.py`、`platform/infrastructure/{tables,repositories}.py` 新增反查仓储；`catalog/application/{tool_service,model_service}.py`、`catalog/domain/tool.py` 接入编码解析与分类校验；`execution/application/invocation_service.py` 与 `tool_service.build_auth_headers` 的分类 fail-closed。
- **前端**：`views/SecretListView.vue`（列、筛选、新建/编辑、引用抽屉）、`components/tool/ToolSpecEditor.vue`（选择器与校验）、`components/model/ProviderForm.vue`、`views/ToolDetailView.vue`（版本对比字段）、`api/{endpoints.ts,schema.d.ts}`（重新生成）。
- **接口兼容**：`POST /secrets` 的重名语义是**行为破坏**；`secret_ref_id` 仍被接受，响应新增 `code`/`category` 字段为增量。前端需与后端同批发布，否则旧前端把"同名轮换"当默认行为会收到 409。
- **与其他在途变更的关系**：`add-mcp-server-registry` 计划的 `catalog.mcp_server.auth` 与本变更共用同一套鉴权结构，其落地时应调用本变更引入的解析入口（按 `code` 解析 + `mcp` 分类校验），不要在接入点服务里另写一套。迁移编号以 apply 时的当前 head 为准顺延。
- **不做**：OAuth / 动态客户端注册；凭据按域拆分权限（`tool:manage` 仍不能创建凭据）；`spec.headers` 明文写密钥的治理；分类变更的历史版本重写。
