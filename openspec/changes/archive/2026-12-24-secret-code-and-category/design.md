# Design

## Context

动机见 `proposal.md`。影响方案的现状约束有六条：

1. `secret_ref` 只有 `id / tenant_id / name / backend / ciphertext / key_version / status`，唯一约束是 `(tenant_id, name)`（`platform/infrastructure/tables.py:197-211`），而 `name` 已被正则限成 `[A-Za-z0-9_.-]{1,120}`（`platform/api/schemas.py:118`）——它其实已经是编码形状，只是同时被当作显示名。
2. `SecretService.create` 用 `by_name` 命中即原地轮换（`secret_service.py:33-48`），前端还专门做了"同名将被轮换"的二次确认（`SecretListView.vue:58-101`）。唯一校验与这个语义互斥。
3. `SecretService.resolve(tenant_id, secret_id)` 只认 UUID，被四个入口调用：`model_service.create`（`:134`）、`model_service.update`（`:184`）、`invocation_service` 模型装配（`:543`）、`tool_service.build_auth_headers`（`:133-142`，探测与执行共用）。
4. 工具侧保存只校验 `secret_ref_id` 是 UUID 格式（`catalog/domain/tool.py:135-149`），不校验存在性；模型供应商侧反而调了 `resolve`。两者不一致。
5. `tool_version.spec` 是不可变契约，会被原样固化进 Agent 快照（`agent/application/agent_service.py:911-918`），而 Agent 快照自己就采用 `tool_id + tool_code + tool_version_id` 三元并存的做法——**id 用于解析、code 用于人读**，这是本项目已有的先例。
6. 迁移是顺序编号脚本，当前 head 是 `0015_tool_delete`；`add-mcp-server-registry` / `add-mcp-tool-onboarding` 两个在途变更都计划占用 `0016`。

## Goals / Non-Goals

**Goals:**

- 凭据拥有稳定的机器标识（`code`）与人读标识（`name`）、以及用途分类（`llm` / `mcp`）。
- 引用侧以编码为入口，管理侧不再需要人抄 UUID；编码错误在保存期就暴露。
- 分类参与校验而非仅做标签：错配在保存、探测、执行三处都被拦。
- 停用/改分类前能看见影响面。

**Non-Goals:**

- 不做 OAuth、动态客户端注册、多值凭证字段。
- 不拆凭据的域级权限（`tool:manage` 仍不能创建凭据）。
- 不修改任何已发布工具版本的契约内容，也不回写历史版本。
- 不改 `SecretView.masked` 的恒显 `********` 语义。

## Decisions

### D1：`code` 与 `name` 拆成两个字段，而不是复用 `name`

`code` 为 `String(64)`、`[A-Za-z0-9_.-]`、`(tenant_id, code)` 唯一、创建后不可改；`name` 放宽为任意文本（≤120，允许中文）并可改；`category` 为可空枚举 `SecretCategory.LLM | MCP`。

- 备选（否决）：把现有 `name` 直接当编码。看似零迁移，但凭证名从此不能写「生产-商汤-主 Key」，也不能改，等于用一次迁移的代价换永久的产品缺陷。
- 迁移成本比看上去低：现有 `name` 已被正则限制为 ASCII 编码字符集，`UPDATE ... SET code = name` 不会产生清洗工作。

### D2：编码唯一校验取代"同名即轮换"

`POST /secrets` 改为按 `code` 查重，命中即 `ConflictError`（409）；轮换只走 `POST /secrets/{reference}/rotate`。

- 保留"同名轮换"就没有唯一校验；两者只能选一个，而用户要的是唯一校验。
- 代价是前端必须同批发布（旧前端把重名当默认轮换，会突然收到 409）。这是内部平台、发布可控，接受；不引入兼容开关，避免出现两套语义。

### D3：路径参数 `{reference}` 接受编码或 UUID

`rotate` / `disable` / `PATCH` / `usages` 统一收 `str` 路径参数，解析顺序是「先按 `code`，未命中再尝试 UUID」，都不中则 404。

