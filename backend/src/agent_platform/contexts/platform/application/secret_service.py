"""凭据引用管理：内容加密落库，接口只返回引用与状态。

凭据有两个标识：`code` 是对外引用入口（租户内唯一、创建后不可改），`name`
是给人看的显示名。解析一律以内部引用标识为准，保证已发布工具版本的契约
不会因为展示层变化而漂移。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

from agent_platform.contexts.platform.application.audit_service import audit_service
from agent_platform.contexts.platform.domain.enums import (
    SECRET_USE_CATEGORY,
    SecretCategory,
    SecretStatus,
    SecretUse,
)
from agent_platform.contexts.platform.infrastructure import secret_usage
from agent_platform.contexts.platform.infrastructure.repositories import SecretRepository
from agent_platform.shared.context import ActorContext
from agent_platform.shared.db import session_scope
from agent_platform.shared.errors import (
    ConflictError,
    NotFoundError,
    ResourceUnavailableError,
    ValidationFailedError,
)
from agent_platform.shared.security import decrypt_secret, encrypt_secret

USE_LABEL: dict[SecretUse, str] = {
    SecretUse.MODEL: "模型供应商",
    SecretUse.TOOL: "工具",
}


@dataclass(frozen=True, slots=True)
class SecretView:
    id: uuid.UUID
    code: str
    name: str
    category: str | None
    backend: str
    status: str
    key_version: int
    created_at: datetime
    masked: str = "********"


@dataclass(frozen=True, slots=True)
class SecretIdentity:
    """解析结果：只含定位与分类信息，不含密文。"""

    id: uuid.UUID
    code: str
    name: str
    category: SecretCategory | None
    status: SecretStatus


@dataclass(frozen=True, slots=True)
class SecretUsageView:
    id: uuid.UUID
    code: str
    name: str
    category: str | None
    providers: list[secret_usage.ProviderUsage]
    tool_versions: list[secret_usage.ToolVersionUsage]
    total: int


class SecretService:
    async def create(
        self,
        *,
        actor: ActorContext,
        code: str,
        name: str,
        category: SecretCategory,
        value: str,
    ) -> SecretView:
        async with session_scope(actor.tenant_id) as session:
            repo = SecretRepository()
            if await repo.by_code(session, tenant_id=actor.tenant_id, code=code) is not None:
                # 编码是引用入口，重复时不能静默轮换：调用方应显式走 rotate。
                raise ConflictError(
                    "credential code already exists; rotate it instead",
                    details=[{"field": "code", "reason": code}],
                )
            if await repo.by_name(session, tenant_id=actor.tenant_id, name=name) is not None:
                raise ConflictError(
                    "credential display name already exists",
                    details=[{"field": "name", "reason": name}],
                )

            ref = await repo.create(
                session,
                tenant_id=actor.tenant_id,
                code=code,
                name=name,
                category=category,
                ciphertext=encrypt_secret(value),
            )
            await audit_service.record(
                session,
                tenant_id=actor.tenant_id,
                action="secret.created",
                resource_type="secret",
                resource_id=ref.id,
                actor=actor,
                detail={"code": code, "category": category.value},
            )
            return self._view(ref)

    async def rotate(self, *, actor: ActorContext, reference: str, value: str) -> SecretView:
        async with session_scope(actor.tenant_id) as session:
            ref = await self._locate(session, tenant_id=actor.tenant_id, reference=reference)
            ref.ciphertext = encrypt_secret(value)
            ref.key_version += 1
            ref.status = SecretStatus.ACTIVE
            await audit_service.record(
                session,
                tenant_id=actor.tenant_id,
                action="secret.rotated",
                resource_type="secret",
                resource_id=ref.id,
                actor=actor,
                detail={"code": ref.code, "key_version": ref.key_version},
            )
            return self._view(ref)

    async def disable(self, *, actor: ActorContext, reference: str) -> None:
        async with session_scope(actor.tenant_id) as session:
            ref = await self._locate(session, tenant_id=actor.tenant_id, reference=reference)
            ref.status = SecretStatus.DISABLED
            await audit_service.record(
                session,
                tenant_id=actor.tenant_id,
                action="secret.disabled",
                resource_type="secret",
                resource_id=ref.id,
                actor=actor,
                detail={"code": ref.code},
            )

    async def update(
        self,
        *,
        actor: ActorContext,
        reference: str,
        name: str | None = None,
        category: SecretCategory | None = None,
    ) -> SecretView:
        async with session_scope(actor.tenant_id) as session:
            repo = SecretRepository()
            ref = await self._locate(session, tenant_id=actor.tenant_id, reference=reference)

            if name is not None and name != ref.name:
                if await repo.by_name(session, tenant_id=actor.tenant_id, name=name) is not None:
                    raise ConflictError(
                        "credential display name already exists",
                        details=[{"field": "name", "reason": name}],
                    )

            if category is not None and category != ref.category:
                usage = await secret_usage.collect(
                    session, tenant_id=actor.tenant_id, secret_id=ref.id
                )
                conflicts = usage.conflicts_with(category)
                if conflicts:
                    # 改分类会让既有引用方在不被察觉的情况下失效/越权，必须先处理引用。
                    raise ConflictError(
                        "credential is still referenced by incompatible resources",
                        details=[{"field": "category", "reason": "conflict", "references": conflicts}],
                    )

            before = {"name": ref.name, "category": ref.category.value if ref.category else None}
            await repo.update_identity(session, ref=ref, name=name, category=category)
            await audit_service.record(
                session,
                tenant_id=actor.tenant_id,
                action="secret.updated",
                resource_type="secret",
                resource_id=ref.id,
                actor=actor,
                detail={
                    "code": ref.code,
                    "before": before,
                    "after": {
                        "name": ref.name,
                        "category": ref.category.value if ref.category else None,
                    },
                },
            )
            return self._view(ref)

    async def list(
        self, tenant_id: uuid.UUID, *, category: SecretCategory | None = None
    ) -> list[SecretView]:
        async with session_scope(tenant_id) as session:
            refs = await SecretRepository().list_for_tenant(
                session, tenant_id, category=category
            )
            return [self._view(ref) for ref in refs]

    async def usages(self, *, tenant_id: uuid.UUID, reference: str) -> SecretUsageView:
        async with session_scope(tenant_id) as session:
            ref = await self._locate(session, tenant_id=tenant_id, reference=reference)
            usage = await secret_usage.collect(
                session, tenant_id=tenant_id, secret_id=ref.id
            )
            return SecretUsageView(
                id=ref.id,
                code=ref.code,
                name=ref.name,
                category=ref.category.value if ref.category else None,
                providers=usage.providers,
                tool_versions=usage.tool_versions,
                total=usage.total,
            )

    async def require_ref(
        self,
        *,
        tenant_id: uuid.UUID,
        secret_id: uuid.UUID | None = None,
        code: str | None = None,
        use: SecretUse | None = None,
        execution: bool = False,
        field: str = "auth.secret_code",
    ) -> SecretIdentity:
        """保存期与执行期共用的凭据解析：存在性、归属、启用状态与分类匹配。

        保存期抛 `ValidationFailedError`（可定位字段），执行期抛
        `ResourceUnavailableError`（失败关闭，不发起外部请求）。
        分类为空的历史凭据放行。
        """
        async with session_scope(tenant_id) as session:
            ref = None
            if code is not None:
                ref = await SecretRepository().by_code(
                    session, tenant_id=tenant_id, code=code
                )
            if ref is None and secret_id is not None:
                ref = await SecretRepository().by_id(
                    session, tenant_id=tenant_id, secret_id=secret_id
                )

            if ref is None:
                reason = "credential not found in current tenant"
                if execution:
                    raise ResourceUnavailableError(reason)
                raise ValidationFailedError.for_field(field, reason)
            if ref.status != SecretStatus.ACTIVE:
                reason = f"credential {ref.code} is disabled"
                if execution:
                    raise ResourceUnavailableError(reason)
                raise ValidationFailedError.for_field(field, reason)
            if use is not None:
                expected = SECRET_USE_CATEGORY[use]
                if ref.category is not None and ref.category != expected:
                    reason = (
                        f"credential {ref.code} is categorized as {ref.category.value}, "
                        f"cannot be used for {USE_LABEL[use]}"
                    )
                    if execution:
                        raise ResourceUnavailableError(reason)
                    raise ValidationFailedError.for_field(field, reason)

            return SecretIdentity(
                id=ref.id,
                code=ref.code,
                name=ref.name,
                category=ref.category,
                status=ref.status,
            )

    async def resolve_for(
        self,
        *,
        tenant_id: uuid.UUID,
        use: SecretUse | None,
        secret_id: uuid.UUID | None = None,
        code: str | None = None,
    ) -> str:
        """执行期取明文；结果不得进入日志或响应。"""
        identity = await self.require_ref(
            tenant_id=tenant_id,
            secret_id=secret_id,
            code=code,
            use=use,
            execution=True,
        )
        async with session_scope(tenant_id) as session:
            ref = await SecretRepository().by_id(
                session, tenant_id=tenant_id, secret_id=identity.id
            )
            if ref is None:
                raise ResourceUnavailableError("secret not found")
            return decrypt_secret(ref.ciphertext)

    async def resolve(self, *, tenant_id: uuid.UUID, secret_id: uuid.UUID) -> str:
        """兼容入口：不带使用域校验，仅供尚未声明用途的既有调用方。"""
        return await self.resolve_for(tenant_id=tenant_id, use=None, secret_id=secret_id)

    async def _locate(self, session, *, tenant_id: uuid.UUID, reference: str):
        repo = SecretRepository()
        ref = await repo.by_code(session, tenant_id=tenant_id, code=reference)
        if ref is not None:
            return ref
        try:
            secret_id = uuid.UUID(reference)
        except ValueError as exc:
            raise NotFoundError("secret not found") from exc
        ref = await repo.by_id(session, tenant_id=tenant_id, secret_id=secret_id)
        if ref is None:
            raise NotFoundError("secret not found")
        return ref

    @staticmethod
    def _view(ref) -> SecretView:
        return SecretView(
            id=ref.id,
            code=ref.code,
            name=ref.name,
            category=ref.category.value if ref.category else None,
            backend=ref.backend,
            status=ref.status.value if hasattr(ref.status, "value") else str(ref.status),
            key_version=ref.key_version,
            created_at=ref.created_at,
        )


secret_service = SecretService()
