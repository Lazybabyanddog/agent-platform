"""platform 上下文的仓储。"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.contexts.platform.domain.enums import (
    ApiKeyStatus,
    SecretCategory,
    SecretStatus,
    UserStatus,
)
from agent_platform.contexts.platform.infrastructure.tables import (
    ApiKey,
    Department,
    Permission,
    Role,
    RolePermission,
    SecretRef,
    UserAccount,
    UserRole,
)


class DepartmentRepository:
    async def by_id(self, session: AsyncSession, department_id: uuid.UUID) -> Department | None:
        return await session.get(Department, department_id)

    async def list_all(self, session: AsyncSession) -> list[Department]:
        result = await session.scalars(
            select(Department).order_by(Department.sort.asc(), Department.name.asc())
        )
        return list(result)

    async def by_parent_name(
        self,
        session: AsyncSession,
        *,
        parent_id: uuid.UUID | None,
        name: str,
        exclude_id: uuid.UUID | None = None,
    ) -> Department | None:
        stmt = select(Department).where(Department.name == name)
        if parent_id is None:
            stmt = stmt.where(Department.parent_id.is_(None))
        else:
            stmt = stmt.where(Department.parent_id == parent_id)
        if exclude_id is not None:
            stmt = stmt.where(Department.id != exclude_id)
        return await session.scalar(stmt)

    async def has_children(self, session: AsyncSession, department_id: uuid.UUID) -> bool:
        stmt = select(Department.id).where(Department.parent_id == department_id).limit(1)
        return await session.scalar(stmt) is not None

    async def has_members(self, session: AsyncSession, department_id: uuid.UUID) -> bool:
        stmt = select(UserAccount.id).where(UserAccount.department_id == department_id).limit(1)
        return await session.scalar(stmt) is not None

    async def create(
        self,
        session: AsyncSession,
        *,
        parent_id: uuid.UUID | None,
        name: str,
        sort: int = 0,
    ) -> Department:
        department = Department(parent_id=parent_id, name=name, sort=sort)
        session.add(department)
        await session.flush()
        return department


class UserRepository:
    async def by_email(self, session: AsyncSession, email: str) -> UserAccount | None:
        return await session.scalar(select(UserAccount).where(UserAccount.email == email.lower()))

    async def by_id(self, session: AsyncSession, user_id: uuid.UUID) -> UserAccount | None:
        return await session.get(UserAccount, user_id)

    async def list_all(
        self, session: AsyncSession, *, department_id: uuid.UUID | None = None
    ) -> list[UserAccount]:
        stmt = select(UserAccount)
        if department_id is not None:
            stmt = stmt.where(UserAccount.department_id == department_id)
        result = await session.scalars(stmt.order_by(UserAccount.created_at.asc()))
        return list(result)

    async def create(
        self,
        session: AsyncSession,
        *,
        email: str,
        password_hash: str,
        display_name: str,
        department_id: uuid.UUID | None = None,
    ) -> UserAccount:
        user = UserAccount(
            email=email.lower(),
            password_hash=password_hash,
            display_name=display_name,
            department_id=department_id,
            status=UserStatus.ACTIVE,
        )
        session.add(user)
        await session.flush()
        return user


class AuthorizationRepository:
    async def role_ids_for_user(self, session: AsyncSession, *, user_id: uuid.UUID) -> list[uuid.UUID]:
        result = await session.scalars(
            select(UserRole.role_id).where(UserRole.user_id == user_id)
        )
        return list(result)

    async def role_codes_for_user(self, session: AsyncSession, *, user_id: uuid.UUID) -> list[str]:
        stmt = (
            select(Role.code)
            .join(UserRole, UserRole.role_id == Role.id)
            .where(UserRole.user_id == user_id)
        )
        result = await session.scalars(stmt)
        return list(result)

    async def permissions_for_user(self, session: AsyncSession, *, user_id: uuid.UUID) -> set[str]:
        stmt = (
            select(Permission.code)
            .join(RolePermission, RolePermission.permission_id == Permission.id)
            .join(Role, Role.id == RolePermission.role_id)
            .join(UserRole, UserRole.role_id == Role.id)
            .where(UserRole.user_id == user_id)
        )
        result = await session.scalars(stmt)
        return set(result)

    async def assign_role(
        self, session: AsyncSession, *, user_id: uuid.UUID, role_id: uuid.UUID
    ) -> None:
        existing = await session.scalar(
            select(UserRole).where(UserRole.user_id == user_id, UserRole.role_id == role_id)
        )
        if existing is None:
            session.add(UserRole(user_id=user_id, role_id=role_id))
            await session.flush()

    async def replace_roles(
        self, session: AsyncSession, *, user_id: uuid.UUID, role_ids: list[uuid.UUID]
    ) -> None:
        await session.execute(delete(UserRole).where(UserRole.user_id == user_id))
        for role_id in dict.fromkeys(role_ids):
            session.add(UserRole(user_id=user_id, role_id=role_id))
        await session.flush()

    async def role_by_code(self, session: AsyncSession, code: str) -> Role | None:
        return await session.scalar(select(Role).where(Role.code == code))

    async def roles_by_codes(self, session: AsyncSession, codes: list[str]) -> list[Role]:
        if not codes:
            return []
        result = await session.scalars(select(Role).where(Role.code.in_(list(dict.fromkeys(codes)))))
        return list(result)


class RoleRepository:
    async def list_all(self, session: AsyncSession) -> list[Role]:
        result = await session.scalars(
            select(Role).order_by(Role.builtin.desc(), Role.code.asc())
        )
        return list(result)

    async def by_id(self, session: AsyncSession, role_id: uuid.UUID) -> Role | None:
        return await session.get(Role, role_id)

    async def by_code(self, session: AsyncSession, code: str) -> Role | None:
        return await session.scalar(select(Role).where(Role.code == code))

    async def permission_codes_for_role(self, session: AsyncSession, role_id: uuid.UUID) -> set[str]:
        stmt = (
            select(Permission.code)
            .join(RolePermission, RolePermission.permission_id == Permission.id)
            .where(RolePermission.role_id == role_id)
        )
        return set(await session.scalars(stmt))

    async def permission_codes_by_role(self, session: AsyncSession) -> dict[uuid.UUID, set[str]]:
        rows = await session.execute(
            select(RolePermission.role_id, Permission.code)
            .join(Permission, Permission.id == RolePermission.permission_id)
        )
        result: dict[uuid.UUID, set[str]] = {}
        for role_id, code in rows.all():
            result.setdefault(role_id, set()).add(code)
        return result

    async def member_counts(self, session: AsyncSession) -> dict[uuid.UUID, int]:
        rows = await session.execute(
            select(UserRole.role_id, func.count()).group_by(UserRole.role_id)
        )
        return {role_id: int(count) for role_id, count in rows.all()}

    async def all_permissions(self, session: AsyncSession) -> list[Permission]:
        result = await session.scalars(
            select(Permission).order_by(Permission.resource_type.asc(), Permission.action.asc())
        )
        return list(result)

    async def permissions_by_codes(self, session: AsyncSession, codes: list[str]) -> list[Permission]:
        if not codes:
            return []
        result = await session.scalars(
            select(Permission).where(Permission.code.in_(list(dict.fromkeys(codes))))
        )
        return list(result)

    async def set_permissions(
        self, session: AsyncSession, *, role_id: uuid.UUID, permission_ids: list[uuid.UUID]
    ) -> None:
        await session.execute(delete(RolePermission).where(RolePermission.role_id == role_id))
        for permission_id in dict.fromkeys(permission_ids):
            session.add(RolePermission(role_id=role_id, permission_id=permission_id))
        await session.flush()

    async def delete_role(self, session: AsyncSession, role: Role) -> None:
        await session.delete(role)
        await session.flush()


class ApiKeyRepository:
    async def by_key_id(self, session: AsyncSession, key_id: str) -> ApiKey | None:
        return await session.scalar(select(ApiKey).where(ApiKey.key_id == key_id))

    async def by_id(self, session: AsyncSession, key_id: uuid.UUID) -> ApiKey | None:
        return await session.get(ApiKey, key_id)

    async def create(
        self,
        session: AsyncSession,
        *,
        key_id: str,
        secret_hash: str,
        name: str,
        scopes: list[str],
        expires_at: datetime | None = None,
    ) -> ApiKey:
        key = ApiKey(
            key_id=key_id,
            secret_hash=secret_hash,
            name=name,
            scopes=scopes,
            expires_at=expires_at,
            status=ApiKeyStatus.ACTIVE,
        )
        session.add(key)
        await session.flush()
        return key

    async def list_all(self, session: AsyncSession) -> list[ApiKey]:
        result = await session.scalars(select(ApiKey).order_by(ApiKey.created_at.desc()))
        return list(result)

    async def disable(self, session: AsyncSession, *, key: ApiKey) -> None:
        key.status = ApiKeyStatus.DISABLED

    async def touch(self, session: AsyncSession, key: ApiKey) -> None:
        key.last_used_at = datetime.now(UTC)


class SecretRepository:
    async def by_id(
        self, session: AsyncSession, *, secret_id: uuid.UUID
    ) -> SecretRef | None:
        return await session.get(SecretRef, secret_id)

    async def by_name(self, session: AsyncSession, *, name: str) -> SecretRef | None:
        return await session.scalar(select(SecretRef).where(SecretRef.name == name))

    async def by_code(self, session: AsyncSession, *, code: str) -> SecretRef | None:
        return await session.scalar(select(SecretRef).where(SecretRef.code == code))

    async def list_all(
        self,
        session: AsyncSession,
        *,
        category: SecretCategory | None = None,
    ) -> list[SecretRef]:
        statement = select(SecretRef)
        if category is not None:
            statement = statement.where(SecretRef.category == category)
        result = await session.scalars(statement.order_by(SecretRef.code))
        return list(result)

    async def codes_for(
        self, session: AsyncSession, *, secret_ids: list[uuid.UUID]
    ) -> dict[uuid.UUID, str]:
        """批量解析凭据编码，供响应填充 secret_code 时避免逐行查询。"""
        if not secret_ids:
            return {}
        rows = await session.execute(
            select(SecretRef.id, SecretRef.code).where(SecretRef.id.in_(secret_ids))
        )
        return {row[0]: row[1] for row in rows}

    async def update_identity(
        self,
        session: AsyncSession,
        *,
        ref: SecretRef,
        name: str | None = None,
        category: SecretCategory | None = None,
    ) -> SecretRef:
        if name is not None:
            ref.name = name
        if category is not None:
            ref.category = category
        await session.flush()
        return ref

    async def create(
        self,
        session: AsyncSession,
        *,
        code: str,
        name: str,
        category: SecretCategory | None,
        ciphertext: str,
        backend: str = "local-aes-gcm",
    ) -> SecretRef:
        ref = SecretRef(
            code=code,
            name=name,
            category=category,
            ciphertext=ciphertext,
            backend=backend,
            status=SecretStatus.ACTIVE,
            key_version=1,
        )
        session.add(ref)
        await session.flush()
        return ref
