"""Skill 注册表：catalog.skill、skill_version 与 skill_grant

Revision ID: 0021_skill_registry
Revises: 0020_run_metric_bucket
Create Date: 2026-12-23

无数据回填：Skill 版本不可变，不回写任何历史快照。
回滚直接删除三张表即可（都不被已有表的外键引用）。
"""

from __future__ import annotations

from alembic import op

from agent_platform.shared.metadata import metadata
from agent_platform.shared.rls import grant_app_role, tenant_policies

revision = "0021_skill_registry"
down_revision = "0020_run_metric_bucket"
branch_labels = None
depends_on = None

SCHEMA = "catalog"
TABLES = ["skill", "skill_version", "skill_grant"]


def upgrade() -> None:
    bind = op.get_bind()
    metadata.create_all(bind, tables=[metadata.tables[f"{SCHEMA}.{name}"] for name in TABLES])

    for statement in grant_app_role(SCHEMA):
        op.execute(statement)
    for statement in tenant_policies(SCHEMA, TABLES):
        op.execute(statement)


def downgrade() -> None:
    # 先删子表（skill_version / skill_grant 有外键指向 skill）
    op.execute(f"drop table if exists {SCHEMA}.skill_grant")
    op.execute(f"drop table if exists {SCHEMA}.skill_version")
    op.execute(f"drop table if exists {SCHEMA}.skill")
