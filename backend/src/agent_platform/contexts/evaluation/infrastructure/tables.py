"""不可变数据集/评分器版本以及可变工作稿。"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from agent_platform.contexts.evaluation.domain.enums import (
    CaseStatus,
    EvalRunStatus,
    ScorerType,
    UnitStatus,
    VerdictStatus,
)
from agent_platform.shared.base import Base, CreatedAtMixin, IdMixin, TimestampMixin

SCHEMA = "evaluation"
CASE_PARTITIONS = (
    "jsonb_typeof(partitions) = 'array' and jsonb_array_length(partitions) > 0 "
    'and partitions <@ \'["TUNING","VALIDATION"]\'::jsonb'
)


class Dataset(Base, IdMixin, TimestampMixin):
    __tablename__ = "dataset"
    __table_args__ = (
        UniqueConstraint("code", name="uq_dataset_code"),
        CheckConstraint("length(trim(code)) > 0", name="code_not_blank"),
        {"schema": SCHEMA},
    )

    code: Mapped[str] = mapped_column(String(96), nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))


class Case(Base, IdMixin, TimestampMixin):
    __tablename__ = "case"
    __table_args__ = (
        UniqueConstraint("dataset_id", "key", name="uq_case_dataset_key"),
        CheckConstraint(CASE_PARTITIONS, name="partitions_known"),
        CheckConstraint("jsonb_typeof(input) = 'object'", name="input_object"),
        CheckConstraint("length(trim(expected_behavior)) > 0", name="expected_behavior_nonblank"),
        CheckConstraint(CASE_PARTITIONS, name="case_partitions_known"),
        CheckConstraint("jsonb_typeof(tags) = 'array'", name="tags_array"),
        CheckConstraint("jsonb_typeof(scenarios) = 'array'", name="scenarios_array"),
        Index("ix_case_dataset_status", "dataset_id", "status"),
        {"schema": SCHEMA},
    )

    dataset_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey(f"{SCHEMA}.dataset.id", ondelete="CASCADE"), nullable=False
    )
    key: Mapped[str] = mapped_column(String(96), nullable=False)
    input: Mapped[dict] = mapped_column(JSONB, nullable=False)
    expected_behavior: Mapped[str] = mapped_column(Text, nullable=False)
    tags: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    scenarios: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    partitions: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    status: Mapped[CaseStatus] = mapped_column(
        Enum(
            CaseStatus,
            native_enum=False,
            length=16,
            values_callable=lambda enum: [item.value for item in enum],
        ),
        nullable=False,
        default=CaseStatus.CONFIRMED,
    )
    source_run_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))


class DatasetVersion(Base, IdMixin, CreatedAtMixin):
    __tablename__ = "dataset_version"
    __table_args__ = (
        UniqueConstraint("dataset_id", "version_no", name="uq_dataset_version_dataset_no"),
        UniqueConstraint("dataset_id", "content_hash", name="uq_dataset_version_content"),
        CheckConstraint("version_no > 0", name="version_no_positive"),
        {"schema": SCHEMA},
    )

    dataset_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey(f"{SCHEMA}.dataset.id", ondelete="RESTRICT"), nullable=False
    )
    version_no: Mapped[int] = mapped_column(Integer, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    case_count: Mapped[int] = mapped_column(Integer, nullable=False)
    tuning_count: Mapped[int] = mapped_column(Integer, nullable=False)
    validation_count: Mapped[int] = mapped_column(Integer, nullable=False)
    pending_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))


class CaseVersion(Base, IdMixin, CreatedAtMixin):
    __tablename__ = "case_version"
    __table_args__ = (
        UniqueConstraint("dataset_version_id", "case_id", name="uq_case_version_source"),
        CheckConstraint(CASE_PARTITIONS, name="partitions_known"),
        CheckConstraint("jsonb_typeof(input) = 'object'", name="input_object"),
        CheckConstraint("jsonb_typeof(tags) = 'array'", name="tags_array"),
        CheckConstraint("jsonb_typeof(scenarios) = 'array'", name="scenarios_array"),
        Index("ix_case_version_case_id", "case_id"),
        {"schema": SCHEMA},
    )

    dataset_version_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey(f"{SCHEMA}.dataset_version.id", ondelete="RESTRICT"),
        nullable=False,
    )
    case_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey(f"{SCHEMA}.case.id", ondelete="RESTRICT"), nullable=False
    )
    key: Mapped[str] = mapped_column(String(96), nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    input: Mapped[dict] = mapped_column(JSONB, nullable=False)
    expected_behavior: Mapped[str] = mapped_column(Text, nullable=False)
    tags: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    scenarios: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    partitions: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    source_run_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))


class Scorer(Base, IdMixin, TimestampMixin):
    __tablename__ = "scorer"
    __table_args__ = (
        UniqueConstraint("code", name="uq_scorer_code"),
        CheckConstraint("length(trim(prompt_template)) > 0", name="prompt_template_nonblank"),
        {"schema": SCHEMA},
    )

    code: Mapped[str] = mapped_column(String(96), nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    type: Mapped[ScorerType] = mapped_column(
        Enum(
            ScorerType,
            native_enum=False,
            length=16,
            values_callable=lambda enum: [item.value for item in enum],
        ),
        nullable=False,
    )
    rules: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    prompt_template: Mapped[str] = mapped_column(Text, nullable=False)
    check_scope: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    model_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("catalog.model.id", ondelete="RESTRICT")
    )
    min_score: Mapped[int] = mapped_column(Integer, nullable=False, default=60)
    max_score: Mapped[int] = mapped_column(Integer, nullable=False, default=100)
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))


class ScorerVersion(Base, IdMixin, CreatedAtMixin):
    __tablename__ = "scorer_version"
    __table_args__ = (
        UniqueConstraint("scorer_id", "version_no", name="uq_scorer_version_no"),
        UniqueConstraint("scorer_id", "content_hash", name="uq_scorer_version_content"),
        CheckConstraint("version_no > 0", name="version_no_positive"),
        CheckConstraint(
            "min_score >= 0 and max_score <= 100 and min_score <= max_score",
            name="score_bounds",
        ),
        CheckConstraint("length(trim(prompt_template)) > 0", name="prompt_template_nonblank"),
        {"schema": SCHEMA},
    )

    scorer_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey(f"{SCHEMA}.scorer.id", ondelete="RESTRICT"), nullable=False
    )
    version_no: Mapped[int] = mapped_column(Integer, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    type: Mapped[ScorerType] = mapped_column(
        Enum(
            ScorerType,
            native_enum=False,
            length=16,
            values_callable=lambda enum: [item.value for item in enum],
        ),
        nullable=False,
    )
    rules: Mapped[dict] = mapped_column(JSONB, nullable=False)
    prompt_template: Mapped[str] = mapped_column(Text, nullable=False)
    check_scope: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    model_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))
    min_score: Mapped[int] = mapped_column(Integer, nullable=False)
    max_score: Mapped[int] = mapped_column(Integer, nullable=False)
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))


RUN_STATUSES = ("PENDING", "RUNNING", "SUCCESS", "FAILED", "CANCELLED")
UNIT_STATUSES = (
    "PENDING",
    "EXECUTING",
    "SCORING",
    "COMPLETED",
    "FAILED",
    "CANCELLED",
    "SKIPPED_BUDGET",
)


class EvalRun(Base, IdMixin, TimestampMixin):
    __tablename__ = "run"
    __table_args__ = (
        CheckConstraint(f"status in {RUN_STATUSES}", name="status_known"),
        Index("ix_run_status_created_at", "status", "created_at"),
        {"schema": SCHEMA},
    )

    dataset_version_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("evaluation.dataset_version.id", ondelete="RESTRICT"),
        nullable=False,
    )
    scorer_version_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("evaluation.scorer_version.id", ondelete="RESTRICT"),
        nullable=False,
    )
    status: Mapped[EvalRunStatus] = mapped_column(
        Enum(EvalRunStatus, native_enum=False, length=16),
        nullable=False,
        default=EvalRunStatus.PENDING,
    )
    allow_multi_diff: Mapped[bool] = mapped_column(nullable=False, default=False)
    diff_dimensions: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    input_overrides: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    unique_input_keys: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    env: Mapped[str] = mapped_column(String(16), nullable=False, default="DEV")
    max_units: Mapped[int | None] = mapped_column(Integer)
    max_tokens: Mapped[int | None] = mapped_column(BigInteger)
    source_run_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("evaluation.run.id", ondelete="RESTRICT"),
    )
    cancel_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    summary: Mapped[dict | None] = mapped_column(JSONB)
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error: Mapped[dict | None] = mapped_column(JSONB)
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))


class Candidate(Base, IdMixin, CreatedAtMixin):
    __tablename__ = "candidate"
    __table_args__ = (
        UniqueConstraint("run_id", "key", name="uq_candidate_run_key"),
        UniqueConstraint("run_id", "config_hash", name="uq_candidate_run_hash"),
        {"schema": SCHEMA},
    )

    run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("evaluation.run.id", ondelete="CASCADE"),
        nullable=False,
    )
    key: Mapped[str] = mapped_column(String(64), nullable=False)
    label: Mapped[str] = mapped_column(String(160), nullable=False)
    base_agent_version_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))
    snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)
    config_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    overrides: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)


class Unit(Base, IdMixin, TimestampMixin):
    __tablename__ = "unit"
    __table_args__ = (
        UniqueConstraint("run_id", "candidate_id", "case_version_id", name="uq_unit_matrix"),
        CheckConstraint(f"status in {UNIT_STATUSES}", name="status_known"),
        Index("ix_unit_run_status", "run_id", "status"),
        Index("ix_unit_status_available", "status", "available_at"),
        {"schema": SCHEMA},
    )

    run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("evaluation.run.id", ondelete="CASCADE"),
        nullable=False,
    )
    candidate_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("evaluation.candidate.id", ondelete="CASCADE"),
        nullable=False,
    )
    case_version_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("evaluation.case_version.id", ondelete="RESTRICT"),
        nullable=False,
    )
    case_key: Mapped[str] = mapped_column(String(96), nullable=False)
    partitions: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    tags: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    status: Mapped[UnitStatus] = mapped_column(
        Enum(UnitStatus, native_enum=False, length=20),
        nullable=False,
        default=UnitStatus.PENDING,
    )
    execution_outcome: Mapped[str | None] = mapped_column(String(20))
    failure_category: Mapped[str | None] = mapped_column(String(32))
    input_values: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    execution_run_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))
    lease_owner: Mapped[str | None] = mapped_column(String(128))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    available_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Attempt(Base, IdMixin, CreatedAtMixin):
    __tablename__ = "attempt"
    __table_args__ = (
        UniqueConstraint("unit_id", "attempt_no", name="uq_attempt_unit_no"),
        UniqueConstraint("execution_run_id", name="uq_attempt_execution_run"),
        {"schema": SCHEMA},
    )

    unit_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("evaluation.unit.id", ondelete="CASCADE"),
        nullable=False,
    )
    attempt_no: Mapped[int] = mapped_column(Integer, nullable=False)
    execution_run_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="PENDING")
    token_usage: Mapped[dict | None] = mapped_column(JSONB)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ScoringResult(Base, IdMixin, CreatedAtMixin):
    __tablename__ = "scoring_result"
    __table_args__ = (
        UniqueConstraint("attempt_id", name="uq_scoring_result_attempt"),
        Index("ix_scoring_result_unit", "unit_id"),
        {"schema": SCHEMA},
    )

    unit_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("evaluation.unit.id", ondelete="CASCADE"),
        nullable=False,
    )
    attempt_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("evaluation.attempt.id", ondelete="CASCADE"),
        nullable=False,
    )
    scorer_version_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    verdict_status: Mapped[VerdictStatus] = mapped_column(
        Enum(VerdictStatus, native_enum=False, length=20), nullable=False
    )
    score: Mapped[float | None] = mapped_column(Float)
    passed: Mapped[bool | None] = mapped_column()
    actual_output: Mapped[str | None] = mapped_column(Text)
    output_source: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    evidence: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    error: Mapped[dict | None] = mapped_column(JSONB)
