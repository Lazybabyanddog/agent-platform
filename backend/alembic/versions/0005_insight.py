"""insight schema: llm_call、tool_call 与正文留存开关

Revision ID: 0005_insight
Revises: 0004_execution
Create Date: 2026-11-23
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

from agent_platform.shared.metadata import metadata
from _legacy_rls import grant_app_role, tenant_policies
from _legacy_schema_ddl import LEGACY_SCHEMA_DDL

revision = "0005_insight"
down_revision = "0004_execution"
branch_labels = None
depends_on = None

SCHEMA = "insight"

TABLES = ["llm_call", "tool_call"]

# 调用记录只追加，不允许改写历史轨迹
APPEND_ONLY_TABLES = TABLES


def upgrade() -> None:
    op.execute(
        "alter table platform.tenant add column if not exists content_retention_enabled "
        "boolean not null default false"
    )

    op.execute(f"create schema if not exists {SCHEMA}")
    for ddl in LEGACY_SCHEMA_DDL[SCHEMA]:
        op.execute(ddl)

    for statement in grant_app_role(SCHEMA, append_only_tables=APPEND_ONLY_TABLES):
        op.execute(statement)

    for statement in tenant_policies(SCHEMA, TABLES):
        op.execute(statement)


def downgrade() -> None:
    op.execute(f"drop schema if exists {SCHEMA} cascade")
    op.drop_column("tenant", "content_retention_enabled", schema="platform")
