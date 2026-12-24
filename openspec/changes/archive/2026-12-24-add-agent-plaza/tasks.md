# Tasks

## 1. 数据模型与迁移

- [x] 1.1 在 `contexts/agent/infrastructure/tables.py` 新增 `AgentListing`（`agent_id` 主键、`listed`、`listed_at`、`listed_by`、`updated_at`）与 `AgentListingAccess`（`listing_agent_id`、`subject_type`、`subject_id` 联合主键）模型；验证 `python -c "from agent_platform.contexts.agent.infrastructure import tables"` 导入无错
- [x] 1.2 新增 Alembic 迁移 `0024_agent_listing.py` 创建上述两张表（默认 `listed=false`，外键级联删除）；验证 `alembic upgrade head` 与 `alembic downgrade -1` 均可执行
- [x] 1.3 在 `contexts/agent/domain/enums.py` 新增 `ListingSubjectType`（`USER`/`ROLE`/`DEPARTMENT`）；验证枚举值可导入且与迁移列定义一致

## 2. 上架/下架与可见范围（后端）

- [x] 2.1 新增 `ListingRepository`：按 `agent_id` 读取/写入 listing、按 PROD 指针与可见范围分页查询广场列表、读取/替换 `AgentListingAccess`；验证仓储单测或集成测试覆盖「无配置默认可见」与「有配置按命中过滤」
- [x] 2.2 在 `agent_service` 增加 `list_agent_plaza`（过滤 `deleted_at IS NULL`、`listed=true`、`status NOT IN (INACTIVE, ARCHIVED)`、PROD 指针存在、可见范围命中）与 `set_listing`（上架前校验 PROD 指针存在，缺失返回 409 `AGENT_NOT_PUBLISHED_IN_PROD`）、`set_listing_access`；验证新增集成测试覆盖收录口径的四个场景与上下架不改 `status`/发布记录
- [x] 2.3 路由：`GET /api/v1/plaza/agents`（`agent:read`，分页卡片项含 `prod_version_no`、`prod_released_at`、`listed_at`、`owner_name`）、`POST /api/v1/agents/{id}/listing`、`POST /api/v1/agents/{id}/listing/access`（均 `agent:manage`）；`AgentResponse` 增加 `listing: {listed, listed_at}`；`AgentListQuery` 支持 `listed` 筛选；验证 OpenAPI 重新导出且 `frontend` 的 `gen:api` 能生成类型
- [x] 2.4 编写集成测试 `test_agent_plaza.py`：PROD 已发布且上架才收录、下架/未上架/仅 DEV 发布不收录、`INACTIVE` 不因上架被收录、无 PROD 发布上架被拒、回滚/发布后卡片版本号变化且上架状态不变、仅 `agent:read` 可访问广场接口、配置可见范围对范围外成员隐藏且不影响管理列表与调用；验证 `pytest backend/tests/integration/test_agent_plaza.py` 全绿

## 3. 导航与「Agent 管理」改名（前端）

- [x] 3.1 更新 `frontend/src/App.vue` 的 `navGroups` 与 `activeMenu`：「工作台」组增加 `Agent 广场`（`/plaza`，`agent:read`），原「Agent 列表」label 改为「Agent 管理」（路径仍 `/agents`），新增 `/plaza` 高亮与不冲突图标；验证侧栏全权限时五组数量为 2/6/4/1/3（能力目录含已有 Skill 管理）且 `vue-tsc --noEmit` 通过
- [x] 3.2 在 `frontend/src/router/index.ts` 新增 `plaza` 路由（`/plaza`，`meta.title: 'Agent 广场'`，`permission: 'agent:read'`），并把 `/agents` 的 `meta.title` 改为 `Agent 管理`；验证路由跳转与刷新 `/plaza` 均正确渲染
- [x] 3.3 将 `AgentListView.vue` 的页面标题改为「Agent 管理」，并在操作列增加「上架/下架」按钮与「可见范围」入口；验证 `npm run build` 通过且操作按钮按 `agent:manage` 显隐
- [x] 3.4 统一改文案：`AgentDetailView`/`AgentVersionsView`/`InvocationConsoleView`/`ForbiddenView` 的「返回 Agent 列表」改为「返回 Agent 管理」；验证全局搜索无残留「Agent 列表」菜单文案（规格文件除外）

## 4. 广场页面（前端）

- [x] 4.1 新增 `frontend/src/views/PlazaView.vue`：卡片网格展示 `list_plaza_agents` 结果（名称、简介占位、标签、所属人、PROD 版本号、最近发布时间），空状态给出前往「Agent 管理」上架的提示；验证空列表与非空列表两种状态渲染正常
- [x] 4.2 在 `frontend/src/api/endpoints.ts` 增加 `listPlazaAgents`、`setAgentListing`、`setAgentListingAccess` 封装与对应类型；验证 `npm run typecheck` 通过
- [x] 4.3 卡片点击跳转 `{ path: '/playground', query: { agentId, env: 'PROD' } }`；验证点击卡片打开调试台且 Agent 与 PROD 环境已选中
- [x] 4.4 在 `AgentListView.vue` 旁提供最小可见范围配置入口（按用户/角色/部门勾选并保存），供上架后配置；验证保存后刷新回显一致

## 5. 规格与集成验证

- [x] 5.1 更新 `openspec/specs/console/navigation/spec.md` 的菜单分组要求以匹配本次前端实现的五组入口；验证 `openspec validate add-agent-plaza` 通过
- [ ] 5.2 运行 `pytest backend/tests -k "agent or plaza or navigation"` 与 `npm run build`；验证全部通过且无新增告警（实测 109 passed / 1 failed；唯一失败 `test_snapshot_rows_are_append_only` 的既有只追加保护未拒绝 UPDATE，详见最终报告）
- [ ] 5.3 手工走查：管理员上架一个 PROD 已发布 Agent → 成员在「Agent 广场」看到卡片并进入调试台 → 管理员配置可见范围给另一成员 → 未命中成员不再看到该卡片；验证四个步骤均符合预期（浏览器实测通过跳过人工生成回复；`tasks.md` 原写「进入对话」，见最终报告）
