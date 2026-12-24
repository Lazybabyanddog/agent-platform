"""评估数据集、用例、评分器与其不可变版本。

Revision ID: 0026_evaluation_catalog
Revises: 0025_agent_avatar
Create Date: 2026-12-24
"""

from __future__ import annotations

from _legacy_rls import grant_app_role
from alembic import op

revision = "0026_evaluation_catalog"
down_revision = "0025_agent_avatar"
branch_labels = None
depends_on = None

PARTITIONS = (
    "jsonb_typeof(partitions) = 'array' and jsonb_array_length(partitions) > 0 "
    "and partitions <@ '[\"TUNING\",\"VALIDATION\"]'::jsonb"
)


def upgrade() -> None:
    op.execute("create schema evaluation")
    op.execute(
        """
        create table evaluation.dataset (
            id uuid not null,
            code varchar(96) not null,
            name varchar(160) not null,
            description text,
            created_by uuid,
            created_at timestamptz not null default now(),
            updated_at timestamptz not null default now(),
            constraint pk_dataset primary key (id),
            constraint uq_dataset_code unique (code),
            constraint ck_dataset_code_not_blank check (length(trim(code)) > 0)
        )
        """
    )
    op.execute(
        f"""
        create table evaluation.case (
            id uuid not null,
            dataset_id uuid not null,
            key varchar(96) not null,
            input jsonb not null,
            expected_behavior text not null,
            tags jsonb not null,
            scenarios jsonb not null,
            partitions jsonb not null,
            status varchar(16) not null,
            source_run_id uuid,
            created_at timestamptz not null default now(),
            updated_at timestamptz not null default now(),
            constraint pk_case primary key (id),
            constraint uq_case_dataset_key unique (dataset_id, key),
            constraint fk_case_dataset_id_dataset foreign key (dataset_id)
                references evaluation.dataset (id) on delete cascade,
            constraint ck_case_input_object check (jsonb_typeof(input) = 'object'),
            constraint ck_case_expected_behavior_nonblank check (length(trim(expected_behavior)) > 0),
            constraint ck_case_partitions_known check ({PARTITIONS}),
            constraint ck_case_tags_array check (jsonb_typeof(tags) = 'array'),
            constraint ck_case_scenarios_array check (jsonb_typeof(scenarios) = 'array'),
            constraint ck_case_status check (status in ('CONFIRMED', 'PENDING'))
        )
        """
    )
    op.execute("create index ix_case_dataset_status on evaluation.case (dataset_id, status)")
    op.execute(
        """
        create table evaluation.dataset_version (
            id uuid not null,
            dataset_id uuid not null,
            version_no integer not null,
            content_hash varchar(64) not null,
            case_count integer not null,
            tuning_count integer not null,
            validation_count integer not null,
            pending_count integer not null default 0,
            created_by uuid,
            created_at timestamptz not null default now(),
            constraint pk_dataset_version primary key (id),
            constraint uq_dataset_version_dataset_no unique (dataset_id, version_no),
            constraint uq_dataset_version_content unique (dataset_id, content_hash),
            constraint fk_dataset_version_dataset_id_dataset foreign key (dataset_id)
                references evaluation.dataset (id) on delete restrict,
            constraint ck_dataset_version_version_no_positive check (version_no > 0)
        )
        """
    )
    op.execute(
        f"""
        create table evaluation.case_version (
            id uuid not null,
            dataset_version_id uuid not null,
            case_id uuid not null,
            key varchar(96) not null,
            content_hash varchar(64) not null,
            input jsonb not null,
            expected_behavior text not null,
            tags jsonb not null,
            scenarios jsonb not null,
            partitions jsonb not null,
            source_run_id uuid,
            created_at timestamptz not null default now(),
            constraint pk_case_version primary key (id),
            constraint uq_case_version_source unique (dataset_version_id, case_id),
            constraint fk_case_version_dataset_version_id_dataset_version
                foreign key (dataset_version_id) references evaluation.dataset_version (id) on delete restrict,
            constraint fk_case_version_case_id_case foreign key (case_id)
                references evaluation.case (id) on delete restrict,
            constraint ck_case_version_input_object check (jsonb_typeof(input) = 'object'),
            constraint ck_case_version_partitions_known check ({PARTITIONS}),
            constraint ck_case_version_tags_array check (jsonb_typeof(tags) = 'array'),
            constraint ck_case_version_scenarios_array check (jsonb_typeof(scenarios) = 'array')
        )
        """
    )
    op.execute("create index ix_case_version_case_id on evaluation.case_version (case_id)")
    op.execute(
        """
        create table evaluation.scorer (
            id uuid not null,
            code varchar(96) not null,
            name varchar(160) not null,
            type varchar(16) not null,
            rules jsonb not null,
            prompt_template text not null,
            check_scope jsonb not null,
            model_id uuid,
            min_score integer not null default 60,
            max_score integer not null default 100,
            created_by uuid,
            created_at timestamptz not null default now(),
            updated_at timestamptz not null default now(),
            constraint pk_scorer primary key (id),
            constraint uq_scorer_code unique (code),
            constraint fk_scorer_model_id_model foreign key (model_id)
                references catalog.model (id) on delete restrict,
            constraint ck_scorer_prompt_template_nonblank check (length(trim(prompt_template)) > 0),
            constraint ck_scorer_type check (type in ('RULE', 'LLM_JUDGE', 'TRAJECTORY', 'HUMAN')),
            constraint ck_scorer_score_bounds check (min_score between 0 and 100 and max_score between 0 and 100 and min_score <= max_score)
        )
        """
    )
    op.execute(
        """
        create table evaluation.scorer_version (
            id uuid not null,
            scorer_id uuid not null,
            version_no integer not null,
            content_hash varchar(64) not null,
            type varchar(16) not null,
            rules jsonb not null,
            prompt_template text not null,
            check_scope jsonb not null,
            model_id uuid,
            min_score integer not null,
            max_score integer not null,
            created_by uuid,
            created_at timestamptz not null default now(),
            constraint pk_scorer_version primary key (id),
            constraint uq_scorer_version_no unique (scorer_id, version_no),
            constraint uq_scorer_version_content unique (scorer_id, content_hash),
            constraint fk_scorer_version_scorer_id_scorer foreign key (scorer_id)
                references evaluation.scorer (id) on delete restrict,
            constraint ck_scorer_version_version_no_positive check (version_no > 0),
            constraint ck_scorer_version_score_bounds check (min_score between 0 and 100 and max_score between 0 and 100 and min_score <= max_score),
            constraint ck_scorer_version_prompt_template_nonblank check (length(trim(prompt_template)) > 0),
            constraint ck_scorer_version_type check (type in ('RULE', 'LLM_JUDGE', 'TRAJECTORY', 'HUMAN'))
        )
        """
    )
    for statement in grant_app_role("evaluation"):
        op.execute(statement)
    for table in ("dataset_version", "case_version", "scorer_version"):
        op.execute(f"revoke update, delete, truncate on evaluation.{table} from agent_app")
    op.execute("revoke delete, truncate on evaluation.dataset, evaluation.case, evaluation.scorer from agent_app")


def downgrade() -> None:
    op.execute("drop table if exists evaluation.scorer_version")
    op.execute("drop table if exists evaluation.scorer")
    op.execute("drop table if exists evaluation.case_version")
    op.execute("drop table if exists evaluation.dataset_version")
    op.execute("drop table if exists evaluation.case")
    op.execute("drop table if exists evaluation.dataset")
    op.execute("drop schema if exists evaluation")
