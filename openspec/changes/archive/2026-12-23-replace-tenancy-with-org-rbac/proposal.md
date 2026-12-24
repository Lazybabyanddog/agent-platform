# Proposal

## Why

平台实际是以单组织内部使用的形态部署的，所有业务数据共享同一空间，但当前身份体系仍以多租户为顶层边界：登录必须先填租户编码、每张业务表都带 `tenant_id` 并用 PostgreSQL RLS 兜底、权限模型围绕 `tenant_admin` 展开、API Key 与审计按租户隔离。这些机制在单组织场景下只增加摩擦（多一个登录字段、多一轮跨租户查询、权限点被租户概念占位），并没有带来实际价值；同时真正的组织治理能力又是缺失的——部门只是 `membership.department` 的一段自由文本，角色与权限点虽然已建表但没有任何管理接口与页面，成员只能靠引导脚本写入。

因此本变更去掉租户体系，改为「部门（组织归属）+ 角色 + 权限点」的内部治理模型，并顺手清理掉从未接入路由的 `ResourceGrant` 资源级授权（用户已确认直接删除）。

## What Changes

- **BREAKING** 移除租户概念：删除 `platform.tenant`、`platform.membership` 表及所有表上的 `tenant_id` 列，删除 PostgreSQL RLS 策略与 `app.tenant_id` 事务上下文注入，删除 `shared/rls.py` 与 `current_tenant_id()`。
- **BREAKING** 登录与身份变更：`POST /auth/login` 去掉 `tenant_code` 字段（仅邮箱+密码）；JWT 去掉 `tid`；`ActorContext` 去掉 `tenant_id`；关闭公开的 `POST /auth/register`，改由管理员在控制台创建用户。
- 新增**部门（树形）**：`platform.department`，支持 `parent_id` 上下级；用户归属一个部门（可空、可调整），部门仅用于组织归属、分组展示与按部门筛选，不做任何数据可见性隔离。
- 完善**角色与权限点管理**：内置 `admin`（全权限）与 `member`（只读+调用）两个角色；支持自定义角色的创建、编辑、删除（内置角色不可删除）、角色绑定权限点、用户分配角色；新增 `user:manage`、`department:manage`、`role:manage`、`worker:manage` 权限点，删除 `tenant:manage`、`tenant:read`。
- 授权判定统一走权限点：移除 `AuthorizationService` 对 `is_admin` 的短路放行与 `require_platform_admin`，`/workers` 等入口改用权限点。
- 新增控制台「系统管理」页面：用户管理（列表、按部门筛选、创建、分配部门与角色、禁用、重置密码）、部门管理（树形增删改）、角色管理（角色 CRUD、权限点勾选、成员分配）。
- **BREAKING** 删除 `ResourceGrant` 资源级授权：删除 `platform.resource_grant` 表、`GrantService`、`/grants` 路由、`AuthorizationService.require_resource` 及相关仓储/枚举；工具级的 `ToolGrant` 保留并去掉租户维度。
- **BREAKING** API Key 改为平台级：去掉 `tenant_id`，`scopes` 语义不变（即权限点集合），由 `apikey:manage` 管理。
- 审计、凭据、业务数据（Agent/Prompt/工具/模型/Skill/运行/会话/指标等）去掉租户列与租户过滤；审计新增用户、部门、角色变更事件。
- `bootstrap` 重建种子：不再创建租户与成员关系，改为初始化权限点、内置角色（`admin` / `member`）、初始管理员账号，可选预置默认部门。
- 更新 README、接口文档与受影响的规格文档。

## Capabilities

### New Capabilities

- `identity/org-access`: 单组织下的身份与访问治理——管理员创建用户、部门树管理、角色与权限点管理、用户角色分配、邮箱密码登录与可信身份、平台级 API Key 凭据、基于权限点的统一授权判定。

### Modified Capabilities