- 备选（否决）：新增 `/secrets/by-code/{code}/rotate` 之类的旁路端点。会立刻分裂出两套路由与两套前端封装。
- 备选（否决）：只支持 UUID，让前端先查列表换 id。等于把"抄 UUID"的痛点留在 API 层。
- UUID 兜底保证既有前端与脚本不用改。

### D4：分类是约束，校验点收敛到解析入口

新增 `SecretService.resolve_for(*, tenant_id, use: SecretUse, secret_id=None, code=None)`：

1. 定位凭据（id 或 code）；
2. 不存在 / 非本租户 → `ValidationFailedError`（保存期）或 `ResourceUnavailableError`（执行期）；
3. 已停用 → 不可用；
4. `category` 非空且不等于 `use` 对应取值 → 分类不匹配错误，错误信息带上编码与目标域。

`use` 到 `category` 的映射：`SecretUse.MODEL → llm`、`SecretUse.TOOL → mcp`。空分类放行（历史数据），但在视图里标记未分类。

- 参数化 `use` 而不是写两个函数，避免模型与工具的规则再次漂移（与 `mcp-server-registry` 的 D3「校验复用同一处」同理）。
- 保存期用 `ValidationFailedError`（400 + 字段定位），执行期用 `ResourceUnavailableError`（fail-closed，不发外部请求）。同一个校验，两种错误语义。
- `resolve` 保留为 `resolve_for` 的薄封装，四个既有调用点逐步换成显式 `use`，行为不变。

### D5：引用处「id 权威 + code 副本」

- 工具：`spec.auth` 接受 `secret_code` 作为写入入口；服务层在 `validate_spec` 之前把它解析成 `secret_ref_id`，并在同一对象里回填 `secret_code` 副本。解析后 `secret_ref_id` 为权威引用，`secret_code` 仅用于人读、审计与版本对比展示。
- 供应商：**不新增列**。请求体接受 `secret_code`（`secret_id` 继续可用），存储仍只有 `secret_ref_id`；响应里的 `secret_code` 由 service 批量解析填充（模型配置页本来就加载了全部凭据，一次 `WHERE id IN (...)` 足够）。

- 为什么不把 `secret_code` 当权威：无编码的历史工具版本已存在于 `tool_version.spec`，只认编码就要双读分支；而编码若将来获准改名，历史版本会漂移。
- 为什么工具侧仍要存副本：`tool_version.spec` 会被固化进 Agent 快照、被版本对比与审计直接读取，自足契约里全是 UUID 时人无法阅读。这与 `agent_service` 快照里 `tool_id + tool_code` 并存的做法一致。
- 为什么供应商不存副本：它是活配置、不进入不可变快照，读时一次批量解析即可，不值得为此加一列。

### D6：反查查询放在 `platform`，只读 `catalog` 表

新增 `platform/infrastructure/secret_usage.py`，用 Core `select()` 读 `catalog.model_provider` 与 `catalog.tool_version`：

- 供应商：`WHERE tenant_id = :t AND secret_ref_id = :id`
- 工具版本：`WHERE tenant_id = :t AND (spec -> 'auth' ->> 'secret_ref_id') = :id_text`

`catalog.tables` 不 import `platform.tables`，所以 `platform → catalog` 的表级引用不构成循环；但目录方向仍是 catalog 依赖 platform 的应用服务，为避免倒置成双向应用依赖，该模块只做只读表访问，不调用 catalog 的 service。

- 备选（否决）：在 `catalog` 加 `list_by_secret_ref()` 再由 platform 调用。会把"凭证视角的反查"塞进工具仓储，且接入点（`mcp_server.auth`）落地后还得再改一处。
- 备选（否决）：给 `secret_ref_id` 建反向索引。当前量级（单租户工具数十、版本数百）不值得为一次运维查询加索引；真慢了再加表达式索引，属于可延后决策。

### D7：迁移与回填

`alembic/versions/00NN_secret_code_category.py`（编号在 apply 时按当前 head 顺延，避开在途变更占用的 `0016`）：

1. `add column code varchar(64)`、`add column category varchar(16)`，均先 nullable；
2. `update platform.secret_ref set code = name where code is null`；
3. 按引用反推分类：被 `catalog.model_provider.secret_ref_id` 引用的置 `llm`；被 `catalog.tool_version.spec` 引用的置 `mcp`；两域都引用的保持 NULL；
4. `alter column code set not null`，建 `uq_secret_ref_tenant_code`；`category` 保持 nullable。

