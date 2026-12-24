"""认证：自建邮箱密码 + JWT，AuthPort 隔离以便后续替换为 OIDC。"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Protocol

from agent_platform.contexts.platform.domain.enums import UserStatus
from agent_platform.contexts.platform.infrastructure.repositories import (
    AuthorizationRepository,
    UserRepository,
)
from agent_platform.shared.context import ActorContext
from agent_platform.shared.db import session_scope
from agent_platform.shared.errors import UnauthorizedError
from agent_platform.shared.security import (
    create_access_token,
    decode_access_token,
    verify_password,
)


@dataclass(frozen=True, slots=True)
class LoginResult:
    token: str
    expires_in: int
    actor: ActorContext
    display_name: str


class AuthPort(Protocol):
    async def login(self, *, email: str, password: str) -> LoginResult: ...

    async def authenticate_token(self, token: str) -> ActorContext: ...


class AuthService:
    """默认实现：邮箱密码登录 + 无状态 JWT。"""

    async def login(self, *, email: str, password: str) -> LoginResult:
        async with session_scope() as session:
            user = await UserRepository().by_email(session, email)

        if user is None or not verify_password(user.password_hash, password):
            raise UnauthorizedError("invalid email or password")
        if user.status != UserStatus.ACTIVE:
            raise UnauthorizedError("user is disabled")

        actor = await self._build_actor(user_id=user.id, user=user)
        token, expires_in = create_access_token(actor_id=user.id)
        return LoginResult(
            token=token, expires_in=expires_in, actor=actor, display_name=user.display_name
        )

    async def authenticate_token(self, token: str) -> ActorContext:
        payload = decode_access_token(token)
        try:
            user_id = uuid.UUID(str(payload["sub"]))
        except (KeyError, ValueError) as exc:
            raise UnauthorizedError("invalid token payload") from exc
        return await self.build_actor(user_id=user_id)

    async def build_actor(self, *, user_id: uuid.UUID) -> ActorContext:
        return await self._build_actor(user_id=user_id)

    async def _build_actor(self, *, user_id: uuid.UUID, user=None) -> ActorContext:
        async with session_scope() as session:
            if user is None:
                user = await UserRepository().by_id(session, user_id)
                if user is None:
                    raise UnauthorizedError("unknown user")
            if user.status != UserStatus.ACTIVE:
                raise UnauthorizedError("user is disabled")

            authz = AuthorizationRepository()
            permissions = await authz.permissions_for_user(session, user_id=user_id)
            roles = await authz.role_codes_for_user(session, user_id=user_id)

        return ActorContext(
            actor_type="USER",
            actor_id=user_id,
            permissions=frozenset(permissions),
            roles=frozenset(roles),
            display_name=user.display_name,
        )


auth_service = AuthService()
