# Design

## Context

动机见 `proposal.md - Why`。影响实现方式的现状约束：

- `catalog` 已把 `MCP` 作为一等接入类型：`ToolCreateRequest.type` 接受 `HTTP | MCP`，`validate_spec()` 按类型分派，执行走 `SdkMcpSession`。
- `domain/tool.py` 的 `validate_mcp_endpoint()` 已把「连到哪里、怎么连」的校验收敛成一处，探测与保存共用；接入点登记应复用它，而不是写第三份规则。
- `application/tool_service.py` 的 `build_auth_headers()` 是探测与执行共用的鉴权解析入口。
- `infrastructure/mcp_client.py` 的 `McpSession.list_tools()` 已存在；`application/mcp_probe_service.py` 已把远端异常收敛为 `McpProbeVerdict`，且只回结论与截断摘要。接入点探活直接复用这个用例。
- `tool_version.spec` 是**自足契约**：发布时原样固化进 Agent 快照（`agent/application/agent_service.py`），执行时 `ToolService.execute()` 只读版本自身的 `spec`。`openspec/specs/catalog/tool-registry/spec.md` 要求「引用旧版本的 Agent 版本仍指向旧契约」。
- 探测历史的既有先例是 `model_probe`：append-only 语义、`repositories.py` 的 `latest_by_provider`、列表用 `ProbeSummary {verdict, created_at}` 展示最近一次结论。
- 控制台侧栏由 `openspec/specs/console/navigation/spec.md` 固定为 7 个入口；工具管理页是单页列表 + 新建弹窗（`frontend/src/views/ToolListView.vue`）。
- 迁移约定：最新 revision 是 `0015_tool_delete`（`add-mcp-onboarding-guide` 为纯文档变更，不推进 revision）；新表通过 `metadata.create_all` + `tenant_policies` + `grant_app_role` 建齐。
- 测试侧已有 `backend/tests/integration/mcp_server.py`（进程内 `streamable_http` server，目前只有一个工具）与 `local_mcp_server()` 工厂。

## Goals / Non-Goals

**Goals:**

- 把「一个 MCP 服务端 + 一套连接配置」登记成可复用锚点，一次导入产出 N 个自足工具版本
- 接入点的存活状态可查、可追溯，不依赖逐个工具试调用
- 执行链路、Agent 快照、版本契约零改动
- 治理动作（授权、风险等级、停用、试调用）全部落在既有落点上

**Non-Goals:**

- 不把接入点做成执行期的连接来源（版本必须保持自足，见 D1）
- 不做定时巡检、不做 OpenAPI/Swagger 导入、不做工具草稿状态、不做 tool-hub 出网代理、不做用户级身份透传
- 不新增侧栏一级入口，不改 `console/navigation` 的菜单集合
- 不提供"接入点改地址后批量更新既有工具版本"的能力（版本不可变，见 Risks）

## Decisions

### D1：接入点是登记锚点，不是执行依赖

导入产生的工具版本仍把 `transport / url / auth / headers / timeout_s + tool_name + schemas` 全部写进 `spec`，接入点只在导入那一刻被读取。

- 备选（否决）：`spec` 只存 `server_id + tool_name`，执行时 join `mcp_server` 取连接配置。好处是改地址只改一处；代价是违反既有「版本不可变」要求——已发布 Agent 的快照会随接入点配置漂移，历史 run 无法复现。把治理属性换成配置便利不划算。
- 代价：接入点改地址后已导入工具不跟着变，用 D8 的漂移提示暴露，而不是偷偷改版本。

### D2：新增两张表 + `tool` 一个可空列

- `catalog.mcp_server`：`tenant_id / code(64) / name(160) / description / transport / url / auth(JSONB) / headers(JSONB) / timeout_s / status(ACTIVE|DISABLED) / deleted_at / created_by`；唯一性用 `(tenant_id, code) where deleted_at is null` 的部分索引，与 `tool` 的墓碑语义一致。
- `catalog.mcp_server_probe`：`tenant_id / server_id / verdict / latency_ms / tool_count / error_summary(200) / created_by / created_at`，只追加。
- `catalog.tool.mcp_server_id`：可空外键 `ondelete=SET NULL`，仅批量导入写入。