`downgrade` 只删两列与索引，不动密文。

- 为什么 `code` 回填后必须 NOT NULL：编码是引用入口，空值会让解析路径出现第三个分支。
- 为什么 `category` 允许 NULL：回填只能覆盖"当前仍被引用"的凭据；引用已全部删除的历史凭据无从判断，硬塞一个值会制造错误信息。

### D8：前端契约变化

- `ToolSpecEditor.vue`：`Secret ID` 改为「凭据」，`el-option` 的 `label` 用 `code`（副标题放 `name`），`value` 绑定 `code`；校验从 `UUID_PATTERN` 改为编码正则；下拉按 `category === 'mcp' || category === null` 过滤；无 `secret:manage` 时降级为手填**编码**（当前是手填 UUID），提示文案同步。
- `ProviderForm.vue`：选项 `label` 为 `code`、`value` 为 `code`，提交 `secret_code`；表单初值用响应里的 `secret_code`，回退到 `secret_ref_id`。
- `SecretListView.vue`：新增「编码」「分类」列与分类筛选；新建对话框采集 `code / name / category / value`，重名走 409 错误提示并给「去轮换」入口（替换现在的 `nameConflict` 二次确认）；行内加「引用」抽屉。
- `ToolDetailView.vue`：版本对比字段清单加 `spec.auth.secret_code`，保留 `secret_ref_id`。

### D9：与在途 MCP 接入点变更的接口

`add-mcp-server-registry` 计划让 `catalog.mcp_server.auth` 与工具 `spec.auth` 结构完全一致，并复用 `build_auth_headers()`。该变更落地时必须同时走 `resolve_for(use=TOOL)`，不要在接入点服务里写第三份凭据规则；本变更不实现 `mcp_server`，但在 `build_auth_headers` 内改分类校验后，接入点只要复用它就自动获得约束。

## Risks / Trade-offs

- [旧前端把重名当轮换，后端改 409 后会突然失败] → 前后端同批发布；新建对话框在本地已能查重，冲突时直接引导到轮换，不让用户撞 409 才反应。
- [`code` 不可改，写错只能重建凭据再逐个改引用] → `PATCH` 允许改 `name` 作为补偿；反查接口让"改引用"这件事有清单可依。
- [反查用 JSONB 表达式匹配，全表扫 `tool_version`] → 单租户版本数量在千级以内可接受；设计上把查询封装在一个模块里，需要时只在那里加表达式索引。
- [`category` 允许 NULL，等于给了一条放行通道] → 仅限历史数据；新建必填，UI 对未分类项给标记，`PATCH` 支持补分类。
- [回填分类依赖"当前引用"，撤销过引用的凭据会留空] → 接受；这类凭据大概率已废弃，人工补分类成本低于错误分类的代价。
- [工具契约里同时存 `secret_ref_id` 与 `secret_code`，出现不一致的可能] → 保存入口只接受 `secret_code` 并由服务端回填两者；不一致时以 `secret_ref_id` 为准，且保存期不允许客户端直接指定二者组合。
- [迁移编号与在途变更冲突] → apply 时先看 head，顺延编号；两个在途变更若先落地，本变更编号后移。

## Migration Plan

1. 后端：迁移 + 表/仓储/服务/路由/校验改造；此时旧前端仍可用（`secret_id` 兼容、UUID 路径兼容），只有"重名新建"会变成 409。
2. 迁移执行顺序：`run upgrade` → 校验 `code` 无空值、`uq_secret_ref_tenant_code` 存在 → 抽样对比回填分类与引用关系。
3. 前端：与后端同批发布（修正选择器、新建对话框、引用抽屉）。
4. 回滚：保留 `code` / `category` 两列不影响旧代码读取（旧代码 SELECT 显式列）；如需回退仅回退应用版本，不回滚迁移，避免密文相关操作反复。
5. 上线后核对：任选一个 `mcp` 凭据，用工具探测走通一次；任选一个模型供应商，确认其 `secret_code` 与页面显示一致。
