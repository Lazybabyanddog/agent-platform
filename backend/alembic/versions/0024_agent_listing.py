"""Agent 广场上架状态与可见范围

Revision ID: 0024_agent_listing
Revises: 0023_drop_tenancy_org_rbac
Create Date: 2026-12-23

新增两张表，不触碰 agent / 发布相关表，历史 Agent 默认未上架（listed=false）。
"""

from __future__ import annotations

from _legacy_rls import grant_app_role
from alembic import op

revision = "0024_agent_listing"
down_revision = "0023_drop_tenancy_org_rbac"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        create table agent.agent_listing (
            agent_id uuid not null,
            listed boolean not null default false,
            listed_at timestamptz,
            listed_by uuid,
            updated_at timestamptz not null,
            constraint pk_agent_listing primary key (agent_id),
            constraint fk_agent_listing_agent_id_agent
                foreign key (agent_id) references agent.agent (id) on delete cascade
        )
        """
    )
    op.execute(
        """
        create table agent.agent_listing_access (
            listing_agent_id uuid not null,
            subject_type varchar(32) not null,
            subject_id uuid not null,
            constraint pk_agent_listing_access
                primary key (listing_agent_id, subject_type, subject_id),
            constraint fk_agent_listing_access_listing_agent_id_agent_listing
                foreign key (listing_agent_id) references agent.agent_listing (agent_id) on delete cascade
        )
        """
    )
    for statement in grant_app_role("agent"):
        op.execute(statement)


def downgrade() -> None:
    op.execute("drop table if exists agent.agent_listing_access")
    op.execute("drop table if exists agent.agent_listing")
