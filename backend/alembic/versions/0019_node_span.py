"""执行链路：insight.node_span 节点 span 表

Revision ID: 0019_node_span
Revises: 0018_async_run
Create Date: 2026-12-08

节点 span 需要收尾更新（写 ended_at/latency_ms），因此不按只追加表收权；
租户隔离沿用 insight schema 的既有策略写法。
"""

from __future__ import annotations

from alembic import op

from agent_platform.shared.metadata import metadata
from agent_platform.shared.rls import grant_app_role, tenant_policies

revision = "0019_node_span"
down_revision = "0018_async_run"
branch_labels = None
depends_on = None

SCHEMA = "insight"

TABLES = ["node_span"]


def upgrade() -> None:
    bind = op.get_bind()
    metadata.create_all(bind, tables=[metadata.tables[f"{SCHEMA}.{name}"] for name in TABLES])

    for statement in grant_app_role(SCHEMA):
        op.execute(statement)

    for statement in tenant_policies(SCHEMA, TABLES):
        op.execute(statement)


def downgrade() -> None:
    op.execute(f"drop table if exists {SCHEMA}.node_span")
