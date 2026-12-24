"""角色与权限点管理：角色编码全局唯一，内置角色受保护。"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

from agent_platform.contexts.platform.application.audit_service import audit_service
from agent_platform.contexts.platform.infrastructure.repositories import RoleRepository
from agent_platform.contexts.platform.infrastructure.tables import Permission, Role
from agent_platform.shared.context import ActorContext
from agent_platform.shared.db import session_scope
from agent_platform.shared.errors import ConflictError, NotFoundError, ValidationFailedError


@dataclass(frozen=True, slots=True)
class PermissionView:
    id: uuid.UUID
    code: str
    name: str
    resource_type: str
    action: str


@dataclass(frozen=True, slots=True)
class RoleView:
    id: uuid.UUID
    code: str
    name: str
    builtin: bool
    permissions: list[str]
    member_count: int
    created_at: datetime


class RoleService:
    async def list_permissions(self) -> list[PermissionView]:
        async with session_scope() as session:
            permissions = await RoleRepository().all_permissions(session)
            return [
                PermissionView(
                    id=item.id,
                    code=item.code,
                    name=item.name,
                    resource_type=item.resource_type,
                    action=item.action,
                )
                for item in permissions
            ]

    async def list_roles(self) -> list[RoleView]:
        async with session_scope() as session:
            repo = RoleRepository()
            roles = await repo.list_all(session)
            perms_by_role = await repo.permission_codes_by_role(session)
            counts = await repo.member_counts(session)
            return [
                self._view(
                    role,
                    sorted(perms_by_role.get(role.id, set())),
                    counts.get(role.id, 0),
                )
                for role in roles
            ]

    async def create_role(
        self,
        *,
        actor: ActorContext,
        code: str,
        name: str,
        permission_codes: list[str] | None = None,
    ) -> RoleView:
        async with session_scope() as session:
            repo = RoleRepository()
            if await repo.by_code(session, code) is not None:
                raise ConflictError(
                    "role code already exists",
                    details=[{"field": "code", "reason": code}],
                )
            permissions = await self._resolve_permissions(
                session, permission_codes or []
            )
            role = Role(code=code, name=name, builtin=False)
            session.add(role)
            await session.flush()
            await repo.set_permissions(
                session, role_id=role.id, permission_ids=[p.id for p in permissions]
            )
            codes = sorted(p.code for p in permissions)
            await audit_service.record(
                session,
                action="role.created",
                resource_type="role",
                resource_id=role.id,
                actor=actor,
                detail={"code": code, "name": name, "permissions": codes},
            )
            return self._view(role, codes, 0)

    async def update_role(
        self,
        *,
        actor: ActorContext,
        role_id: uuid.UUID,
        code: str | None = None,
        name: str | None = None,
    ) -> RoleView:
        async with session_scope() as session:
            repo = RoleRepository()
            role = await repo.by_id(session, role_id)
            if role is None:
                raise NotFoundError("role not found")

            before = {"code": role.code, "name": role.name}
            if code is not None and code != role.code:
                if role.builtin:
                    raise ValidationFailedError.for_field(
                        "code", "builtin role code cannot be changed"
                    )
                if await repo.by_code(session, code) is not None:
                    raise ConflictError(
                        "role code already exists",
                        details=[{"field": "code", "reason": code}],
                    )
                role.code = code
            if name is not None:
                role.name = name
            await session.flush()
            await audit_service.record(
                session,
                action="role.updated",
                resource_type="role",
                resource_id=role.id,
                actor=actor,
                detail={
                    "before": before,
                    "after": {"code": role.code, "name": role.name},
                },
            )
            permissions = sorted(
                await repo.permission_codes_for_role(session, role.id)
            )
            counts = await repo.member_counts(session)
            return self._view(role, permissions, counts.get(role.id, 0))

    async def delete_role(self, *, actor: ActorContext, role_id: uuid.UUID) -> None:
        async with session_scope() as session:
            repo = RoleRepository()
            role = await repo.by_id(session, role_id)
            if role is None:
                raise NotFoundError("role not found")
            if role.builtin:
                raise ConflictError(
                    "builtin role cannot be deleted",
                    details=[{"field": "role_id", "reason": "builtin"}],
                )
            code = role.code
            await repo.delete_role(session, role)
            await audit_service.record(
                session,
                action="role.deleted",
                resource_type="role",
                resource_id=role_id,
                actor=actor,
                detail={"code": code},
            )

    async def set_permissions(
        self,
        *,
        actor: ActorContext,
        role_id: uuid.UUID,
        permission_codes: list[str],
    ) -> RoleView:
        async with session_scope() as session:
            repo = RoleRepository()
            role = await repo.by_id(session, role_id)
            if role is None:
                raise NotFoundError("role not found")
            before = sorted(await repo.permission_codes_for_role(session, role.id))
            permissions = await self._resolve_permissions(session, permission_codes)
            await repo.set_permissions(
                session, role_id=role.id, permission_ids=[p.id for p in permissions]
            )
            codes = sorted(p.code for p in permissions)
            await audit_service.record(
                session,
                action="role.permissions_changed",
                resource_type="role",
                resource_id=role.id,
                actor=actor,
                detail={"code": role.code, "before": before, "after": codes},
            )
            counts = await repo.member_counts(session)
            return self._view(role, codes, counts.get(role.id, 0))

    @staticmethod
    async def _resolve_permissions(session, codes: list[str]) -> list[Permission]:
        repo = RoleRepository()
        unique = list(dict.fromkeys(codes))
        permissions = await repo.permissions_by_codes(session, unique)
        found = {p.code for p in permissions}
        missing = [code for code in unique if code not in found]
        if missing:
            raise ValidationFailedError.for_field(
                "permission_codes", f"unknown permission: {', '.join(missing)}"
            )
        return permissions

    @staticmethod
    def _view(role: Role, permissions: list[str], member_count: int) -> RoleView:
        return RoleView(
            id=role.id,
            code=role.code,
            name=role.name,
            builtin=role.builtin,
            permissions=permissions,
            member_count=member_count,
            created_at=role.created_at,
        )


role_service = RoleService()