- `identity/tenant-access`: 全部租户相关需求移除（租户生命周期、成员归属与角色、可信身份与租户上下文、API Key 凭据、操作权限与资源授权联合判定、租户数据隔离），由 `identity/org-access` 承接替代。
- `agent/agent-release`: Agent 编码唯一性从租户内改为全局；去租户后引用不可用判定改为工具未授权；发布事件载荷去掉租户标识。
- `catalog/model-registry`: 供应商与模型编码改为全局归属与全局唯一；限流从租户级改为平台级。
- `catalog/tool-registry`: 工具授权从"授权给指定租户"改为全局启用/授权；MCP 前置校验与调用记录去掉租户字段与租户授权措辞。
- `console/navigation`: 侧栏新增「系统管理」分组（用户管理、部门管理、角色管理），并保持原有的按权限过滤与图标规则。
- `console/prompt-management`: Prompt 列表与编码冲突从"本租户"改为全局范围。
- `console/run-management`: 运行任务列表去掉租户范围限定。
- `execution/agent-invocation`: 工具调用二次授权改为按当前用户与角色配置判定；运行记录去掉租户字段。
- `execution/agent-session`: 正文留存相关表述去掉租户级开关口径。
- `execution/session-history`: 会话列表与回放可见性去掉租户范围；"同租户成员"改为其他用户/全局范围。
- `execution/worker-runtime`: 任务载荷不再携带租户标识；Worker 清单访问边界由平台管理员角色改为 `worker:manage` 权限点（与原 `add-worker-management` 变更的边界对齐说明）。
- `insight/execution-trace`: 指标、状态分布、模型调用与异常分类聚合去掉按租户维度。
- `platform/audit-and-secrets`: 审计事件字段去掉租户，审计查询去掉租户范围与跨租户隔离场景；新增用户/部门/角色变更审计事件，移除资源授权变更审计要求。
- `platform/logging`: 日志固定字段去掉 `tenant_id`，改为认证后补充 `actor_id`；场景由"租户标识出现在认证后日志"改为"调用者标识出现在认证后日志"。

## Impact

- **后端代码**：`contexts/platform`（认证、租户/成员、授权、API Key、审计、凭据、grant 等）、`contexts/agent`、`contexts/catalog`、`contexts/execution`、`contexts/insight` 的所有仓储、服务与路由；`shared/context.py`、`shared/db.py`、`shared/rls.py`、`bootstrap.py`；约 54 个源文件、1000+ 处 `tenant_id` 引用。
- **数据库**：新增迁移删除租户相关表与列、RLS 策略、`resource_grant`；新增 `department` 表与 `user_account.department_id`；`role` 去掉 `tenant_id` 与部分唯一索引；`user_role`、`api_key`、`secret_ref`、`audit_log` 及业务表去掉 `tenant_id`。仅存在开发数据，可直接重建开发库，无需数据搬迁脚本。
- **API**：`/auth/login` 请求体变更、`/auth/register` 关闭、`/auth/me` 返回字段变更、`/tenants` 与 `/members` 移除、新增 `/users`、`/departments`、`/roles`（含角色权限与用户角色分配）、`/grants` 移除。
- **前端**：`LoginCard.vue` 去掉租户编码输入；`stores/session.ts` 持久化去掉 `tenantId`；`utils/roles.ts` 的 `ROLE_PLATFORM_ADMIN` 移除；`WorkerView.vue` 改按 `worker:manage` 控制；新增用户/部门/角色管理页面与路由；`api/schema.d.ts` 需重新生成。
- **测试与文档**：约 156 个测试文件引用了 `tenant`，需要成批改造/删除；README 与多租户说明、种子账号说明、登录示例与授权示例需同步更新。
- **进行中变更的冲突风险**：`add-skill-registry`（已完成 26/27）与 `add-worker-management`（0/21）的规格与设计文本仍以租户/`platform_admin` 为前提（例如 Skill 的租户授权、Worker 的平台管理员校验），落地时需决定先后顺序或同步调整其规格措辞。
