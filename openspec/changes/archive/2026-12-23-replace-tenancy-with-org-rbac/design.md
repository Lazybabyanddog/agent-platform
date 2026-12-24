# Design

## Context

动机见 `proposal.md`。当前实现的相关约束：

- 租户是数据访问的强制维度：`shared/db.py` 的 `session_scope(tenant_id)` 在每个事务内执行 `set_config('app.tenant_id', ...)`，各 schema 的表带 `tenant_id` 并由 `shared/rls.py::tenant_policies` 生成 RLS；`ActorContext` 持有 `tenant_id`，JWT 载荷带 `tid`。
- `AuthorizationService.require_permission` 对 `actor.is_admin`（`roles ∩ {platform_admin, tenant_admin}`）直接放行，`/workers` 用 `require_platform_admin` 按角色判断；`insight` 轨迹正文与 `session_service.can_delete_session` 也引用 `actor.is_admin`。
- 角色/权限表（`role`、`permission`、`role_permission`、`user_role`）已存在且权限点已枚举，但只有引导时期写入的内置角色，无角色/用户管理接口；`membership.department` 是自由文本。
- `ResourceGrant` 表、`GrantService`、`/grants` 路由与 `AuthorizationService.require_resource` 从未被任何业务路由调用；工具级 `ToolGrant` 与 Skill 级 `SkillGrant` 实际生效。
- 测试：`backend/tests` 共 89 个 `test_*.py`，其中 54 个引用 `tenant`；前端 `schema.d.ts` 由 `npm run gen:api` 生成。

## Goals / Non-Goals

**Goals:**

- 单组织数据模型：一个部署一套全局数据，身份体系由用户、部门树、角色、权限点构成。
- 所有业务路由只按权限点判定；用户/部门/角色在控制台可管理。
- 保持既有业务行为（Agent/Prompt/工具/模型/Skill/运行/会话/指标）的语义不变，只去掉租户维度。

**Non-Goals:**

- 不做任何字段级/行级的数据范围控制（部门仅用于归属与筛选，不限制可见数据）。
- 不做多组织 SaaS 化或"组织"概念的重命名保留。
- 不为前端补齐 API Key 与审计管理页面（接口保留/调整但不新建页面）。
- 不实现 `ResourceGrant` 的替代品（确认直接删除）。
- 不处理历史多租户数据合并（仅开发数据，可重建）。

## Decisions

### D1：彻底删除租户维度，不保留"隐式租户"包装

删除租户表、成员表与所有 `tenant_id` 列；`session_scope()` 改为无参，移除 `apply_tenant`、`current_tenant_id`、`app.tenant_id` 注入与所有 RLS 策略，`shared/rls.py` 删除。同时删除 `shared/base.py` 的 `TenantScopedMixin` 与 `shared/messaging/envelope.py` 的 `EventEnvelope.tenant_id`，消息发布/消费（outbox、publisher、worker runner）与任务载荷去掉租户字段。`system_session_scope` 的跨租户查询理由消失，运行时代码统一改用 `session_scope()`，迁移引擎仅由 Alembic 使用。

- 备选：保留租户列并硬编码一个默认租户 → 否决，多一层无意义间接，且无法删除 `tenant_admin`/RLS 复杂度。
- 约束：唯一性约束需从 `(tenant_id, code)` 重建为全局 `(code)`（Agent、Prompt、Model、Role、ToolGrant.tool_id、SkillGrant.skill_id），索引同步去掉租户前缀列；`ToolGrant`/`SkillGrant` 的唯一约束由 `(tenant_id, tool_id)` / `(tenant_id, skill_id)` 改为 `tool_id` / `skill_id`。

### D2：授权只按权限点集合判定

- `ActorContext` 去掉 `tenant_id` 与 `is_admin`；保留 `actor_id`、`actor_type`、`permissions`、`roles`、`display_name`。
- `AuthorizationService.require_permission` 只检查 `permission in actor.permissions`；删除 `require_platform_admin`、`require_resource`（及 `AuthorizationService.session` 参数）；`/workers` 改为 `require_permission(WORKER_MANAGE)`。
- `insight` 轨迹正文判定改为只检查 `insight:read_content`；`session_service.can_delete_session` 对无归属存量会话不再判管理员，具备 `run:delete` 即可（`is_admin` 不存在后的最小改动，且单组织内风险可接受）。
- 权限点调整：删除 `tenant:manage`、`tenant:read`、`grant:manage`；新增 `user:manage`、`department:manage`、`role:manage`、`worker:manage`。角色常量改为 `ROLE_ADMIN = "admin"`、`ROLE_MEMBER = "member"`，删除 `ROLE_PLATFORM_ADMIN`；`BUILTIN_ROLE_PERMISSIONS[admin]` 维持"全部权限枚举值"，使后续新增权限点执行初始化时自动归入 `admin`。

