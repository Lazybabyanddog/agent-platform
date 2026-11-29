"""会话删除：deleted_at 墓碑，会话标识唯一性改为只约束未删除行

Revision ID: 0014_session_delete
Revises: 0013_llm_call_tool_count
Create Date: 2026-11-25
"""

from __future__ import annotations

from alembic import op

revision = "0014_session_delete"
down_revision = "0013_llm_call_tool_count"
branch_labels = None
depends_on = None

SCHEMA = "execution"


def upgrade() -> None:
    # 全部用 if (not) exists：0003 的 create_all 在全新库上已经按最新 metadata 建好，
    # 这里对已升级过的库做增量补齐。
    op.execute(
        f"alter table {SCHEMA}.execution_session add column if not exists deleted_at timestamptz"
    )
    # 墓碑行不占用会话标识：删除后同一标识可立即复用。
    op.execute(
        f"alter table {SCHEMA}.execution_session "
        f"drop constraint if exists uq_execution_session_scope"
    )
    op.execute(
        f"create unique index if not exists uq_execution_session_scope_active "
        f"on {SCHEMA}.execution_session (tenant_id, agent_id, env, kind, session_key) "
        f"where deleted_at is null"
    )
    # 清理进程按墓碑时间扫描，部分索引让扫描量只与待回收会话数相关。
    op.execute(
        f"create index if not exists ix_execution_session_deleted_at "
        f"on {SCHEMA}.execution_session (deleted_at) where deleted_at is not null"
    )


def downgrade() -> None:
    op.execute(f"drop index if exists {SCHEMA}.uq_execution_session_scope_active")
    op.execute(f"drop index if exists {SCHEMA}.ix_execution_session_deleted_at")
    # 先重建全量唯一约束再删列：存在墓碑与新会话共用同一标识时，
    # 这里会以唯一冲突直接失败，而不是静默丢掉删除标记。
    op.execute(
        f"alter table {SCHEMA}.execution_session "
        f"add constraint uq_execution_session_scope "
        f"unique (tenant_id, agent_id, env, kind, session_key)"
    )
    op.execute(f"alter table {SCHEMA}.execution_session drop column if exists deleted_at")
