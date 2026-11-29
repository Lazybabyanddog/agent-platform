from __future__ import annotations

from enum import StrEnum


class TenantStatus(StrEnum):
    ACTIVE = "ACTIVE"
    SUSPENDED = "SUSPENDED"


class UserStatus(StrEnum):
    ACTIVE = "ACTIVE"
    DISABLED = "DISABLED"


class MembershipStatus(StrEnum):
    ACTIVE = "ACTIVE"
    DISABLED = "DISABLED"


class ApiKeyStatus(StrEnum):
    ACTIVE = "ACTIVE"
    DISABLED = "DISABLED"


class SecretStatus(StrEnum):
    ACTIVE = "ACTIVE"
    DISABLED = "DISABLED"


class SecretCategory(StrEnum):
    """凭据用途分类：模型供应商密钥与工具（含 MCP）密钥不可混用。"""

    LLM = "llm"
    MCP = "mcp"


class SecretUse(StrEnum):
    """凭据的使用域，校验时映射为允许的 SecretCategory。"""

    MODEL = "model"
    TOOL = "tool"


SECRET_USE_CATEGORY: dict[SecretUse, SecretCategory] = {
    SecretUse.MODEL: SecretCategory.LLM,
    SecretUse.TOOL: SecretCategory.MCP,
}


class AuditResult(StrEnum):
    SUCCESS = "SUCCESS"
    FAILURE = "FAILURE"


class GrantSubjectType(StrEnum):
    USER = "USER"
    ROLE = "ROLE"
    TENANT = "TENANT"


class ActorType(StrEnum):
    USER = "USER"
    API_KEY = "API_KEY"
    SYSTEM = "SYSTEM"


class OutboxStatus(StrEnum):
    PENDING = "PENDING"
    SENT = "SENT"
    FAILED = "FAILED"