不复用 `model_probe`：它的外键指向 `model_provider`，混用会让"一次探测属于谁"靠可空列推断。表形态照抄，语义独立。

### D3：校验与鉴权一律复用既有函数

接入点的 `transport / url / timeout_s / headers / auth` 用 `validate_mcp_endpoint()` 校验，鉴权解析用 `build_auth_headers()`。

- 理由：三份规则必然漂移，表现是「接入点登记能过、工具保存被拒」或「探活 401、调用正常」。
- 因此 `mcp_server` 行上的连接字段与 MCP 工具 spec 的同名字段**结构完全一致**，导入时可直接浅拷贝，不需要字段映射表。

### D4：导入时由服务端重新探测，不采信客户端回传的 Schema

`POST /mcp-servers/{id}/import-tools` 请求体只含 `{ tools: [{ remote_name, code }], risk_level }`；服务端流程为：连远端 `list_tools()`（一次调用）→ 用返回的 `name/description/input_schema` 构造 spec → 落库。

- 否决「前端把探测结果回传」：schema 可被改写，且前端探测与服务端导入之间存在时间窗，回传等于把窗口内的漂移固化进不可变版本。
- 否决「每个工具单独调一次 `list_tools()`」：N 个工具 N 次建连，而平台每次调用新建 session，成本不可接受。
- 远端调用必须在数据库事务之外完成；拿到清单后再进事务写库。

### D5：导入不引入草稿状态

导入直接创建 `status=ACTIVE` + **无** `tool_grant` 的工具。未授权即不可被 Agent 引用、不可调用，这正是 `check_invocable()` 的现有语义。

- 备选（否决）：新增 `DRAFT` 工具状态。要改枚举、所有列表查询、控制台过滤器与可调用性判定，换来的只是"未授权"的另一种表达。
- 结果：导入 → 逐条授权，等于"授权即发布"，治理路径与手工创建一致。

### D6：幂等以 `code` 唯一性为准，冲突跳过不覆盖

- `code` 由 `{prefix}_{normalized(remote_name)}` 生成，`normalized` 保留 `[A-Za-z0-9_.-]`、其余替换为 `-`、整体截断到 64（含前缀），确保满足 `ToolCreateRequest.code` 的既有规则。
- 进事务前一次性查出本租户已存在的 `code` 集合，内存判定"跳过"与原因，再单事务插入剩余条目；并发插入触发唯一冲突时该条记为失败，不影响其他条目。
- 不覆盖已存在工具的版本：版本不可变是刻意属性，覆盖等于改写历史。
- "已导入"标记不新增列：由 `tool.mcp_server_id = server.id` 且其最新版本 `spec.tool_name` 命中远端工具名判定。

### D7：单批上限 50，超过整批拒绝

超限返回字段级错误（`ValidationFailedError.for_field("tools", ...)`），不做"截断前 50 个"的静默降级——使用者会以为全都导入了。

### D8：漂移只提示，不自动修复

接入点详情列出 `mcp_server_id` 指向它的工具，比较工具最新版本的 `spec.url` 与接入点 `url`，不一致时标注"地址漂移"。

- 为什么不在版本创建时强制两边相等：会让"把工具临时指向另一个环境调试"变成不可能，也会在接入点改地址后让所有关联工具无法再出版本。
- 为什么不在导入时把 `server_id` 写进 spec：spec 是调用契约的载体，来源信息属于注册元数据，不属于契约。

### D9：探活结论落 append-only 表，列表取最近一条

沿用 `ProbeSummary` 的呈现形态（结论 + 时间），历史保留在 `mcp_server_probe`，`latest_by_server()` 取最近一条。

