# Proposal

## Why

平台已经能把 Agent 发布到 PROD，但没有任何地方让内部同事「发现并使用」这些 Agent：现有 `/agents` 是面向定义者的管理列表（草稿/停用/归档/编码/标签/版本全混在一起），普通成员既看不出哪些能直接用，也没有卡片式的入口。

同时「发布到环境」是运行时概念，而「要不要让大家在广场看到它」是展示与授权概念，两者不应互相绑定——需要单独的上架维度。

## What Changes

- 新增**侧栏菜单「Agent 广场」**（`/plaza`，`agent:read` 可见）与卡片列表页，仅展示该 Agent 当前 **PROD 已发布** 且 **已上架** 的条目。
- 新增**上架/下架**状态（独立于 `AgentStatus` 的运行状态）：上架是「进入广场并允许后台配置可见范围」的前置条件，不改变运行语义、不改发布指针，不发发布事件。
- 新增「按账号配置可见范围」的数据模型与接口：广场查询按可见范围过滤，未配置时默认对全部登录成员可见；提供按用户/角色/部门配置的最小可用入口，供后续完善。
- 现有「Agent 列表」更名为「**Agent 管理**」，职责收敛为定义、修改、发布、上下架与可见范围配置；旧 `/agents` 路径保留（跳转或等价路由）。
- 上架/下架操作落在 Agent 管理侧，卡片附加版本、负责人、标签、最后更新时间。
- 广场卡片点击进入该 Agent 的对话（调试台按 `agentId + PROD` 打开）。

### Out of scope

- 不对广场做独立于 Agent 的「上下架审批流」、也不做广场排名/推荐/收藏。
- 不改运行时的发布语义、调用鉴权（`INACTIVE` 仍然阻断调用，与上架无关）。
- 不实现「资源级授权」通用框架（`ResourceGrant` 已在 `replace-tenancy-with-org-rbac` 删除），仅保留广场可见范围所需的轻量配置。

## Capabilities

### New Capabilities

- `agent/agent-plaza`: Agent 广场的收录、上下架状态、卡片展示与按账号可见范围配置。

### Modified Capabilities

- `agent/agent-release`: 上架/下架不改变发布指针与发布记录；上架以 PROD 当前发布为前提，发布/回滚/停用对广场可见性的影响。
- `console/navigation`: 侧栏新增「Agent 广场」入口，原「Agent 列表」更名为「Agent 管理」，分组与顺序更新。

## Impact

- **后端**：`contexts/agent` 新增 `AgentListing`（上架/下架 + 可见范围）模型、仓储、服务与路由；`AgentResponse` 增加 `listing` 字段（或同等字段）；`/agents` 列表支持 `listed` 筛选；新增 `/plaza/agents` 公开给 `agent:read` 的查询；新增上下架与可见范围配置接口。Alembic 新增一张表/列。
- **前端**：新增 `PlazaView.vue` 与路由 `/plaza`；`AgentListView.vue` 标题与操作列改为「Agent 管理」并增加上架/下架与可见配置入口；`App.vue` 菜单项与图标、高亮、面包屑调整；`endpoints.ts` 与 `schema.d.ts` 重新生成。
- **规格**：新增 `agent/agent-plaza`，更新 `agent/agent-release` 与 `console/navigation`。
- **测试**：新增广场列表/上下架/可见范围的集成测试；调整导航与 Agent 列表相关断言。
