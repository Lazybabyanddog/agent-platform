"""可重复执行的引导脚本。

职责：写入内置权限点与角色、确保初始管理员账号存在并赋予 ``admin`` 角色。
重复执行不产生重复数据，因此可以放进任何部署流水线里跑。

用法::

    python -m agent_platform.bootstrap

环境变量（均有默认值，见 ``docs/dev-setup.md``）：
``BOOTSTRAP_ADMIN_EMAIL`` / ``BOOTSTRAP_ADMIN_PASSWORD`` / ``BOOTSTRAP_ADMIN_NAME``。
"""

from __future__ import annotations

import asyncio
import os
import uuid
from dataclasses import dataclass

from agent_platform.contexts.platform.application.defaults import ensure_platform_defaults
from agent_platform.contexts.platform.domain.permissions import ROLE_ADMIN
from agent_platform.contexts.platform.infrastructure.repositories import (
    AuthorizationRepository,
    UserRepository,
)
from agent_platform.shared.db import dispose_engines, session_scope
from agent_platform.shared.security import hash_password


@dataclass(frozen=True, slots=True)
class BootstrapResult:
    user_id: uuid.UUID
    email: str
    created_user: bool
    role_assigned: bool


async def bootstrap(
    *,
    admin_email: str,
    admin_password: str,
    admin_display_name: str | None = None,
) -> BootstrapResult:
    async with session_scope() as session:
        await ensure_platform_defaults(session)

        users = UserRepository()
        user = await users.by_email(session, admin_email)
        created_user = user is None
        if user is None:
            user = await users.create(
                session,
                email=admin_email,
                password_hash=hash_password(admin_password),
                display_name=admin_display_name or admin_email.split("@", 1)[0],
            )

        authz = AuthorizationRepository()
        role = await authz.role_by_code(session, code=ROLE_ADMIN)
        role_assigned = False
        if role is not None:
            existing = await authz.role_ids_for_user(session, user_id=user.id)
            role_assigned = role.id not in existing
            await authz.assign_role(session, user_id=user.id, role_id=role.id)
        user_id = user.id

    return BootstrapResult(
        user_id=user_id,
        email=admin_email.lower(),
        created_user=created_user,
        role_assigned=role_assigned,
    )


async def _main() -> None:
    result = await bootstrap(
        admin_email=os.getenv("BOOTSTRAP_ADMIN_EMAIL", "admin@example.com"),
        admin_password=os.getenv("BOOTSTRAP_ADMIN_PASSWORD", "ChangeMe123!"),
        admin_display_name=os.getenv("BOOTSTRAP_ADMIN_NAME"),
    )
    print(
        "bootstrap ok: "
        f"admin={result.email}({result.user_id}) "
        f"created_user={result.created_user} "
        f"role_assigned={result.role_assigned}"
    )
    await dispose_engines()


if __name__ == "__main__":
    asyncio.run(_main())
