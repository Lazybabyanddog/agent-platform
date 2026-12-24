from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field

from agent_platform.contexts.platform.domain.enums import (
    ApiKeyStatus,
    AuditResult,
    SecretCategory,
    UserStatus,
)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class LoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    display_name: str
    actor_id: uuid.UUID
    permissions: list[str]
    roles: list[str] = []


class MeResponse(BaseModel):
    actor_id: uuid.UUID
    actor_type: str
    display_name: str | None
    permissions: list[str]
    roles: list[str]


class RoleBriefResponse(BaseModel):
    id: uuid.UUID
    code: str
    name: str


class UserCreateRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    display_name: str = Field(min_length=1, max_length=120)
    department_id: uuid.UUID | None = None
    role_codes: list[str] | None = None


class UserUpdateRequest(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=120)
    department_id: uuid.UUID | None = None
    status: UserStatus | None = None


class UserResetPasswordRequest(BaseModel):
    password: str = Field(min_length=8, max_length=128)


class UserRolesRequest(BaseModel):
    role_ids: list[uuid.UUID]


class UserResponse(BaseModel):
    id: uuid.UUID
    email: str
    display_name: str
    department_id: uuid.UUID | None
    status: UserStatus
    roles: list[RoleBriefResponse]
    created_at: datetime


class DepartmentCreateRequest(BaseModel):
    parent_id: uuid.UUID | None = None
    name: str = Field(min_length=1, max_length=120)
    sort: int = 0


class DepartmentUpdateRequest(BaseModel):
    parent_id: uuid.UUID | None = None
    name: str | None = Field(default=None, min_length=1, max_length=120)
    sort: int | None = None


class DepartmentResponse(BaseModel):
    id: uuid.UUID
    parent_id: uuid.UUID | None
    name: str
    sort: int
    created_at: datetime


class PermissionResponse(BaseModel):
    id: uuid.UUID
    code: str
    name: str
    resource_type: str
    action: str


class RoleCreateRequest(BaseModel):
    code: str = Field(min_length=2, max_length=64, pattern=r"^[a-z0-9][a-z0-9_-]*$")
    name: str = Field(min_length=1, max_length=120)
    permission_codes: list[str] = Field(default_factory=list)


class RoleUpdateRequest(BaseModel):
    code: str | None = Field(
        default=None, min_length=2, max_length=64, pattern=r"^[a-z0-9][a-z0-9_-]*$"
    )
    name: str | None = Field(default=None, min_length=1, max_length=120)


class RolePermissionsRequest(BaseModel):
    permission_codes: list[str]


class RoleResponse(BaseModel):
    id: uuid.UUID
    code: str
    name: str
    builtin: bool
    permissions: list[str]
    member_count: int
    created_at: datetime


class ApiKeyCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    scopes: list[str] = Field(default_factory=list)
    expires_in_days: int | None = Field(default=None, ge=1, le=3650)


class ApiKeyCreateResponse(BaseModel):
    id: uuid.UUID
    key_id: str
    name: str
    secret: str
    scopes: list[str]
    expires_at: datetime | None


class ApiKeyResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    key_id: str
    name: str
    scopes: list[str]
    status: ApiKeyStatus
    expires_at: datetime | None
    last_used_at: datetime | None
    created_at: datetime


class SecretCreateRequest(BaseModel):
    code: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$")
    name: str = Field(min_length=1, max_length=120)
    category: SecretCategory
    value: str = Field(min_length=1)


class SecretUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    category: SecretCategory | None = None


class SecretRotateRequest(BaseModel):
    value: str = Field(min_length=1)


class SecretResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    code: str
    name: str
    category: SecretCategory | None
    backend: str
    status: str
    key_version: int
    masked: str
    created_at: datetime


class SecretProviderUsage(BaseModel):
    id: uuid.UUID
    name: str


class SecretToolVersionUsage(BaseModel):
    tool_id: uuid.UUID
    tool_code: str
    tool_name: str
    version_no: int
    is_latest: bool


class SecretUsageResponse(BaseModel):
    id: uuid.UUID
    code: str
    name: str
    category: SecretCategory | None
    providers: list[SecretProviderUsage]
    tool_versions: list[SecretToolVersionUsage]
    total: int


class AuditLogResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    actor_type: str
    actor_id: uuid.UUID | None
    action: str
    resource_type: str
    resource_id: uuid.UUID | None
    result: AuditResult
    detail: dict | None
    trace_id: str | None
    created_at: datetime


class Page[T](BaseModel):
    items: list[T]
    total: int
