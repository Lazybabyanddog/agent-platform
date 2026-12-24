"""统一授权判定入口：只按权限点集合判定。

任何 router 都不得自己判断权限，必须经过这里，便于集中审计与后续扩展。
"""

from __future__ import annotations

from agent_platform.shared.context import ActorContext
from agent_platform.shared.errors import ForbiddenError


class AuthorizationService:
    async def require_permission(self, actor: ActorContext, permission: str) -> None:
        if not actor.has_permission(permission):
            raise ForbiddenError(f"missing permission: {permission}")