### D3：部门为树形组织归属

- 新表 `platform.department`：`id`、`parent_id`（自引用 `uuid`，可空，`ON DELETE RESTRICT`）、`name`、`sort`、`created_at`、`updated_at`。
- 同级名称唯一：对 `parent_id IS NULL` 与 `parent_id IS NOT NULL` 分别建部分唯一索引（与现有 `role` 表的部分唯一索引写法一致），避免 PostgreSQL 对 NULL 不判等的问题。
- `user_account.department_id` 可空、`ON DELETE SET NULL`，一人最多一个部门；服务层在删除部门前校验存在子部门或成员则拒绝（与数据库外键互为兜底）。
- 不新增任何按部门过滤业务数据的查询分支；管理页仅用于成员筛选。

### D4：角色与用户管理模型及接口

- `role` 去掉 `tenant_id`，`code` 全局唯一，删除两个部分唯一索引；内置角色 `admin`、`member` 的 `builtin=true`，服务层禁止删除与改 `code`。
- `user_role` 去掉 `tenant_id`，唯一约束为 `(user_id, role_id)`；删除角色时级联删 `user_role` 与 `role_permission`。
- 权限生效时机：沿用"每次请求认证时查库重建 `ActorContext`"的设计（`auth_service._build_actor`），因此角色/权限/用户状态变更在下一次请求立即生效，无需重新登录；不引入缓存。
- 新增接口（均挂在 platform 路由，按权限点保护并写入审计）：
  - `POST /auth/login`（`{email, password}`）、`GET /auth/me`；移除 `POST /auth/register`、`/tenants*`、`/members*`、`/grants*`。
  - `GET /users`（支持 `department_id` 过滤）、`POST /users`、`PATCH /users/{id}`（显示名、部门、状态）、`POST /users/{id}/reset-password`、`PUT /users/{id}/roles`；`user:manage`。
  - `GET /departments`（返回树/平铺列表）、`POST /departments`、`PATCH /departments/{id}`（改名、调整上级，需防成环）、`DELETE /departments/{id}`；`department:manage`。
  - `GET /permissions`、`GET /roles`、`POST /roles`、`PATCH /roles/{id}`、`DELETE /roles/{id}`、`PUT /roles/{id}/permissions`；`GET /permissions` 与 `GET /roles` 要求 `role:manage`。
- 创建用户默认赋予 `member` 角色；`PATCH /users/{id}` 状态`DISABLED` 后既有 JWT 因每次请求查用户状态立即失效。

### D5：登录与令牌

- 登录只校验邮箱+密码，错误统一返回未认证；`create_access_token` 去掉 `tid`，载荷仅 `sub`、`typ`、`iat`、`exp`、`jti`；`authenticate_token` 只解析 `sub`；`build_actor(user_id)` 直接查 `user_account`、角色与权限点。
- 旧令牌全部失效（载荷无法再解析出 `tid`），前端 `restore()` 失败会 `signOut()`，无需单独做令牌版本。
- API Key 变为平台级：`api_key` 表去掉 `tenant_id`，认证仍查 `key_id`（改为普通 `session_scope`），`scopes` 仍映射为 `permissions`，`actor_type=API_KEY`，`roles` 为空。

### D6：删除 ResourceGrant，保留 ToolGrant/SkillGrant

- 删除：`platform.resource_grant` 表、`ResourceGrant` 模型、`GrantService`、`GrantSubjectType`、`AuthorizationRepository` 中 `has_grant/create_grant/delete_grant/list_grants`、`AuthorizationService.require_resource`、platform 路由 `/grants` 及对应 schemas、`Permission.GRANT_MANAGE` 与 `PERMISSION_DEFS["grant:manage"]`。
- 保留：`ToolGrant`、`SkillGrant` 及其路由与管理逻辑，只删除 `tenant_id` 相关列、约束与查询条件。

### D7：数据库迁移与开发库策略

- 新增 Alembic 迁移（`0023`）：按 schema 对每张带租户的表先 `DROP POLICY tenant_isolation`、`DISABLE ROW LEVEL SECURITY`，再删除租户相关唯一约束/索引并重建全局唯一约束/索引，最后 `DROP COLUMN tenant_id`；删除 `platform.tenant`、`platform.membership`、`platform.resource_grant`；重建 `platform.role`、`platform.user_role`、`platform.api_key`、`platform.secret_ref`、`platform.audit_log` 等；新增 `platform.department` 与 `user_account.department_id`。
- 迁移视为不可逆（downgrade 抛出明确错误），因为仅存在开发数据：开发环境直接重建数据库（`alembic downgrade base` 或删库后 `alembic upgrade head`）。
- 表模型同步修改：`contexts/*/infrastructure/tables.py` 去掉 `tenant_id` 列与相关约束/索引定义，确保 `Base.metadata` 与迁移一致。

