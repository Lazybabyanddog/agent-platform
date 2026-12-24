# Tasks

## 1. 数据库迁移与共享基础设施

- [x] 1.1 新增 Alembic 迁移 `0023_drop_tenancy_org_rbac.py`：按既有 `tenant_policies` 的表清单逐表 `DROP POLICY tenant_isolation` 再 `DROP COLUMN tenant_id`；删除 `platform.tenant`/`platform.membership`/`platform.resource_grant`；重建 `platform.role`、`platform.user_role`、`platform.api_key`、`platform.secret_ref`、`platform.audit_log` 的租户列与约束；重建 Agent/Prompt/Model/ToolGrant/SkillGrant 等全局唯一约束与去掉租户前缀的索引；新增 `platform.department` 与 `user_account.department_id`；downgrade 抛出不可逆错误。验证：清理后的开发库执行 `alembic upgrade head` 成功，查询 `information_schema.columns` 确认无 `tenant_id` 列且 `platform.department` 存在。
- [x] 1.2 更新所有 `contexts/*/infrastructure/tables.py`：移除 `tenant_id` 列、约束与索引，新增 `Department` 与 `user_account.department_id` 映射，角色编码全局唯一，`ToolGrant`/`SkillGrant` 全局唯一；删除 `shared/base.py` 的 `TenantScopedMixin` 与 `shared/messaging/envelope.py` 的 `EventEnvelope.tenant_id`。验证：导入全部表定义后执行 `alembic check` 无差异，相关模型单元测试通过。
- [x] 1.3 简化数据库会话：`shared/db.py` 的 `session_scope()` 改为无参并删除 `apply_tenant`，将 `shared/rls.py` 移出运行时并仅保留为历史迁移依赖 `alembic/_legacy_rls.py`；所有运行时调用点（auth/api_key/publisher/runner/metrics_aggregation/session_purge/execution routes/platform 服务/bootstrap）统一使用 `session_scope()`，移除 `system_session_scope` 的运行时依赖。验证：`rg "apply_tenant|system_session_scope|shared.rls|app.tenant_id" backend/src` 无残余且模块导入成功。
- [x] 1.4 改造请求上下文与令牌：`ActorContext` 去掉 `tenant_id` 与 `is_admin`；`set_actor` 绑定 `actor_id` 到日志上下文；`shared/logging.py` 的 `CONTEXT_FIELDS` 把 `tenant_id` 改为 `actor_id`；`shared/security.py` 的 `create_access_token` 去掉 `tid`，`decode_access_token` 不再依赖 `tid`。验证：更新并运行 context/logging/security 相关单元测试通过。
- [x] 1.5 改造消息信封与任务载荷：outbox、publisher、worker runner 及任务载荷去掉 `tenant_id`；发布事件与 MCP 调用记录字段符合更新后的规格。验证：messaging/worker runner 相关单元测试通过。

## 2. 平台身份域后端

