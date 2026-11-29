"""工具删除：deleted_at 墓碑，编码唯一性改为只约束未删除行

Revision ID: 0015_tool_delete
Revises: 0014_session_delete
Create Date: 2026-11-28

回滚前提：先确认不存在「墓碑 + 同编码新行」共存的租户。
否则重建全量唯一约束会失败——这是期望的显式暴露，而不是静默丢掉删除标记。
"""

from __future__ import annotations

from alembic import op

revision = "0015_tool_delete"
down_revision = "0014_session_delete"
branch_labels = None
depends_on = None

SCHEMA = "catalog"


def upgrade() -> None:
    # 全部用 if (not) exists：全新库已按最新 metadata 通过 create_all 建好，
    # 这里对已升级过的库做增量补齐。
    op.execute(f"alter table {SCHEMA}.tool add column if not exists deleted_at timestamptz")
    # 墓碑行不占用编码：删除后同一 code 可立即复用。
    op.execute(f"alter table {SCHEMA}.tool drop constraint if exists uq_tool_tenant_id_code")
    op.execute(
        f"create unique index if not exists uq_tool_tenant_id_code_active "
        f"on {SCHEMA}.tool (tenant_id, code) where deleted_at is null"
    )
    op.execute(
        f"create index if not exists ix_tool_deleted_at "
        f"on {SCHEMA}.tool (deleted_at) where deleted_at is not null"
    )


def downgrade() -> None:
    op.execute(f"drop index if exists {SCHEMA}.ix_tool_deleted_at")
    op.execute(f"drop index if exists {SCHEMA}.uq_tool_tenant_id_code_active")
    # 先重建全量唯一约束再删列：若墓碑与新行共用同一编码，这里会以唯一冲突
    # 直接失败，而不是静默丢掉删除标记。
    op.execute(
        f"alter table {SCHEMA}.tool "
        f"add constraint uq_tool_tenant_id_code unique (tenant_id, code)"
    )
    op.execute(f"alter table {SCHEMA}.tool drop column if exists deleted_at")
