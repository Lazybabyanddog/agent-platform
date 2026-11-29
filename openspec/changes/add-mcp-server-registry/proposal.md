# Proposal

## Why

业务域以 MCP 方式接入后，工具仍然只能一条一条手工登记：`POST /tools/probe-mcp` 能取回远端清单，但不落库、不建工具，每个工具都要重复「探测 → 抄 Schema → 填地址 → 填鉴权 → 存版本 → 授权」。一个域 5~15 个工具，就是 5~15 轮同样的搬运。

工具一多，问题从"麻烦"变成"不可控"：同一个 MCP 服务端的地址与凭据被复制进 N 个不可变版本；接入点是否还活着只能靠逐个工具试调用；哪些工具来自同一个服务端也无从查询。中台要"统一管理"，先得把**接入点**变成一等公民。

权限与治理骨架（`tool_grant`、`risk_level`、不可变版本、试调用、调用轨迹）已经齐备，缺的只是把"一批工具同源"这件事表达出来的登记层与批量入口。

## What Changes

- 新增 MCP 接入点（`mcp_server`）：登记一个服务端的传输方式、地址、鉴权与超时，租户内按 `code` 唯一，删除为墓碑（`code` 可复用）。
- 新增接入点手动探活：复用既有 `list_tools()` 探测能力，把结论（`verdict`、耗时、工具数、截断摘要）落为 append-only 记录，列表展示最近一次结论；探活不创建工具、不改接入点状态。
- 新增批量导入：以接入点为锚点，服务端在导入时向远端**重新**取清单并批量创建工具与首版本，逐条回报「已创建 / 已跳过 / 失败」及原因；单批上限 50，超限整批拒绝。
- 工具增加来源接入点关联（`tool.mcp_server_id`，可空）：仅批量导入写入，用于接入点详情展示关联工具与地址漂移提示（只提示，不改版本）。
- 控制台在「工具管理」页内新增「接入点」页签与导入向导，不新增侧栏入口。
- 在 `docs/mcp-tool-onboarding.md`（由 `add-mcp-onboarding-guide` 交付）追加「接入点批量导入」一节。

不引入：工具草稿状态、定时巡检、OpenAPI/Swagger 导入、tool-hub 出网代理、用户级身份透传。

## Capabilities

### New Capabilities

- `catalog/mcp-server-registry`: MCP 接入点的登记、探活、批量导入工具，以及接入点与导入工具之间的关联和漂移可见性。

### Modified Capabilities

- `console/tool-management`: 在工具管理页内增加接入点页签（列表、新建、探活）与批量导入向导，并让导入后尚未授权的工具可被识别与授权。

## Impact

- 后端：`contexts/catalog` 新增 `domain/mcp_server.py`、`application/mcp_server_service.py`；改动 `infrastructure/tables.py`（新增 `mcp_server`、`mcp_server_probe`，`tool` 增列 `mcp_server_id`）、`infrastructure/repositories.py`、`api/routes.py`（`/mcp-servers*`）、`api/schemas.py`；新增 `alembic/versions/0016_*.py`。
- 前端：`views/ToolListView.vue` 增加页签承载；新增 `views/McpServerDetailView.vue`、`components/tool/McpServerForm.vue`、`components/tool/McpImportWizard.vue`；`api/endpoints.ts` 与 `npm run gen:api` 产物。
- 不改动：`tool_version.spec` 契约、工具执行链路、Agent 快照、既有 `POST /tools/probe-mcp`。
- 数据迁移：新增两张表并给 `tool` 加一个可空列；存量工具 `mcp_server_id` 为 NULL，行为不变。
- 依赖 `add-mcp-onboarding-guide`：本变更会在其交付的文档追加一节，建议该变更先归档。
