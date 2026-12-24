"""执行运行增加受限评估归属：execution.run.evaluation_owner_id / evaluation_unit_id

Revision ID: 0027_run_evaluation_owner
Revises: 0026_evaluation_catalog
Create Date: 2026-12-24

只新增可空列与索引，历史运行保持 NULL（按普通正式调用读取），无需回填。
评估表尚在后续迁移中创建，因此此处不加物理外键，归属写入由评估域服务约束。
"""

from __future__ import annotations

from alembic import op

revision = "0027_run_evaluation_owner"
down_revision = "0026_evaluation_catalog"
branch_labels = None
depends_on = None

SCHEMA = "execution"


def upgrade() -> None:
    op.execute(
        f"alter table {SCHEMA}.run add column if not exists evaluation_owner_id uuid null"
    )
    op.execute(
        f"alter table {SCHEMA}.run add column if not exists evaluation_unit_id uuid null"
    )
    op.execute(
        f"create index if not exists ix_run_evaluation_owner_id "
        f"on {SCHEMA}.run (evaluation_owner_id)"
    )
    op.execute(
        f"create index if not exists ix_run_evaluation_unit_id "
        f"on {SCHEMA}.run (evaluation_unit_id)"
    )


def downgrade() -> None:
    op.execute(f"drop index if exists {SCHEMA}.ix_run_evaluation_unit_id")
    op.execute(f"drop index if exists {SCHEMA}.ix_run_evaluation_owner_id")
    op.execute(f"alter table {SCHEMA}.run drop column if exists evaluation_unit_id")
    op.execute(f"alter table {SCHEMA}.run drop column if exists evaluation_owner_id")
