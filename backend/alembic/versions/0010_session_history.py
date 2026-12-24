"""调试台会话历史：会话可辨识元数据与归属

Revision ID: 0010_session_history
Revises: 0009_model_config_console
Create Date: 2026-11-24
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0010_session_history"
down_revision = "0009_model_config_console"
branch_labels = None
depends_on = None

SCHEMA = "execution"


def upgrade() -> None:
    # 全新库重放时旧版 DDL 已含这些列；已升级过的库走增量补齐。
    op.execute(
        f"alter table {SCHEMA}.execution_session add column if not exists title varchar(120)"
    )
    op.execute(
        f"alter table {SCHEMA}.execution_session "
        "add column if not exists turn_count integer not null default 0"
    )
    op.execute(
        f"alter table {SCHEMA}.execution_session add column if not exists created_by uuid"
    )
    op.execute(
        "create index if not exists ix_execution_session_tenant_agent_owner_active "
        f"on {SCHEMA}.execution_session (tenant_id, agent_id, kind, created_by, last_active_at)"
    )


def downgrade() -> None:
    op.drop_index(
        "ix_execution_session_tenant_agent_owner_active",
        table_name="execution_session",
        schema=SCHEMA,
    )
    op.drop_column("execution_session", "created_by", schema=SCHEMA)
    op.drop_column("execution_session", "turn_count", schema=SCHEMA)
    op.drop_column("execution_session", "title", schema=SCHEMA)
