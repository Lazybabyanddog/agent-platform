"""平台内置数据：权限点与内置角色。幂等，可重复执行。"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.contexts.platform.domain.permissions import (
    BUILTIN_ROLE_PERMISSIONS,
    ROLE_ADMIN,
    ROLE_MEMBER,
)
from agent_platform.contexts.platform.infrastructure.tables import (
    Permission,
    Role,
    RolePermission,
)

PERMISSION_DEFS = {
    "user:manage": ("用户管理", "user", "manage"),
    "department:manage": ("部门管理", "department", "manage"),
    "role:manage": ("角色管理", "role", "manage"),
    "worker:manage": ("Worker 管理", "worker", "manage"),
    "agent:read": ("Agent 查看", "agent", "read"),
    "agent:manage": ("Agent 编辑", "agent", "manage"),
    "agent:publish": ("Agent 发布", "agent", "publish"),
    "agent:invoke": ("Agent 调用", "agent", "invoke"),
    "model:read": ("模型查看", "model", "read"),
    "model:manage": ("模型管理", "model", "manage"),
    "prompt:read": ("Prompt 查看", "prompt", "read"),
    "prompt:manage": ("Prompt 管理", "prompt", "manage"),
    "tool:read": ("工具查看", "tool", "read"),
    "tool:manage": ("工具管理", "tool", "manage"),
    "skill:read": ("Skill 查看", "skill", "read"),
    "skill:manage": ("Skill 管理", "skill", "manage"),
    "secret:manage": ("凭据管理", "secret", "manage"),
    "apikey:manage": ("API Key 管理", "api_key", "manage"),
    "audit:read": ("审计查看", "audit", "read"),
    "run:read": ("运行记录查看", "run", "read"),
    "run:delete": ("会话删除", "run", "delete"),
    "insight:read_content": ("轨迹内容查看", "insight", "read_content"),
    "evaluation:read": ("评估查看", "evaluation", "read"),
    "evaluation:dataset:manage": ("评估数据集管理", "evaluation", "dataset:manage"),
    "evaluation:scorer:manage": ("评分器管理", "evaluation", "scorer:manage"),
    "evaluation:run:manage": ("评估运行管理", "evaluation", "run:manage"),
    "evaluation:review": ("评估人工复核", "evaluation", "review"),
}

BUILTIN_ROLES = {
    ROLE_ADMIN: "系统管理员",
    ROLE_MEMBER: "普通成员",
}


async def ensure_platform_defaults(session: AsyncSession) -> None:
    existing_permissions = {p.code: p for p in (await session.scalars(select(Permission))).all()}
    for code, (name, resource_type, action) in PERMISSION_DEFS.items():
        if code not in existing_permissions:
            session.add(Permission(code=code, name=name, resource_type=resource_type, action=action))
    await session.flush()

    roles = {r.code: r for r in (await session.scalars(select(Role))).all()}
    for code, name in BUILTIN_ROLES.items():
        if code not in roles:
            role = Role(code=code, name=name, builtin=True)
            session.add(role)
            await session.flush()
            roles[code] = role
        else:
            roles[code].builtin = True

    permissions = {p.code: p for p in (await session.scalars(select(Permission))).all()}
    existing_links = {
        (rp.role_id, rp.permission_id) for rp in (await session.scalars(select(RolePermission))).all()
    }

    for role_code, permission_codes in BUILTIN_ROLE_PERMISSIONS.items():
        bound_role = roles.get(role_code)
        if bound_role is None:
            continue
        for permission_code in permission_codes:
            permission = permissions.get(permission_code)
            if permission is None:
                continue
            if (bound_role.id, permission.id) not in existing_links:
                session.add(
                    RolePermission(role_id=bound_role.id, permission_id=permission.id)
                )
    await session.flush()
