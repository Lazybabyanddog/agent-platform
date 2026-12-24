"""异步执行：run 状态机与租约字段、worker_instance 表

Revision ID: 0018_async_run
Revises: 0017_mcp_server_registry
Create Date: 2026-12-08

worker_instance 是平台级资源（Worker Pool 跨租户共享），不按租户隔离、不套 RLS。
run / execution_session 已套 RLS，加列自动受既有策略覆盖。
"""

from __future__ import annotations

from alembic import op

from agent_platform.shared.metadata import metadata
from _legacy_rls import grant_app_role
from _legacy_schema_ddl import create_legacy_tables

revision = "0018_async_run"
down_revision = "0017_mcp_server_registry"
branch_labels = None
depends_on = None

SCHEMA = "execution"

RUN_COLUMNS = [
    ("worker_id", "varchar(128)"),
    ("attempt_no", "integer not null default 0"),
    ("lease_expires_at", "timestamptz"),
    ("heartbeat_at", "timestamptz"),
    ("cancel_requested_at", "timestamptz"),
    ("cancel_reason", "varchar(256)"),
    ("queued_at", "timestamptz"),
    ("dispatched_at", "timestamptz"),
]


def upgrade() -> None:
    for column, ddl in RUN_COLUMNS:
        op.execute(f"alter table {SCHEMA}.run add column if not exists {column} {ddl}")

    op.execute(
        f"alter table {SCHEMA}.execution_session "
        "add column if not exists lease_expires_at timestamptz"
    )
    op.execute(
        f"alter table {SCHEMA}.execution_session "
        "add column if not exists heartbeat_at timestamptz"
    )

    bind = op.get_bind()
    create_legacy_tables(op, SCHEMA, ["worker_instance"])
    for statement in grant_app_role(SCHEMA):
        op.execute(statement)


def downgrade() -> None:
    op.execute(f"drop table if exists {SCHEMA}.worker_instance")
    for column, _ddl in RUN_COLUMNS:
        op.execute(f"alter table {SCHEMA}.run drop column if exists {column}")
    op.execute(
        f"alter table {SCHEMA}.execution_session drop column if exists lease_expires_at"
    )
    op.execute(
        f"alter table {SCHEMA}.execution_session drop column if exists heartbeat_at"
    )
