"""catalog schema: 供应商/模型、Prompt 与版本、工具与版本、工具授权

Revision ID: 0002_catalog
Revises: 0001_platform
Create Date: 2026-11-22
"""

from __future__ import annotations

from alembic import op

from agent_platform.shared.metadata import metadata
from _legacy_rls import grant_app_role, tenant_policies
from _legacy_schema_ddl import LEGACY_SCHEMA_DDL

revision = "0002_catalog"
down_revision = "0001_platform"
branch_labels = None
depends_on = None

SCHEMA = "catalog"

# 旧版 catalog 表（租户结构）的最小建表语句：当前模型已无 tenant_id 列，
# 全新库重放到此处时需先建出旧结构，再由 0023 丢弃重建。

TABLES = [
    "model_provider",
    "model",
    "prompt",
    "prompt_version",
    "tool",
    "tool_version",
    "tool_grant",
]

TENANT_TABLES = [
    "model",
    "prompt",
    "prompt_version",
    "tool",
    "tool_version",
    "tool_grant",
]


def upgrade() -> None:
    op.execute(f"create schema if not exists {SCHEMA}")
    for ddl in LEGACY_SCHEMA_DDL[SCHEMA]:
        op.execute(ddl)

    for statement in grant_app_role(SCHEMA):
        op.execute(statement)

    # 供应商允许平台级共享行（tenant_id IS NULL）
    for statement in tenant_policies(SCHEMA, ["model_provider"], allow_platform_rows=True):
        op.execute(statement)
    for statement in tenant_policies(SCHEMA, TENANT_TABLES):
        op.execute(statement)


def downgrade() -> None:
    op.execute(f"drop schema if exists {SCHEMA} cascade")