### D8：审计与日志

- `audit_log` 去掉 `tenant_id`；`audit_service.record` 去掉 `tenant_id` 参数；登录失败审计不再需要先查租户。
- 新增审计动作：`user.created`、`user.disabled/enabled`、`user.password_reset`、`user.roles_changed`、`department.created/updated/deleted`、`role.created/updated/deleted`、`role.permissions_changed`；移除 `grant.*` 审计调用。
- 日志上下文 `structlog` 绑定字段由 `tenant_id` 改为 `actor_id`（`shared/context.set_actor` 写入，`None` 时解绑 `actor_id`）；`shared/logging.py` 的 `CONTEXT_FIELDS` 由 `tenant_id` 改为 `actor_id`，结构化字段默认值同步调整。

### D9：前端控制台

- `LoginCard.vue` 去掉租户编码字段与参数；`stores/session.ts` 的 `PersistedSession` 去掉 `tenantId`，`signIn` 只传 `{email,password}`。
- `router/index.ts` 新增 `/system/users`、`/system/departments`、`/system/roles` 路由与 `meta.permission`（`user:manage` / `department:manage` / `role:manage`）；`App.vue` 新增「系统管理」分组；`WorkerView.vue` 改用 `can('worker:manage')`，`utils/roles.ts` 与 `ROLE_PLATFORM_ADMIN` 引用清理。
- 新增视图：`UserManagementView.vue`（按部门筛选、创建、编辑部门/角色、禁用/启用、重置密码）、`DepartmentManagementView.vue`（树形增删改）、`RoleManagementView.vue`（角色 CRUD、权限点勾选、成员分配入口）。
- `api/endpoints.ts` 调整登录/me 与新增用户/部门/角色调用；删除 tenants/members/grants 调用；运行 `npm run gen:api` 重新生成 `schema.d.ts`。

### D10：初始化种子

- `bootstrap.py`：不再接收 `BOOTSTRAP_TENANT_*` 环境变量；`ensure_platform_defaults` 写入更新后的权限点与 `admin`/`member` 角色，并补齐 `admin` 的全部权限点绑定；随后幂等创建初始管理员账号并赋予 `admin` 角色。
- 不自动创建部门：部门可空，由管理员在控制台维护，避免强加一个无业务含义的默认组织。

## Risks / Trade-offs

- [改动面覆盖 54 个后端源文件、380+ 处 `actor.tenant_id` 与 1032 处 `tenant_id`，外加 54 个测试文件] → 按层分步推进（迁移与 `shared` → platform 身份域 → 其他 contexts 仓储/服务/路由 → 前端 → 测试与文档），每层完成后运行单元/集成测试，避免一次性大改难以定位回归。
- [旧前端持久化的 `tenantId` 与旧 JWT 失效] → 新会话存储不再校验/读取 `tenantId`，旧令牌请求 `/auth/me` 返回 401 后自动 `signOut()`，用户重新登录即可。
- [内置 `admin` 自动获得后续新增权限点，无法"限制管理员"] → 这是有意的内置管理员语义；若未来需要受限管理员，应创建自定义角色而非依赖角色短路。
- [`is_admin` 移除后，行为细节变化：无归属存量会话删除、轨迹正文查看、Worker 清单] → 均改为权限点判定：`run:delete`、`insight:read_content`、`worker:manage`；`member` 默认不授予 `insight:read_content` 与 `worker:manage`，轨迹摘要行为不变。
- [与进行中的 `add-skill-registry`（26/27）和 `add-worker-management`（0/21）冲突] → `add-skill-registry` 的 Skill 授权与 `tenant_admin` 种子口径需在其归档前调整或改为全局授权后再实施本变更；`add-worker-management` 的平台管理员校验要求被本变更的 `worker:manage` 需求取代，建议二者不要同时归档；实施前确认这两个变更的处置顺序。
- [RLS 删除迁移顺序错误会失败] → 必须先 `DROP POLICY` 再 `DROP COLUMN`；按 `shared/rls.py` 既有 `tenant_policies` 生成的表清单逐表处理，并在空库上验证 `alembic upgrade head`。
- [全局唯一约束在既有数据上可能冲突] → 数据仅存在于开发库，直接重建即可；不在迁移中做冲突合并。

## Migration Plan

1. 新建 Alembic 迁移并验证空库 `alembic upgrade head` 成功；同步更新所有表定义。
2. 后端按层改造并更新/删除租户相关测试，新增部门/角色/用户/权限点授权测试。
3. 前端改造登录、会话存储、路由菜单与新增三个管理页，重新生成 API 类型。
4. 开发库重建后执行 `bootstrap`，用管理员登录验证登录、部门、角色、用户管理与各业务页面权限判定。
5. 回滚策略：本变更为不可逆结构变更且只有开发数据，回滚通过重建数据库并切回上一提交完成。
