"""权限点常量。格式固定为 ``<resource_type>:<action>``。"""

from __future__ import annotations

from enum import StrEnum


class Permission(StrEnum):
    USER_MANAGE = "user:manage"
    DEPARTMENT_MANAGE = "department:manage"
    ROLE_MANAGE = "role:manage"
    WORKER_MANAGE = "worker:manage"

    AGENT_READ = "agent:read"
    AGENT_MANAGE = "agent:manage"
    AGENT_PUBLISH = "agent:publish"
    AGENT_INVOKE = "agent:invoke"

    MODEL_READ = "model:read"
    MODEL_MANAGE = "model:manage"

    PROMPT_READ = "prompt:read"
    PROMPT_MANAGE = "prompt:manage"

    TOOL_READ = "tool:read"
    TOOL_MANAGE = "tool:manage"

    SKILL_READ = "skill:read"
    SKILL_MANAGE = "skill:manage"

    SECRET_MANAGE = "secret:manage"
    APIKEY_MANAGE = "apikey:manage"
    AUDIT_READ = "audit:read"

    RUN_READ = "run:read"
    RUN_DELETE = "run:delete"
    INSIGHT_READ_CONTENT = "insight:read_content"

    EVALUATION_READ = "evaluation:read"
    EVALUATION_DATASET_MANAGE = "evaluation:dataset:manage"
    EVALUATION_SCORER_MANAGE = "evaluation:scorer:manage"
    EVALUATION_RUN_MANAGE = "evaluation:run:manage"
    EVALUATION_REVIEW = "evaluation:review"


ROLE_ADMIN = "admin"
ROLE_MEMBER = "member"

# 内置角色 -> 权限点
BUILTIN_ROLE_PERMISSIONS: dict[str, list[str]] = {
    ROLE_ADMIN: [p.value for p in Permission],
    ROLE_MEMBER: [
        Permission.AGENT_READ.value,
        Permission.AGENT_INVOKE.value,
        Permission.MODEL_READ.value,
        Permission.PROMPT_READ.value,
        Permission.TOOL_READ.value,
        Permission.SKILL_READ.value,
        Permission.RUN_READ.value,
        Permission.RUN_DELETE.value,
    ],
}
