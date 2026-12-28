"""离线评估运行、候选、矩阵单元、尝试与评分结果表

Revision ID: 0028_eval_offline_runs
Revises: 0027_run_evaluation_owner
Create Date: 2026-12-27

只新增 evaluation schema 下的五张表与索引，不改动 execution.run 表结构或约束。
跨域引用（execution_run_id）不建物理外键，由应用服务保证归属一致（与 0027 一致）。
"""

from __future__ import annotations

from alembic import op

revision = "0028_eval_offline_runs"
down_revision = "0027_run_evaluation_owner"
branch_labels = None
depends_on = None

RUN_STATUSES = "('PENDING', 'RUNNING', 'SUCCESS', 'FAILED', 'CANCELLED')"
UNIT_STATUSES = "('PENDING', 'EXECUTING', 'SCORING', 'COMPLETED', 'FAILED', 'CANCELLED', 'SKIPPED_BUDGET')"
NEW_TABLES = ("run", "candidate", "unit", "attempt", "scoring_result")


def upgrade() -> None:
    op.execute(
        f"""
        create table evaluation.run (
            id uuid not null,
            dataset_version_id uuid not null,
            scorer_version_id uuid not null,
            status varchar(16) not null,
            allow_multi_diff boolean not null default false,
            diff_dimensions jsonb not null default '[]'::jsonb,
            input_overrides jsonb not null default '{{}}'::jsonb,
            unique_input_keys jsonb not null default '[]'::jsonb,
            env varchar(16) not null default 'DEV',
            max_units integer,
            max_tokens bigint,
            source_run_id uuid,
            cancel_requested_at timestamptz,
            started_at timestamptz,
            finished_at timestamptz,
            summary jsonb,
            revision integer not null default 0,
            error jsonb,
            created_by uuid,
            created_at timestamptz not null default now(),
            updated_at timestamptz not null default now(),
            constraint pk_run primary key (id),
            constraint fk_run_dataset_version_id foreign key (dataset_version_id)
                references evaluation.dataset_version (id) on delete restrict,
            constraint fk_run_scorer_version_id foreign key (scorer_version_id)
                references evaluation.scorer_version (id) on delete restrict,
            constraint fk_run_source_run_id foreign key (source_run_id)
                references evaluation.run (id) on delete restrict,
            constraint ck_run_status_known check (status in {RUN_STATUSES}),
            constraint ck_run_revision_nonnegative check (revision >= 0)
        )
        """
    )
    op.execute("create index ix_run_status_created_at on evaluation.run (status, created_at)")

    op.execute(
        """
        create table evaluation.candidate (
            id uuid not null,
            run_id uuid not null,
            key varchar(64) not null,
            label varchar(160) not null,
            base_agent_version_id uuid,
            snapshot jsonb not null,
            config_hash varchar(64) not null,
            overrides jsonb not null default '{}'::jsonb,
            created_at timestamptz not null default now(),
            constraint pk_candidate primary key (id),
            constraint uq_candidate_run_key unique (run_id, key),
            constraint uq_candidate_run_hash unique (run_id, config_hash),
            constraint fk_candidate_run_id foreign key (run_id)
                references evaluation.run (id) on delete cascade
        )
        """
    )

    op.execute(
        f"""
        create table evaluation.unit (
            id uuid not null,
            run_id uuid not null,
            candidate_id uuid not null,
            case_version_id uuid not null,
            case_key varchar(96) not null,
            partitions jsonb not null default '[]'::jsonb,
            tags jsonb not null default '[]'::jsonb,
            status varchar(20) not null,
            execution_outcome varchar(20),
            failure_category varchar(32),
            input_values jsonb not null default '{{}}'::jsonb,
            execution_run_id uuid,
            lease_owner varchar(128),
            lease_expires_at timestamptz,
            available_at timestamptz not null default now(),
            started_at timestamptz,
            finished_at timestamptz,
            created_at timestamptz not null default now(),
            updated_at timestamptz not null default now(),
            constraint pk_unit primary key (id),
            constraint uq_unit_matrix unique (run_id, candidate_id, case_version_id),
            constraint fk_unit_run_id foreign key (run_id)
                references evaluation.run (id) on delete cascade,
            constraint fk_unit_candidate_id foreign key (candidate_id)
                references evaluation.candidate (id) on delete cascade,
            constraint fk_unit_case_version_id foreign key (case_version_id)
                references evaluation.case_version (id) on delete restrict,
            constraint ck_unit_status_known check (status in {UNIT_STATUSES})
        )
        """
    )
    op.execute("create index ix_unit_run_status on evaluation.unit (run_id, status)")
    op.execute("create index ix_unit_status_available on evaluation.unit (status, available_at)")

    op.execute(
        """
        create table evaluation.attempt (
            id uuid not null,
            unit_id uuid not null,
            attempt_no integer not null,
            execution_run_id uuid not null,
            status varchar(20) not null,
            token_usage jsonb,
            created_at timestamptz not null default now(),
            finished_at timestamptz,
            constraint pk_attempt primary key (id),
            constraint uq_attempt_unit_no unique (unit_id, attempt_no),
            constraint uq_attempt_execution_run unique (execution_run_id),
            constraint fk_attempt_unit_id foreign key (unit_id)
                references evaluation.unit (id) on delete cascade
        )
        """
    )

    op.execute(
        """
        create table evaluation.scoring_result (
            id uuid not null,
            unit_id uuid not null,
            attempt_id uuid not null,
            scorer_version_id uuid not null,
            verdict_status varchar(20) not null,
            score double precision,
            passed boolean,
            actual_output text,
            output_source jsonb not null default '{}'::jsonb,
            evidence jsonb not null default '[]'::jsonb,
            error jsonb,
            created_at timestamptz not null default now(),
            constraint pk_scoring_result primary key (id),
            constraint uq_scoring_result_attempt unique (attempt_id),
            constraint fk_scoring_result_unit_id foreign key (unit_id)
                references evaluation.unit (id) on delete cascade,
            constraint fk_scoring_result_attempt_id foreign key (attempt_id)
                references evaluation.attempt (id) on delete cascade
        )
        """
    )
    op.execute("create index ix_scoring_result_unit on evaluation.scoring_result (unit_id)")

    # 只对本次新表授权，避免覆盖 0026 对不可变版本表收回 UPDATE/DELETE 的设置
    op.execute("grant usage on schema evaluation to agent_app")
    for table in NEW_TABLES:
        op.execute(
            f"grant select, insert, update, delete on evaluation.{table} to agent_app"
        )
    for table in ("candidate", "scoring_result"):
        op.execute(
            f"revoke update, delete, truncate on evaluation.{table} from agent_app"
        )
    for table in ("run", "unit", "attempt"):
        op.execute(f"revoke delete, truncate on evaluation.{table} from agent_app")


def downgrade() -> None:
    # 收回权限以便后续重新升级时状态干净（角色权限随表删除自动回收）
    op.execute("drop table if exists evaluation.scoring_result")
    op.execute("drop table if exists evaluation.attempt")
    op.execute("drop table if exists evaluation.unit")
    op.execute("drop table if exists evaluation.candidate")
    op.execute("drop table if exists evaluation.run")