- 不在 `mcp_server` 行上写 `last_verdict / last_probed_at`：会产生"行状态 + 历史"两份真相，并且历史一旦需要就再也补不回来。
- `mcp_server_probe` 在迁移里按 append-only 处理（`grant_app_role(append_only_tables=[...])` 收回 update/delete）。

### D10：控制台承载在工具管理页的页签内

`ToolListView.vue` 顶部加「工具 / 接入点」两个页签，"接入点"页签渲染新的列表，详情走 `/mcp-servers/:serverId` 子路由（面包屑只显示文字，符合 `console/navigation` 对二级页的既有要求）。

- 否决「侧栏新增一级入口」：`console/navigation` 把菜单固定为 7 项并规定了分组、图标、权限联动，加一项要改三处要求，收益不匹配。
- 否决「接入点塞进工具列表筛选器」：接入点不是工具，混排会让"风险等级/授权"这类列对它们失去意义。

### D11：新能力的文档落点是兄弟变更交付的规范文档

本变更在 `docs/mcp-tool-onboarding.md`（由 `add-mcp-onboarding-guide` 交付）追加「接入点批量导入」一节，写清导入接口字段、单批上限、结果语义与"导入后必须授权"。

- 不另起一份接入点专文：接入方需要的是"从接入到验收"的一条线，两处文档会立刻分叉。
- 该文件暂不存在时，任务仍按其章节结构追加，不阻塞本变更实现；但归档顺序上建议 `add-mcp-onboarding-guide` 在前。

## Risks / Trade-offs

- [探活与导入让服务端主动连接任意 `http(s)` 地址（SSRF）] → 权限收敛到 `TOOL_MANAGE`；只回结论与截断摘要，不回远端原始响应；超时沿用平台上限。真正的出网收敛留给后续 tool-hub / egress，本期在评审时显式接受。
- [接入点停用不会阻止已导入工具执行] → D1 的直接后果。在接入点详情与文档中明确"接入点只管登记与探活，生效范围由工具的状态与授权决定"，避免误以为停用接入点等于下线工具。
- [接入点改地址后已导入工具仍指向旧地址] → 用 D8 的漂移提示暴露；不做批量改版本，因为会改写已发布 Agent 的行为。
- [批量导入导致工具目录膨胀，抬高每次模型请求的 `tools` 体积] → 单批 50 + 未授权不可用 + 规范文档里的粒度约定。更大的膨胀要靠"按 Agent 选子集"解决，不在本期。
- [导入与远端探测之间的时间窗内远端变更 Schema] → 导入以"服务端现取"为准，窗口压到一次请求内；剩余风险靠出参校验暴露。
- [探活/导入没有审计行，只能从探测记录看出连过哪个地址] → 沿用 `mcp-tool-console` 的已知缺口，本期不新增审计表；"谁在何时导入了哪些工具"应作为独立需求提出。
- [接入点被删除后其关联工具的来源不可访问] → 工具行保留 `mcp_server_id`，界面回退展示"接入点已删除"，不阻断工具执行与版本管理。

## Migration Plan

- `backend/alembic/versions/0016_mcp_server_registry.py`：`metadata.create_all` 建 `mcp_server` 与 `mcp_server_probe`，`alter table catalog.tool add column if not exists mcp_server_id uuid` 并加外键 `ondelete SET NULL`，补 `tenant_policies`，`mcp_server_probe` 走 `append_only_tables`；`downgrade` 按"先删列再删表"顺序。
- 向后兼容：存量工具 `mcp_server_id` 为 NULL，`spec` 不变，执行链路与快照不做任何迁移。
- 上线顺序：先后端（全部为新增端点，不动既有端点契约），再前端；前端未发布时新能力不影响既有页面。
- 回滚：下线前端页签即可；后端新表与新端点无存量依赖，可保留。若必须回滚迁移，先删 `tool.mcp_server_id` 再删两张表。

## Open Questions

- 是否需要"以接入点为模板创建单个工具"的入口（便于调试单个远端工具）。当前批量接口可提交单条，暂不单列入口。
