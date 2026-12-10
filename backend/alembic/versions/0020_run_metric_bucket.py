"""指标趋势：insight.run_metric_bucket 预聚合桶

Revision ID: 0020_run_metric_bucket
Revises: 0019_node_span
Create Date: 2026-12-08

聚合桶会被定时任务重算覆盖，因此按可更新表收权；租户策略与其他 insight 表一致。
"""

from __future__ import annotations

from alembic import op

from agent_platform.shared.metadata import metadata
from agent_platform.shared.rls import grant_app_role, tenant_policies

revision = "0020_run_metric_bucket"
down_revision = "0019_node_span"
branch_labels = None
depends_on = None

SCHEMA = "insight"

TABLES = ["run_metric_bucket"]


def upgrade() -> None:
    bind = op.get_bind()
    metadata.create_all(bind, tables=[metadata.tables[f"{SCHEMA}.{name}"] for name in TABLES])

    for statement in grant_app_role(SCHEMA):
        op.execute(statement)

    for statement in tenant_policies(SCHEMA, TABLES):
        op.execute(statement)


def downgrade() -> None:
    op.execute(f"drop table if exists {SCHEMA}.run_metric_bucket")
