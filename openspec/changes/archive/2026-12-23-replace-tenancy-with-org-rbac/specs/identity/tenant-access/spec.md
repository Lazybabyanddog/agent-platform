# Spec Delta

## REMOVED Requirements

### Requirement: 租户生命周期管理

**Reason**: 平台以单组织内部使用形态部署，所有业务数据共享同一空间，不再存在多租户边界，租户的创建与停用能力随之失去意义。

**Migration**: 删除租户表与租户管理接口；平台初始化改为直接准备内置角色、权限点与初始管理员账号，详见 `identity/org-access`。

### Requirement: 成员归属与角色

**Reason**: 成员关系以租户归属为前提，去掉租户后无成员概念；用户由管理员直接创建并分配部门与角色。

**Migration**: 用户与角色、部门的归属改由 `identity/org-access` 中的「用户账号管理」「部门树管理」「用户角色分配」承载，`/members` 接口移除，用户管理由新增 `/users` 接口替代。

### Requirement: 可信身份与租户上下文

**Reason**: 不再有租户上下文需要从凭据解析与隔离；可信身份的原则保留，但只针对用户身份与权限点。

**Migration**: 由 `identity/org-access` 的「邮箱密码登录与可信身份」与「基于权限点的统一授权」承接；登录去掉租户编码字段，访问令牌不再携带租户标识。

### Requirement: API Key 凭据

**Reason**: API Key 改为平台级资源，不再归属于租户；其一次性明文、作用域、过期与禁用语义由新能力重新定义。

**Migration**: 由 `identity/org-access` 的「API Key 凭据」承接，数据表与接口去掉租户列与租户过滤。

### Requirement: 操作权限与资源授权联合判定

**Reason**: 资源级授权 `ResourceGrant` 实际未接入任何网关路由，属于休眠实现；且单组织下资源授权主体与租户模型耦合，已确认直接删除。授权判定收敛为纯权限点模型。

**Migration**: 删除 `ResourceGrant` 表、服务、仓储方法、`/grants` 接口与 `require_resource`；所有受保护接口仅按权限点判定，工具级 `ToolGrant` 保留为全局授权标记。

### Requirement: 租户数据隔离

**Reason**: 所有数据在同一组织空间内共享，不再需要在服务端按租户过滤或依赖行级安全策略。

**Migration**: 删除所有业务表与服务层的 `tenant_id` 过滤、事务内的租户上下文注入以及 PostgreSQL RLS 策略；数据访问按全局范围查询。
