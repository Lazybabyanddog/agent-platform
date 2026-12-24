"""模型配置台：供应商区域字段与连通性探测历史表

Revision ID: 0009_model_config_console
Revises: 0008_console_backfill
Create Date: 2026-11-23
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

from agent_platform.shared.metadata import metadata
from _legacy_rls import grant_app_role, tenant_policies
from _legacy_schema_ddl import create_legacy_tables

revision = "0009_model_config_console"
down_revision = "0008_console_backfill"
branch_labels = None
depends_on = None

SCHEMA = "catalog"


def upgrade() -> None:
    # 全新库重放时旧版 DDL 已含该列；已升级过的库走增量补齐。
    op.execute(f"alter table {SCHEMA}.model_provider add column if not exists region varchar(32)")

    create_legacy_tables(op, SCHEMA, ["model_probe"])

    for statement in grant_app_role(SCHEMA):
        op.execute(statement)
    for statement in tenant_policies(SCHEMA, ["model_probe"]):
        op.execute(statement)


def downgrade() -> None:
    op.drop_table("model_probe", schema=SCHEMA)
    op.drop_column("model_provider", "region", schema=SCHEMA)
