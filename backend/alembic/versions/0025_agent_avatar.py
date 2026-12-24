"""Agent 内置广场头像键。

Revision ID: 0025_agent_avatar
Revises: 0024_agent_listing
Create Date: 2026-12-23
"""

from alembic import op

revision = "0025_agent_avatar"
down_revision = "0024_agent_listing"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("alter table agent.agent add column avatar_key varchar(32) null")


def downgrade() -> None:
    op.execute("alter table agent.agent drop column if exists avatar_key")