- [x] 2.1 调整权限点与角色种子：`Permission` 删除 `tenant:*` 与 `grant:manage`，新增 `user:manage`、`department:manage`、`role:manage`、`worker:manage`；`permissions.py` 定义 `ROLE_ADMIN="admin"`、`ROLE_MEMBER="member"`，删除 `ROLE_PLATFORM_ADMIN`；`defaults.py` 的 `PERMISSION_DEFS`/`BUILTIN_ROLES`/`BUILTIN_ROLE_PERMISSIONS` 同步更新，保持 `admin` 自动获得全部权限点。验证：权限/默认值单元测试覆盖新权限清单、内置角色权限集合与新增权限点自动归入 `admin`。
- [x] 2.2 授权判定统一走权限点：`AuthorizationService` 删除 `is_admin` 短路、`require_platform_admin` 与 `require_resource`；`/workers` 改用 `require_permission(Permission.WORKER_MANAGE)`；`insight` 轨迹正文仅按 `INSIGHT_READ_CONTENT` 判定；`session_service.can_delete_session` 的无归属分支改为仅检查 `RUN_DELETE`。验证：授权单元测试覆盖管理员同样受权限点约束、缺少权限点 403 且无副作用、Worker 接口按 `worker:manage` 拒绝与放行。
- [x] 2.3 改造登录与身份接口：`auth_service` 登录去掉 `tenant_code`，`build_actor` 只按 `user_id` 查询用户、角色与权限点；`POST /auth/login` 只收邮箱与密码；移除 `POST /auth/register`；`GET /auth/me` 返回 `actor_id`（不含 `tenant_id`）；禁用用户登录与既有令牌均被拒绝。验证：登录/令牌/禁用用户场景的集成测试通过，且伪造请求体身份字段不生效。
- [x] 2.4 新增用户管理：实现用户列表（支持 `department_id` 过滤）、创建（邮箱冲突返回字段级冲突、默认 `member` 角色）、编辑（显示名/部门/状态）、重置密码、分配角色接口与服务，全部要求 `user:manage` 并写入审计事件；同时移除 `/members*` 路由。验证：接口测试覆盖创建、邮箱冲突、默认角色、分配多角色取权限并集、移除角色、禁用后令牌失效、重置密码，以及审计记录生成。
- [x] 2.5 新增部门管理：实现部门列表、创建、编辑（改名/调整上级并防成环）、删除（存在子部门或成员时拒绝）接口与服务，要求 `department:manage` 并写入审计；`user_account` 归属部门可空且一人一部门；同级名称冲突返回字段级错误。验证：接口测试覆盖子部门创建、同级重名、成环调整被拒、成员调整部门后筛选变化、非空部门删除被拒、不同部门用户可见业务数据一致。
- [x] 2.6 新增角色与权限点管理：实现权限点清单查询、角色 CRUD（编码全局唯一、内置角色不可删且编码不可改、删除角色级联移除用户关联）、角色权限点设置接口与服务，要求 `role:manage` 并写入审计；角色与权限变更在用户下一次请求生效。验证：接口测试覆盖自定义角色创建/冲突/删除级联、内置角色保护、权限点变更下一请求生效、无 `role:manage` 被拒。
- [x] 2.7 API Key 平台化：`api_key` 服务、仓储与路由去掉租户参数，认证仅查 `key_id` 并映射 `scopes` 为权限点；保留一次性明文、掩码查询、过期与禁用；`apikey:manage` 保护管理接口。验证：API Key 创建/查询/禁用/过期/作用域外调用的接口测试通过。
- [x] 2.8 删除 ResourceGrant：移除 `ResourceGrant` 模型、`GrantService`、`/grants` 路由与 schemas、`AuthorizationRepository` 的 grant 方法、`GrantSubjectType`、`require_resource`、`grant:manage` 引用与相关审计/测试；保留 `ToolGrant`/`SkillGrant` 管理逻辑。验证：`rg "ResourceGrant|GrantService|require_resource|/grants|grant:manage" backend/src` 无残余，工具授权测试通过。
- [x] 2.9 改造 bootstrap：移除 `BOOTSTRAP_TENANT_*` 环境变量与租户/成员创建逻辑；幂等写入新权限点、`admin`/`member` 角色及权限绑定，并创建初始管理员账号赋予 `admin` 角色。验证：在重建后的开发库连续执行两次 `python -m agent_platform.bootstrap`，权限点/角色/账号无重复且管理员可登录。

## 3. 其他上下文去租户

