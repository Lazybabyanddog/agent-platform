"""platform 上下文的 HTTP 接口。

路由只做三件事：取已认证的 ActorContext、调用 application 用例、把结果映射成响应模型。
权限判断统一走 AuthorizationService，不在路由里自己比较角色。
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Query, status

from agent_platform.contexts.platform.api.dependencies import CurrentActor, CurrentPage
from agent_platform.contexts.platform.api.schemas import (
    ApiKeyCreateRequest,
    ApiKeyCreateResponse,
    ApiKeyResponse,
    AuditLogResponse,
    DepartmentCreateRequest,
    DepartmentResponse,
    DepartmentUpdateRequest,
    LoginRequest,
    LoginResponse,
    MeResponse,
    Page,
    PermissionResponse,
    RoleCreateRequest,
    RoleBriefResponse,
    RolePermissionsRequest,
    RoleResponse,
    RoleUpdateRequest,
    SecretCreateRequest,
    SecretProviderUsage,
    SecretResponse,
    SecretRotateRequest,
    SecretToolVersionUsage,
    SecretUpdateRequest,
    SecretUsageResponse,
    UserCreateRequest,
    UserResetPasswordRequest,
    UserResponse,
    UserRolesRequest,
    UserUpdateRequest,
)
from agent_platform.contexts.platform.application.api_key_service import api_key_service
from agent_platform.contexts.platform.application.audit_service import audit_service
from agent_platform.contexts.platform.application.auth_service import auth_service
from agent_platform.contexts.platform.application.authorization_service import AuthorizationService
from agent_platform.contexts.platform.application.department_service import department_service
from agent_platform.contexts.platform.application.role_service import role_service
from agent_platform.contexts.platform.application.secret_service import secret_service
from agent_platform.contexts.platform.application.user_service import UserView, user_service
from agent_platform.contexts.platform.domain.enums import AuditResult, SecretCategory
from agent_platform.contexts.platform.domain.permissions import Permission
from agent_platform.shared.context import ActorContext
from agent_platform.shared.db import session_scope
from agent_platform.shared.errors import AppError, ForbiddenError
from agent_platform.shared.logging import get_logger

router = APIRouter()
authorization = AuthorizationService()
logger = get_logger(__name__)


async def _require_write(
    actor: ActorContext,
    permission: str,
    *,
    action: str,
    resource_type: str,
    resource_id: uuid.UUID | None = None,
    detail: dict[str, Any] | None = None,
) -> None:
    """权限不足被拒绝时也写入一条失败审计事件（审计失败不改变原始错误）。"""
    try:
        await authorization.require_permission(actor, permission)
    except ForbiddenError:
        try:
            await audit_service.record_detached(
                action=action,
                resource_type=resource_type,
                resource_id=resource_id,
                actor=actor,
                result=AuditResult.FAILURE,
                detail={"permission": str(permission), **(detail or {})},
            )
        except Exception:  # noqa: BLE001 - 审计失败不阻断拒绝结果
            logger.warning("audit_record_failed", exc_info=True)
        raise


def _user_response(view: UserView) -> UserResponse:
    return UserResponse(
        id=view.id,
        email=view.email,
        display_name=view.display_name,
        department_id=view.department_id,
        status=view.status,
        roles=[RoleBriefResponse(id=r.id, code=r.code, name=r.name) for r in view.roles],
        created_at=view.created_at,
    )


# ------------------------------------------------------------------ 认证


@router.post("/auth/login", response_model=LoginResponse, tags=["auth"])
async def login(payload: LoginRequest) -> LoginResponse:
    try:
        result = await auth_service.login(email=payload.email, password=payload.password)
    except AppError as exc:
        # 失败登录也留痕；审计属于辅助能力，写失败不能把认证错误升级成 500。
        try:
            await audit_service.record_detached(
                action="auth.login_failed",
                resource_type="user_account",
                result=AuditResult.FAILURE,
                detail={"email": payload.email, "code": exc.code},
            )
        except Exception:  # noqa: BLE001 - 审计失败不阻断认证结果
            logger.warning("auth.login_audit_failed", exc_info=True)
        raise
    return LoginResponse(
        access_token=result.token,
        expires_in=result.expires_in,
        display_name=result.display_name,
        actor_id=result.actor.actor_id,
        permissions=sorted(result.actor.permissions),
        roles=sorted(result.actor.roles),
    )


@router.get("/auth/me", response_model=MeResponse, tags=["auth"])
async def me(actor: CurrentActor) -> MeResponse:
    return MeResponse(
        actor_id=actor.actor_id,
        actor_type=actor.actor_type,
        display_name=actor.display_name,
        permissions=sorted(actor.permissions),
        roles=sorted(actor.roles),
    )


# ------------------------------------------------------------------ 用户


@router.get("/users", response_model=Page[UserResponse], tags=["users"])
async def list_users(
    actor: CurrentActor,
    page: CurrentPage,
    department_id: uuid.UUID | None = None,
) -> Page[UserResponse]:
    await authorization.require_permission(actor, Permission.USER_MANAGE)
    users = await user_service.list(department_id=department_id)
    total = len(users)
    items = users[page.offset : page.offset + page.limit]
    return Page[UserResponse](items=[_user_response(u) for u in items], total=total)


@router.post(
    "/users",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["users"],
)
async def create_user(payload: UserCreateRequest, actor: CurrentActor) -> UserResponse:
    await _require_write(
        actor,
        Permission.USER_MANAGE,
        action="user.created",
        resource_type="user",
        detail={"email": str(payload.email)},
    )
    view = await user_service.create(
        actor=actor,
        email=payload.email,
        password=payload.password,
        display_name=payload.display_name,
        department_id=payload.department_id,
        role_codes=payload.role_codes,
    )
    return _user_response(view)


@router.patch("/users/{user_id}", response_model=UserResponse, tags=["users"])
async def update_user(
    user_id: uuid.UUID, payload: UserUpdateRequest, actor: CurrentActor
) -> UserResponse:
    await _require_write(
        actor,
        Permission.USER_MANAGE,
        action="user.updated",
        resource_type="user",
        resource_id=user_id,
    )
    department_id: uuid.UUID | None | Any = (
        payload.department_id if "department_id" in payload.model_fields_set else ...
    )
    view = await user_service.update(
        actor=actor,
        user_id=user_id,
        display_name=payload.display_name,
        department_id=department_id,
        status=payload.status,
    )
    return _user_response(view)


@router.post(
    "/users/{user_id}/reset-password",
    status_code=status.HTTP_204_NO_CONTENT,
    tags=["users"],
)
async def reset_user_password(
    user_id: uuid.UUID, payload: UserResetPasswordRequest, actor: CurrentActor
) -> None:
    await _require_write(
        actor,
        Permission.USER_MANAGE,
        action="user.password_reset",
        resource_type="user",
        resource_id=user_id,
    )
    await user_service.reset_password(
        actor=actor, user_id=user_id, password=payload.password
    )


@router.put("/users/{user_id}/roles", response_model=UserResponse, tags=["users"])
async def set_user_roles(
    user_id: uuid.UUID, payload: UserRolesRequest, actor: CurrentActor
) -> UserResponse:
    await _require_write(
        actor,
        Permission.USER_MANAGE,
        action="user.roles_changed",
        resource_type="user",
        resource_id=user_id,
    )
    view = await user_service.set_roles(
        actor=actor, user_id=user_id, role_ids=payload.role_ids
    )
    return _user_response(view)


# ------------------------------------------------------------------ 部门


@router.get("/departments", response_model=Page[DepartmentResponse], tags=["departments"])
async def list_departments(actor: CurrentActor) -> Page[DepartmentResponse]:
    await authorization.require_permission(actor, Permission.DEPARTMENT_MANAGE)
    departments = await department_service.list()
    return Page[DepartmentResponse](
        items=[
            DepartmentResponse.model_validate(d, from_attributes=True) for d in departments
        ],
        total=len(departments),
    )


@router.post(
    "/departments",
    response_model=DepartmentResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["departments"],
)
async def create_department(
    payload: DepartmentCreateRequest, actor: CurrentActor
) -> DepartmentResponse:
    await _require_write(
        actor,
        Permission.DEPARTMENT_MANAGE,
        action="department.created",
        resource_type="department",
        detail={"name": payload.name},
    )
    view = await department_service.create(
        actor=actor, name=payload.name, parent_id=payload.parent_id, sort=payload.sort
    )
    return DepartmentResponse.model_validate(view, from_attributes=True)


@router.patch("/departments/{department_id}", response_model=DepartmentResponse, tags=["departments"])
async def update_department(
    department_id: uuid.UUID, payload: DepartmentUpdateRequest, actor: CurrentActor
) -> DepartmentResponse:
    await _require_write(
        actor,
        Permission.DEPARTMENT_MANAGE,
        action="department.updated",
        resource_type="department",
        resource_id=department_id,
    )
    parent_id: uuid.UUID | None | Any = (
        payload.parent_id if "parent_id" in payload.model_fields_set else ...
    )
    view = await department_service.update(
        actor=actor,
        department_id=department_id,
        name=payload.name,
        parent_id=parent_id,
        sort=payload.sort,
    )
    return DepartmentResponse.model_validate(view, from_attributes=True)


@router.delete(
    "/departments/{department_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    tags=["departments"],
)
async def delete_department(department_id: uuid.UUID, actor: CurrentActor) -> None:
    await _require_write(
        actor,
        Permission.DEPARTMENT_MANAGE,
        action="department.deleted",
        resource_type="department",
        resource_id=department_id,
    )
    await department_service.delete(actor=actor, department_id=department_id)


# ------------------------------------------------------------------ 角色与权限点


@router.get("/permissions", response_model=Page[PermissionResponse], tags=["roles"])
async def list_permissions(actor: CurrentActor) -> Page[PermissionResponse]:
    await authorization.require_permission(actor, Permission.ROLE_MANAGE)
    permissions = await role_service.list_permissions()
    return Page[PermissionResponse](
        items=[
            PermissionResponse(
                id=p.id,
                code=p.code,
                name=p.name,
                resource_type=p.resource_type,
                action=p.action,
            )
            for p in permissions
        ],
        total=len(permissions),
    )


@router.get("/roles", response_model=Page[RoleResponse], tags=["roles"])
async def list_roles(actor: CurrentActor) -> Page[RoleResponse]:
    await authorization.require_permission(actor, Permission.ROLE_MANAGE)
    roles = await role_service.list_roles()
    return Page[RoleResponse](
        items=[RoleResponse.model_validate(r, from_attributes=True) for r in roles],
        total=len(roles),
    )


@router.post(
    "/roles",
    response_model=RoleResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["roles"],
)
async def create_role(payload: RoleCreateRequest, actor: CurrentActor) -> RoleResponse:
    await _require_write(
        actor,
        Permission.ROLE_MANAGE,
        action="role.created",
        resource_type="role",
        detail={"code": payload.code},
    )
    view = await role_service.create_role(
        actor=actor,
        code=payload.code,
        name=payload.name,
        permission_codes=payload.permission_codes,
    )
    return RoleResponse.model_validate(view, from_attributes=True)


@router.patch("/roles/{role_id}", response_model=RoleResponse, tags=["roles"])
async def update_role(
    role_id: uuid.UUID, payload: RoleUpdateRequest, actor: CurrentActor
) -> RoleResponse:
    await _require_write(
        actor,
        Permission.ROLE_MANAGE,
        action="role.updated",
        resource_type="role",
        resource_id=role_id,
    )
    view = await role_service.update_role(
        actor=actor, role_id=role_id, code=payload.code, name=payload.name
    )
    return RoleResponse.model_validate(view, from_attributes=True)


@router.delete("/roles/{role_id}", status_code=status.HTTP_204_NO_CONTENT, tags=["roles"])
async def delete_role(role_id: uuid.UUID, actor: CurrentActor) -> None:
    await _require_write(
        actor,
        Permission.ROLE_MANAGE,
        action="role.deleted",
        resource_type="role",
        resource_id=role_id,
    )
    await role_service.delete_role(actor=actor, role_id=role_id)


@router.put("/roles/{role_id}/permissions", response_model=RoleResponse, tags=["roles"])
async def set_role_permissions(
    role_id: uuid.UUID, payload: RolePermissionsRequest, actor: CurrentActor
) -> RoleResponse:
    await _require_write(
        actor,
        Permission.ROLE_MANAGE,
        action="role.permissions_changed",
        resource_type="role",
        resource_id=role_id,
    )
    view = await role_service.set_permissions(
        actor=actor, role_id=role_id, permission_codes=payload.permission_codes
    )
    return RoleResponse.model_validate(view, from_attributes=True)


# ------------------------------------------------------------------ API Key


@router.post(
    "/api-keys",
    response_model=ApiKeyCreateResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["api-keys"],
)
async def create_api_key(payload: ApiKeyCreateRequest, actor: CurrentActor) -> ApiKeyCreateResponse:
    await authorization.require_permission(actor, Permission.APIKEY_MANAGE)
    key, plaintext = await api_key_service.create(
        actor=actor,
        name=payload.name,
        scopes=payload.scopes,
        expires_in_days=payload.expires_in_days,
    )
    return ApiKeyCreateResponse(
        id=key.id,
        key_id=key.key_id,
        name=key.name,
        secret=plaintext,
        scopes=list(key.scopes or []),
        expires_at=key.expires_at,
    )


@router.get("/api-keys", response_model=Page[ApiKeyResponse], tags=["api-keys"])
async def list_api_keys(actor: CurrentActor) -> Page[ApiKeyResponse]:
    await authorization.require_permission(actor, Permission.APIKEY_MANAGE)
    keys = await api_key_service.list()
    return Page[ApiKeyResponse](
        items=[ApiKeyResponse.model_validate(k) for k in keys], total=len(keys)
    )


@router.delete("/api-keys/{key_id}", status_code=status.HTTP_204_NO_CONTENT, tags=["api-keys"])
async def disable_api_key(key_id: uuid.UUID, actor: CurrentActor) -> None:
    await authorization.require_permission(actor, Permission.APIKEY_MANAGE)
    await api_key_service.disable(actor=actor, key_id=key_id)


# ------------------------------------------------------------------ 凭据


@router.post(
    "/secrets",
    response_model=SecretResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["secrets"],
)
async def create_secret(payload: SecretCreateRequest, actor: CurrentActor) -> SecretResponse:
    await authorization.require_permission(actor, Permission.SECRET_MANAGE)
    view = await secret_service.create(
        actor=actor,
        code=payload.code,
        name=payload.name,
        category=payload.category,
        value=payload.value,
    )
    return SecretResponse.model_validate(view, from_attributes=True)


@router.get("/secrets", response_model=Page[SecretResponse], tags=["secrets"])
async def list_secrets(
    actor: CurrentActor,
    category: SecretCategory | None = Query(default=None),
) -> Page[SecretResponse]:
    await authorization.require_permission(actor, Permission.SECRET_MANAGE)
    views = await secret_service.list(category=category)
    return Page[SecretResponse](
        items=[SecretResponse.model_validate(v, from_attributes=True) for v in views],
        total=len(views),
    )


@router.post("/secrets/{reference}/rotate", response_model=SecretResponse, tags=["secrets"])
async def rotate_secret(
    reference: str, payload: SecretRotateRequest, actor: CurrentActor
) -> SecretResponse:
    await authorization.require_permission(actor, Permission.SECRET_MANAGE)
    view = await secret_service.rotate(actor=actor, reference=reference, value=payload.value)
    return SecretResponse.model_validate(view, from_attributes=True)


@router.patch("/secrets/{reference}", response_model=SecretResponse, tags=["secrets"])
async def update_secret(
    reference: str, payload: SecretUpdateRequest, actor: CurrentActor
) -> SecretResponse:
    await authorization.require_permission(actor, Permission.SECRET_MANAGE)
    view = await secret_service.update(
        actor=actor,
        reference=reference,
        name=payload.name,
        category=payload.category,
    )
    return SecretResponse.model_validate(view, from_attributes=True)


@router.get(
    "/secrets/{reference}/usages", response_model=SecretUsageResponse, tags=["secrets"]
)
async def get_secret_usages(reference: str, actor: CurrentActor) -> SecretUsageResponse:
    await authorization.require_permission(actor, Permission.SECRET_MANAGE)
    view = await secret_service.usages(reference=reference)
    return SecretUsageResponse(
        id=view.id,
        code=view.code,
        name=view.name,
        category=view.category,
        providers=[
            SecretProviderUsage(id=item.id, name=item.name) for item in view.providers
        ],
        tool_versions=[
            SecretToolVersionUsage(
                tool_id=item.tool_id,
                tool_code=item.tool_code,
                tool_name=item.tool_name,
                version_no=item.version_no,
                is_latest=item.is_latest,
            )
            for item in view.tool_versions
        ],
        total=view.total,
    )


@router.delete("/secrets/{reference}", status_code=status.HTTP_204_NO_CONTENT, tags=["secrets"])
async def disable_secret(reference: str, actor: CurrentActor) -> None:
    await authorization.require_permission(actor, Permission.SECRET_MANAGE)
    await secret_service.disable(actor=actor, reference=reference)


# ------------------------------------------------------------------ 审计


@router.get("/audit-logs", response_model=Page[AuditLogResponse], tags=["audit"])
async def list_audit_logs(
    actor: CurrentActor,
    page: CurrentPage,
    actor_id: uuid.UUID | None = None,
    resource_type: str | None = None,
    resource_id: uuid.UUID | None = None,
    action: str | None = None,
    start_at: datetime | None = None,
    end_at: datetime | None = None,
) -> Page[AuditLogResponse]:
    await authorization.require_permission(actor, Permission.AUDIT_READ)
    async with session_scope() as session:
        entries = await audit_service.list_entries(
            session,
            actor_id=actor_id,
            resource_type=resource_type,
            resource_id=resource_id,
            action=action,
            start_at=start_at,
            end_at=end_at,
            limit=page.limit,
            offset=page.offset,
        )
        total = await audit_service.count_entries(
            session,
            actor_id=actor_id,
            resource_type=resource_type,
            resource_id=resource_id,
            action=action,
            start_at=start_at,
            end_at=end_at,
        )
    return Page[AuditLogResponse](
        items=[AuditLogResponse.model_validate(e) for e in entries], total=total
    )
