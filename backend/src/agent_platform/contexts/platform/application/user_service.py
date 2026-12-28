"""用户管理：管理员创建用户、维护显示名/部门/状态、重置密码与分配角色。"""

from __future__ import annotations

import builtins
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.contexts.platform.application.audit_service import audit_service
from agent_platform.contexts.platform.domain.enums import UserStatus
from agent_platform.contexts.platform.domain.permissions import ROLE_MEMBER
from agent_platform.contexts.platform.infrastructure.repositories import (
    AuthorizationRepository,
    DepartmentRepository,
    UserRepository,
)
from agent_platform.contexts.platform.infrastructure.tables import Role, UserAccount, UserRole
from agent_platform.shared.context import ActorContext
from agent_platform.shared.db import session_scope
from agent_platform.shared.errors import ConflictError, NotFoundError, ValidationFailedError
from agent_platform.shared.security import hash_password


@dataclass(frozen=True, slots=True)
class RoleBrief:
    id: uuid.UUID
    code: str
    name: str


@dataclass(frozen=True, slots=True)
class UserView:
    id: uuid.UUID
    email: str
    display_name: str
    department_id: uuid.UUID | None
    status: UserStatus
    roles: builtins.list[RoleBrief]
    created_at: datetime


class UserService:
    async def list(self, *, department_id: uuid.UUID | None = None) -> builtins.list[UserView]:
        async with session_scope() as session:
            users = await UserRepository().list_all(session, department_id=department_id)
            roles_by_user = await self._roles_for_users(session, [u.id for u in users])
            return [self._view(user, roles_by_user.get(user.id, [])) for user in users]

    async def create(
        self,
        *,
        actor: ActorContext,
        email: str,
        password: str,
        display_name: str,
        department_id: uuid.UUID | None = None,
        role_codes: builtins.list[str] | None = None,
    ) -> UserView:
        normalized_email = email.strip().lower()
        async with session_scope() as session:
            users = UserRepository()
            if await users.by_email(session, normalized_email) is not None:
                raise ConflictError(
                    "email already registered",
                    details=[{"field": "email", "reason": normalized_email}],
                )
            await self._ensure_department(session, department_id)

            requested_codes = [ROLE_MEMBER] if role_codes is None else role_codes
            roles = await self._resolve_roles(session, requested_codes)

            user = await users.create(
                session,
                email=normalized_email,
                password_hash=hash_password(password),
                display_name=display_name,
                department_id=department_id,
            )
            authz = AuthorizationRepository()
            for role in roles:
                await authz.assign_role(session, user_id=user.id, role_id=role.id)
            await audit_service.record(
                session,
                action="user.created",
                resource_type="user",
                resource_id=user.id,
                actor=actor,
                detail={"email": normalized_email, "roles": [r.code for r in roles]},
            )
            briefs = [RoleBrief(id=r.id, code=r.code, name=r.name) for r in roles]
            briefs.sort(key=lambda r: r.code)
            return self._view(user, briefs)

    async def update(
        self,
        *,
        actor: ActorContext,
        user_id: uuid.UUID,
        display_name: str | None = None,
        department_id: uuid.UUID | None | Any = ...,
        status: UserStatus | None = None,
    ) -> UserView:
        async with session_scope() as session:
            user = await UserRepository().by_id(session, user_id)
            if user is None:
                raise NotFoundError("user not found")

            before = {
                "display_name": user.display_name,
                "department_id": str(user.department_id) if user.department_id else None,
                "status": user.status.value,
            }
            if display_name is not None:
                user.display_name = display_name
            if department_id is not ...:
                await self._ensure_department(session, department_id)
                user.department_id = department_id

            status_changed = status is not None and status != user.status
            if status is not None:
                user.status = status
            await session.flush()

            if status_changed:
                audit_action = (
                    "user.disabled" if status == UserStatus.DISABLED else "user.enabled"
                )
            else:
                audit_action = "user.updated"
            await audit_service.record(
                session,
                action=audit_action,
                resource_type="user",
                resource_id=user.id,
                actor=actor,
                detail={
                    "before": before,
                    "after": {
                        "display_name": user.display_name,
                        "department_id": (
                            str(user.department_id) if user.department_id else None
                        ),
                        "status": user.status.value,
                    },
                },
            )
            roles = await self._roles_for_user(session, user.id)
            return self._view(user, roles)

    async def reset_password(
        self, *, actor: ActorContext, user_id: uuid.UUID, password: str
    ) -> None:
        async with session_scope() as session:
            user = await UserRepository().by_id(session, user_id)
            if user is None:
                raise NotFoundError("user not found")
            user.password_hash = hash_password(password)
            await session.flush()
            await audit_service.record(
                session,
                action="user.password_reset",
                resource_type="user",
                resource_id=user.id,
                actor=actor,
                detail={"email": user.email},
            )

    async def set_roles(
        self, *, actor: ActorContext, user_id: uuid.UUID, role_ids: builtins.list[uuid.UUID]
    ) -> UserView:
        async with session_scope() as session:
            user = await UserRepository().by_id(session, user_id)
            if user is None:
                raise NotFoundError("user not found")
            authz = AuthorizationRepository()
            before_codes = sorted(
                await authz.role_codes_for_user(session, user_id=user_id)
            )

            resolved: builtins.list[Role] = []
            for role_id in dict.fromkeys(role_ids):
                role = await session.get(Role, role_id)
                if role is None:
                    raise ValidationFailedError.for_field(
                        "role_ids", f"unknown role: {role_id}"
                    )
                resolved.append(role)

            await authz.replace_roles(
                session, user_id=user_id, role_ids=[r.id for r in resolved]
            )
            await audit_service.record(
                session,
                action="user.roles_changed",
                resource_type="user",
                resource_id=user.id,
                actor=actor,
                detail={
                    "before": before_codes,
                    "after": sorted(r.code for r in resolved),
                },
            )
            briefs = [RoleBrief(id=r.id, code=r.code, name=r.name) for r in resolved]
            briefs.sort(key=lambda r: r.code)
            return self._view(user, briefs)

    @staticmethod
    async def _ensure_department(
        session: AsyncSession, department_id: uuid.UUID | None
    ) -> None:
        if department_id is None:
            return
        if await DepartmentRepository().by_id(session, department_id) is None:
            raise ValidationFailedError.for_field(
                "department_id", "department not found"
            )

    @staticmethod
    async def _resolve_roles(session: AsyncSession, codes: builtins.list[str]) -> builtins.list[Role]:
        authz = AuthorizationRepository()
        unique = list(dict.fromkeys(codes))
        roles = await authz.roles_by_codes(session, unique)
        found = {role.code for role in roles}
        missing = [code for code in unique if code not in found]
        if missing:
            raise ValidationFailedError.for_field(
                "role_codes", f"unknown role: {', '.join(missing)}"
            )
        return roles

    @staticmethod
    async def _roles_for_user(session: AsyncSession, user_id: uuid.UUID) -> builtins.list[RoleBrief]:
        rows = await session.execute(
            select(Role.id, Role.code, Role.name)
            .join(UserRole, UserRole.role_id == Role.id)
            .where(UserRole.user_id == user_id)
            .order_by(Role.code)
        )
        return [RoleBrief(id=row[0], code=row[1], name=row[2]) for row in rows.all()]

    @staticmethod
    async def _roles_for_users(
        session: AsyncSession, user_ids: builtins.list[uuid.UUID]
    ) -> dict[uuid.UUID, builtins.list[RoleBrief]]:
        if not user_ids:
            return {}
        rows = await session.execute(
            select(UserRole.user_id, Role.id, Role.code, Role.name)
            .join(Role, Role.id == UserRole.role_id)
            .where(UserRole.user_id.in_(user_ids))
            .order_by(Role.code)
        )
        result: dict[uuid.UUID, builtins.list[RoleBrief]] = {}
        for user_id, role_id, code, name in rows.all():
            result.setdefault(user_id, []).append(RoleBrief(id=role_id, code=code, name=name))
        return result

    @staticmethod
    def _view(user: UserAccount, roles: builtins.list[RoleBrief]) -> UserView:
        return UserView(
            id=user.id,
            email=user.email,
            display_name=user.display_name,
            department_id=user.department_id,
            status=user.status,
            roles=roles,
            created_at=user.created_at,
        )


user_service = UserService()
