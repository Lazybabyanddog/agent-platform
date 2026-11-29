"""凭据编码与分类：code 唯一标识，category 区分大模型与工具

Revision ID: 0016_secret_code_category
Revises: 0015_tool_delete
Create Date: 2026-11-28

回填前提：存量凭据的 name 已被接口正则限成 [A-Za-z0-9_.-]{1,120}，
因此 code = name 不会产生清洗工作，也不会撞唯一约束。

分类回填只覆盖「当前仍被引用」的凭据：先按模型供应商引用置 llm，再按工具
版本契约里的凭据引用置 mcp。两处都引用的回退为未分类，避免制造错误分类。
回滚只删列：密文与轮换历史不受影响。
"""

from __future__ import annotations

from alembic import op

revision = "0016_secret_code_category"
down_revision = "0015_tool_delete"
branch_labels = None
depends_on = None

SCHEMA = "platform"
CONSTRAINT = "uq_secret_ref_tenant_code"


def upgrade() -> None:
    # 全新库已按最新 metadata 通过 create_all 建好，这里对已升级过的库做增量补齐。
    op.execute(f"alter table {SCHEMA}.secret_ref add column if not exists code varchar(64)")
    op.execute(f"alter table {SCHEMA}.secret_ref add column if not exists category varchar(16)")
    op.execute(f"update {SCHEMA}.secret_ref set code = name where code is null")

    # 供应商持有的凭据只可能是大模型用途。
    op.execute(
        f"update {SCHEMA}.secret_ref s set category = 'llm' "
        f"where s.category is null and exists ("
        f"  select 1 from catalog.model_provider p where p.secret_ref_id = s.id)"
    )
    # 工具版本契约里以 secret_ref_id 声明引用的，只可能是工具用途。
    op.execute(
        f"update {SCHEMA}.secret_ref s set category = 'mcp' "
        f"where s.category is null and exists ("
        f"  select 1 from catalog.tool_version v "
        f"  where v.spec -> 'auth' ->> 'secret_ref_id' = s.id::text)"
    )
    # 两个域都引用的无法判定用途，保持未分类，由使用方补录。
    op.execute(
        f"update {SCHEMA}.secret_ref s set category = null "
        f"where exists (select 1 from catalog.model_provider p where p.secret_ref_id = s.id) "
        f"  and exists (select 1 from catalog.tool_version v "
        f"           where v.spec -> 'auth' ->> 'secret_ref_id' = s.id::text)"
    )

    op.execute(f"alter table {SCHEMA}.secret_ref alter column code set not null")
    op.execute(
        "do $$ begin "
        f"  if not exists (select 1 from pg_constraint where conname = '{CONSTRAINT}') then "
        f"    alter table {SCHEMA}.secret_ref "
        f"    add constraint {CONSTRAINT} unique (tenant_id, code); "
        "  end if; "
        "end $$"
    )


def downgrade() -> None:
    op.execute(f"alter table {SCHEMA}.secret_ref drop constraint if exists {CONSTRAINT}")
    # 分类与编码是纯增量信息，删列不触碰密文；回退应用版本即可恢复旧行为。
    op.execute(f"alter table {SCHEMA}.secret_ref drop column if exists category")
    op.execute(f"alter table {SCHEMA}.secret_ref drop column if exists code")
