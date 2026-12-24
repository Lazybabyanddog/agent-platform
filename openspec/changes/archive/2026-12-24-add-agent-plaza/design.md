# Design

## Context

- 发布是**按环境**的：`agent.agent_release`（只追加）+ `agent.agent_release_pointer`（每个 `agent_id + env` 一行）。`AgentResponse.environments` 已按 `DEV/TEST/PROD` 三键返回当前生效的 `{agent_version_id, version_no, release_id, released_at}`，未发布为 `null`。广场收录口径可以直接复用 PROD 键，无需改发布模型。
- `AgentStatus` 是 `DRAFT/ACTIVE/INACTIVE/ARCHIVED`，`INACTIVE` 会阻断所有环境的新调用（`invocation_service._resolve_release`）。这是**运行状态**，不能拿来当广场开关。
- `ResourceGrant` 资源级授权已在 `replace-tenancy-with-org-rbac` 删除；角色/部门/用户模型现为 `platform.role` + `user_role` + `user_account.department_id`，前端 `session.permissions` 只保存权限点、没有 role id，`/auth/me` 返回 `roles: string[]`。
- 现有 `console/navigation` 规格已落后于代码（实际 5 组、`Skill 管理`/`Worker 管理`/`系统管理` 已存在）；本次顺带按代码现状修正该规格，但不改动其未涉及的行为。
- 前端 `AgentListView.vue` 已是服务端分页 + 筛选；`App.vue` 的菜单和面包屑都从单个 `navGroups` 生成。

## Goals / Non-Goals

**Goals:**
- 新增一个独立菜单 `/plaza` 的卡片广场，收录 = 已上架 ∧ PROD 已发布 ∧ 未删除。
- 上架/下架与 `AgentStatus` 正交，不碰发布记录、指针和调用链路。
- 可见范围是可选的轻量配置，默认放开，便于后续完善。
- 让「Agent 列表」更名「Agent 管理」时行为不变、旧路径/旧链接不碎。

**Non-Goals:**
- 不复活通用 `ResourceGrant` 框架；可见范围只服务于广场。
- 不做收藏、排序权重、搜索推荐、审批流。
- 不在本次实现可见范围配置的完整管理 UI；先落数据模型、接口与一个最小配置入口（按用户/角色/部门勾选），管理页面的打磨留给后续。
- 不改 Agent 详情/版本/发布/调试台既有行为。

## Decisions

### D1 上架状态存哪里

新增一张独立表 `agent_listing`（1:1 于 Agent），而不是在 `agent` 表加列，也不复用 `AgentStatus`。

```
agent_listing (schema agent)
  agent_id      UUID PK, FK agent.agent.id ON DELETE CASCADE
  listed        BOOL NOT NULL DEFAULT FALSE   -- 是否上架
  listed_at     TIMESTAMPTZ NULL
  listed_by     UUID NULL
  updated_at    TIMESTAMPTZ NOT NULL
```

- 理由：上架是**展示域**，`agent` 表是**运行域**；独立表避免给每次 `agent` 查询都带一个无关列，也让「下架不触碰运行字段」在结构上显而易见。1:1 表还能用一行记录承载后续扩展（排序权重、广场副标题等）。
- 备选：在 `agent` 加 `listed` 列——改动小，但把展示状态混进运行模型，且未来每加一个广场属性都要改 `agent` 表。
- 备选：复用 `AgentStatus` 加 `LISTED`——否决，会污染状态机且与「停用即阻断调用」冲突。

### D2 可见范围存哪里

新增 `agent_listing_access`（多对多）表：

```
agent_listing_access
  listing_agent_id UUID FK agent_listing.agent_id ON DELETE CASCADE
  subject_type ENUM('USER','ROLE','DEPARTMENT')
  subject_id   UUID
  PK (listing_agent_id, subject_type, subject_id)
```

判定规则：某 Agent 在 `agent_listing_access` 中**没有任何行** → 对所有具备 `agent:read` 的成员可见；**有任何行** → 仅当当前用户命中任一 subject 时可见。命中 `USER` 比 `actor_id`；命中 `DEPARTMENT` 比当前用户 `department_id`；命中 `ROLE` 比当前用户任一角色名的 id（见 D3）。

- 理由：三主体一张表，和现有「角色/部门」模型天然对齐；默认放开符合「后期再按权限配置」的预期，不会让未配置的 Agent 一夜消失。
- 备选：权限点式（每个 Agent 生成一个 `agent:view:<id>` 权限点）——会产生大量权限点、且与角色管理页面耦合过重，否决。
- 备选：复用 `user_role` 直接读当前角色 id——`/auth/me` 与 `session.roles` 只有角色名字符串，前端做 role id 匹配需要额外接口。D3 给出折中。