- [x] 3.1 改造 catalog：模型供应商与模型编码全局化、模型限流改为平台级、Prompt/工具/Skill/MCP 服务与路由去掉 `tenant_id` 与租户过滤；`ToolGrant`/`SkillGrant` 改为全局授权；审计调用适配新签名。验证：catalog 相关单元/集成测试更新后通过，覆盖全局编码冲突、平台级限流、未授权工具/Skill 被拒。
- [x] 3.2 改造 agent：Agent 逻辑身份、发布、回滚、版本快照与引用校验的仓储/服务/路由去掉 `tenant_id`；发布事件载荷去掉租户字段。验证：agent 相关测试更新后通过，覆盖全局 Agent 编码唯一、引用未授权资源失败关闭、发布事件字段。
- [x] 3.3 改造 execution：调用、运行记录、预览/异步任务、会话与历史、会话清理的仓储/服务/路由去掉租户；Worker 清单接口使用 `worker:manage`；worker runner 与 publisher 适配新会话作用域与无租户载荷。验证：execution 相关测试更新后通过，覆盖运行记录字段、会话归属可见性、Worker 权限判定。
- [x] 3.4 改造 insight：轨迹、模型/工具调用记录、指标聚合与统计分组的仓储/服务/路由去掉 `tenant_id`；轨迹正文查看仅按 `insight:read_content`；概览聚合口径改为全局时间窗口。验证：insight 相关测试更新后通过，覆盖聚合口径、异常与状态分布、正文权限。
- [x] 3.5 改造平台凭据与审计：`SecretRef` 与审计服务/仓储/路由去掉 `tenant_id`；审计查询支持时间/操作类型/操作者/目标资源过滤并要求 `audit:read`；审计事件覆盖用户、部门、角色与用户角色变更，移除授权变更事件。验证：凭据与审计接口测试通过，缺少 `audit:read` 被拒。

## 4. 前端控制台

- [x] 4.1 改造登录与会话：`LoginCard.vue` 去掉租户编码输入；`stores/session.ts` 持久化与 `signIn` 去掉 `tenantId`/`tenant_code`；`api/endpoints.ts` 登录接口适配 `{email, password}`。验证：`cd frontend && npm run typecheck` 通过，登录流程可正常进入控制台。
- [x] 4.2 改造导航与权限控制：`App.vue` 新增「系统管理」分组（用户管理、部门管理、角色管理）；`router/index.ts` 新增 `/system/users`、`/system/departments`、`/system/roles` 路由与 `meta.permission`；`WorkerView.vue` 改按 `perm('worker:manage')` 控制；删除 `utils/roles.ts` 与 `ROLE_PLATFORM_ADMIN` 引用。验证：`npm run typecheck` 通过；无权限用户看不到对应菜单且直接访问被路由拦截。
- [x] 4.3 新增系统管理页面：实现用户管理页（按部门筛选、创建、分配部门与角色、禁用/启用、重置密码）、部门管理页（树形增删改）、角色管理页（角色 CRUD、权限点勾选矩阵、成员分配），并补充对应 API 调用函数。验证：`npm run typecheck` 与 `npm run build` 通过；页面能完成部门树维护、角色权限勾选与用户角色分配。
- [x] 4.4 重新生成 API 类型并清理旧接口调用：删除前端 `tenants`/`members`/`grants` 相关调用后执行 `npm run gen:api` 更新 `src/api/schema.d.ts`。验证：生成成功且 `npm run typecheck` 通过。

## 5. 全量验证与文档

- [x] 5.1 清理残留引用并更新测试：更新所有引用 `tenant` 的后端测试（54 个测试文件），删除租户专属用例，补充部门/角色/用户/权限点/登录相关用例；验证 `rg -n "tenant" backend/src frontend/src` 仅剩无害命名或零残余，`pytest` 全量通过。
- [x] 5.2 更新文档：修订 `README.md` 与 `docs/` 中多租户/RRLS/租户编码/默认租户/`tenant_admin` 说明，补充部门、角色权限管理、权限点清单、登录方式与管理接口清单。验证：文档中的默认测试账号、登录示例与接口路径可直接按说明执行。
- [x] 5.3 集成验收：重建开发库 → `alembic upgrade head` → `python -m agent_platform.bootstrap` → `pytest` → `cd frontend && npm run typecheck && npm run build`；启动前后端后验证管理员登录、创建部门/角色/用户、分配角色、`member` 用户访问受限接口返回 403、`worker:manage` 控制 Worker 页面可见性。

## Workflow follow-up

- 实施前确认与进行中变更 `add-skill-registry`、`add-worker-management` 的先后顺序：前者需去掉 Skill 租户授权与 `tenant_admin` 种子表述，后者的平台管理员校验需求由本变更的 `worker:manage` 需求取代，避免规格归档冲突。
- 验收完成后归档本变更并同步主规格。
