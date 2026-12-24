"""agent schema: Agent、不可变版本快照、版本绑定、发布记录与发布指针

Revision ID: 0003_agent
Revises: 0002_catalog
Create Date: 2026-11-23
"""

from __future__ import annotations

from alembic import op

from agent_platform.shared.metadata import metadata
from _legacy_rls import grant_app_role, tenant_policies
from _legacy_schema_ddl import LEGACY_SCHEMA_DDL

revision = "0003_agent"
down_revision = "0002_catalog"
branch_labels = None
depends_on = None

SCHEMA = "agent"

TABLES = [
    "agent",
    "agent_version",
    "agent_version_binding",
    "agent_release",
    "agent_release_pointer",
]

TENANT_TABLES = TABLES

# 旧版 agent 表（租户结构）的最小建表语句：当前模型已无 tenant_id 列，
# 全新库重放到此处时需先建出旧结构，再由 0023 丢弃重建。

# 快照、绑定与发布记录一经写入不可修改：应用角色没有 update/delete 权限
APPEND_ONLY_TABLES = [
    "agent_version",
    "agent_version_binding",
    "agent_release",
]


def upgrade() -> None:
    op.execute(f"create schema if not exists {SCHEMA}")
    for ddl in LEGACY_SCHEMA_DDL[SCHEMA]:
        op.execute(ddl)

    for statement in grant_app_role(SCHEMA, append_only_tables=APPEND_ONLY_TABLES):
        op.execute(statement)

    for statement in tenant_policies(SCHEMA, TENANT_TABLES):
        op.execute(statement)


def downgrade() -> None:
    op.execute(f"drop schema if exists {SCHEMA} cascade")
