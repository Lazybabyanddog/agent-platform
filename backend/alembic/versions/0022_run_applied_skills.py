"""执行记录保存本次应用的 Skill：execution.run.applied_skills

Revision ID: 0022_run_applied_skills
Revises: 0021_skill_registry
Create Date: 2026-12-23

只新增可空列，历史运行保持 NULL（按「未应用 Skill」读取），不需要回填。
"""

from __future__ import annotations

from alembic import op

revision = "0022_run_applied_skills"
down_revision = "0021_skill_registry"
branch_labels = None
depends_on = None

SCHEMA = "execution"


def upgrade() -> None:
    op.execute(
        f"alter table {SCHEMA}.run add column if not exists applied_skills "
        "jsonb null"
    )


def downgrade() -> None:
    op.execute(f"alter table {SCHEMA}.run drop column if exists applied_skills")
