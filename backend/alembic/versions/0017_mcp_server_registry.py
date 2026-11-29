"""MCP 接入点登记与探活：新增两张表，工具增加来源接入点

Revision ID: 0017_mcp_server_registry
Revises: 0016_secret_code_category
Create Date: 2026-11-29

设计文档写的是 `0016_mcp_server_registry`，但 `0016_secret_code_category` 已占用该
revision 并成为 head，因此本迁移顺延为 `0017`，`down_revision` 指向它。

回滚前提：`tool.mcp_server_id` 只是来源标记，删列不触碰任何版本契约；
先删列再删表，避免外键悬空。
"""

from __future__ import annotations

from alembic import op

from agent_platform.shared.metadata import metadata
from agent_platform.shared.rls import grant_app_role, tenant_policies

revision = "0017_mcp_server_registry"
down_revision = "0016_secret_code_category"
branch_labels = None
depends_on = None

SCHEMA = "catalog"
TABLES = ["mcp_server", "mcp_server_probe"]
TENANT_TABLES = ["mcp_server", "mcp_server_probe"]
# 探活结论只追加：update/delete 从应用角色收回。
APPEND_ONLY_TABLES = ["mcp_server_probe"]
FK_NAME = "fk_tool_mcp_server_id"


def upgrade() -> None:
    # 全新库已按最新 metadata 通过 create_all 建好，这里对已升级过的库做增量补齐。
    bind = op.get_bind()
    metadata.create_all(bind, tables=[metadata.tables[f"{SCHEMA}.{name}"] for name in TABLES])

    # 存量工具没有来源接入点：列可空，导入之外的路径不会写它，行为不变。
    op.execute(f"alter table {SCHEMA}.tool add column if not exists mcp_server_id uuid")
    op.execute(
        "do $$ begin "
        f"  if not exists (select 1 from pg_constraint where conname = '{FK_NAME}') then "
        f"    alter table {SCHEMA}.tool add constraint {FK_NAME} "
        f"    foreign key (mcp_server_id) references {SCHEMA}.mcp_server (id) on delete set null; "
        "  end if; "
        "end $$"
    )
    op.execute(
        f"create index if not exists ix_tool_mcp_server_id on {SCHEMA}.tool (mcp_server_id)"
    )

    for statement in grant_app_role(SCHEMA, append_only_tables=APPEND_ONLY_TABLES):
        op.execute(statement)
    for statement in tenant_policies(SCHEMA, TENANT_TABLES):
        op.execute(statement)


def downgrade() -> None:
    # 先删列再删表：反过来的话 tool.mcp_server_id 会因表消失而悬空。
    op.execute(f"drop index if exists {SCHEMA}.ix_tool_mcp_server_id")
    op.execute(f"alter table {SCHEMA}.tool drop constraint if exists {FK_NAME}")
    op.execute(f"alter table {SCHEMA}.tool drop column if exists mcp_server_id")
    op.execute(f"drop table if exists {SCHEMA}.mcp_server_probe")
    op.execute(f"drop table if exists {SCHEMA}.mcp_server")
