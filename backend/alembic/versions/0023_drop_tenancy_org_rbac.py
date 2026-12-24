"""去掉租户体系，加入部门与全局 RBAC

Revision ID: 0023_drop_tenancy_org_rbac
Revises: 0022_run_applied_skills
Create Date: 2026-12-23

本迁移不可逆：仅存在开发数据，升级时丢弃全部旧业务表，再按当前模型重建为
单组织结构（无 RLS、无 tenant_id，新增 platform.department 与用户部门归属），
种子数据由 bootstrap 重建。对空库与任意旧版本均可升级到同一终态。
"""

from __future__ import annotations

from alembic import op

from _0023_expected_ddl import EXPECTED_DDL
from _legacy_rls import grant_app_role

revision = "0023_drop_tenancy_org_rbac"
down_revision = "0022_run_applied_skills"
branch_labels = None
depends_on = None

# 旧结构遗留的 schema：按依赖顺序删除
SCHEMAS = ("agent", "catalog", "execution", "insight", "platform")

# 追加型表：应用角色只读，不允许 update/delete
APPEND_ONLY_TABLES: dict[str, list[str]] = {
    "agent": ["agent_version", "agent_version_binding", "agent_release"],
    "catalog": ["mcp_server_probe"],
    "execution": ["execution_event", "checkpoint_ref"],
    "insight": ["llm_call", "tool_call"],
    "platform": ["audit_log"],
}


def split_statements(block: str) -> list[str]:
    """按语句结束符拆分 DDL 块（DDL 中不含分号字面量与函数体）。"""
    return [part.strip() for part in block.split(";") if part.strip()]


def upgrade() -> None:
    # 1) 丢弃旧租户/RLS 结构（含全部开发数据）
    for schema in SCHEMAS:
        op.execute(f"drop schema if exists {schema} cascade")

    # 2) 按当前模型重建单组织结构
    for schema in SCHEMAS:
        op.execute(f"create schema if not exists {schema}")
        for block in EXPECTED_DDL[schema]:
            # 每个块包含一个建表语句与紧随其后的索引语句；asyncpg 不允许单条
            # 预编译语句含多条命令，只能按分号拆开逐条执行。
            for statement in split_statements(block):
                op.execute(statement)

    # 3) 应用角色授权：读写全部表，追加型表收回 update/delete
    for schema in SCHEMAS:
        for statement in grant_app_role(
            schema, append_only_tables=APPEND_ONLY_TABLES.get(schema)
        ):
            op.execute(statement)

    # 4) 移除不再存在的租户权限点（以防有残留）
    op.execute(
        "delete from platform.permission "
        "where code in ('tenant:manage', 'tenant:read', 'grant:manage')"
    )


def downgrade() -> None:
    raise RuntimeError(
        "replace-tenancy-with-org-rbac 是不可逆结构变更；仅存在开发数据，请重建数据库后切回上一提交。"
    )