### D3 角色命中怎么拿 role id

服务端在判定时直接查 `user_role`（按 `user_id`）得到 role id 集合，与 `agent_listing_access` 做一次 SQL `EXISTS`。前端不参与判定，也就不需要暴露 role id 给孩子可见列表。

- 理由：判定在服务端一次 SQL 完成，安全边界不在前端；`session.roles` 仅用于展示。
- 备选：在 `/auth/me` 暴露 role id 给前端做可见性过滤——前端过滤可被绕过，且给权限模型暴露了内部 id，否决。

### D4 广场列表接口形态

新增 `GET /api/v1/plaza/agents`（`agent:read`），返回分页卡片项：

```
PlazaAgentItem {
  id, code, name, description, tags, owner_id, owner_name?
  prod_version_no, prod_released_at, listed_at
}
```

服务端过滤条件统一在一个仓储方法里：`deleted_at IS NULL AND listing.listed AND pointer(env=PROD) EXISTS AND 可见范围命中`，按 `listed_at DESC, updated_at DESC` 排序。当前 `AgentResponse` 也增加 `listing: {listed, listed_at}` 字段，让管理页无需求第二接口就能展示上架状态。

- 理由：把「上架 + PROD 已发布 + 可见范围」压进一次数据库查询，避免前端拉全量再筛，也避免分页总数失真。
- 备选：复用 `/agents?listed=true` + 前端二次过滤可见范围——分页与权限都会出错，否决。

### D5 上下架接口

`POST /api/v1/agents/{id}/listing`（body `{listed: bool}`，`agent:manage`）与 `POST /api/v1/agents/{id}/listing/access`（body `{subjects: [{type, id}]}`）——写操作拆开，上架与改可见范围互不误触。上架时服务端校验 PROD 指针存在，不存在返回 409 `AGENT_NOT_PUBLISHED_IN_PROD`（与现有 `AGENT_NOT_PUBLISHED` 区分语义）。

- 理由：状态位（listed）和配置（access）是两种变更，拆开让审计与幂等都简单；上架校验放在写路径，不放在读路径。
- 备选：`PUT /listing {listed, subjects}` 合并——一次误提交就把可见范围冲掉，否决。

### D6 「Agent 列表」更名为「Agent 管理」与路由

菜单 label 改「Agent 管理」，`router` 路径保持 `/agents`（`meta.title: 'Agent 管理'`），不新增跳转路由，避免旧书签、`router.push('/agents')` 和测试全部要改。页面标题、面包屑、Forbidden/详情页的「返回 Agent 列表」文案统一改为「返回 Agent 管理」。

- 理由：路径是内部实现，用户可见的名称才是需求；保留路径让这次变更不波及认证、重定向与现有测试。
- 备选：新增 `/agent-management` 并给 `/agents` 加 `redirect`——多一层跳转且要改所有内链，收益为零，否决。

### D7 广场卡片交互

点击卡片 → `router.push({ path: '/playground', query: { agentId, env: 'PROD' } })`，复用现有调试台；调试台已有 `agentId + env` 的 URL 同步与发布解析。

- 理由：不新造对话界面；调试台对未发布环境有阻断与前往发布入口，PROD 已发布场景天然可用。
- 备选：广场内嵌聊天面板——范围膨胀且与调试台的会话历史能力重复，否决。

## Risks / Trade-offs

- [PROD 指针被回滚/发布新版本] → 广场卡片版本号随 PROD 指针实时读取，不做缓存；卡片展示永远等于调用会命中的版本。
- [`INACTIVE`/`ARCHIVED` 的 Agent 仍显示在广场] → 广场查询额外排除 `status IN (INACTIVE, ARCHIVED)`；停用不改 listing 状态，恢复启用后重新收录符合预期。
- [可见范围配置错误导致成员看不到 Agent] → 默认放开 + 配置接口返回当前生效 subjects，管理页可回显；下架保留配置，重新上架无需重配。
- [上架校验依赖 PROD 指针存在，指针被清空后上架仍在] → 读路径同时要求 PROD 指针存在，UI 上把「listed 但 PROD 无发布」标为待处理（属于管理页的提示态，不阻断）。
- [导航规格漂移] → 本次按代码现状重写 `console/navigation` 的菜单分组 requirement，并在任务里要求 `openspec validate` 通过。

## Migration Plan

- 新增 Alembic 迁移 `0024_agent_listing.py`：建 `agent.agent_listing` 与 `agent.agent_listing_access`，默认 `listed=false`，历史 Agent 不会自动出现在广场。
- 回滚：删除两表即可；不触碰 `agent`/发布相关表，无数据搬迁。
- 部署后管理员在「Agent 管理」中为需要公开的 Agent 执行上架；未上架的 Agent 广场为空属预期。
