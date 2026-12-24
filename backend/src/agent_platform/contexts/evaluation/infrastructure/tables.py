"""不可变数据集/评分器版本以及可变工作稿。"""

from __future__ import annotations

import uuid

from sqlalchemy import (
    CheckConstraint,
    Enum,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from agent_platform.contexts.evaluation.domain.enums import CaseStatus, ScorerType
from agent_platform.shared.base import Base, CreatedAtMixin, IdMixin, TimestampMixin

SCHEMA = "evaluation"
CASE_PARTITIONS = (
    "jsonb_typeof(partitions) = 'array' and jsonb_array_length(partitions) > 0 "
    "and partitions <@ '[\"TUNING\",\"VALIDATION\"]'::jsonb"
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
        Enum(CaseStatus, native_enum=False, length=16, values_callable=lambda enum: [item.value for item in enum]),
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
        Enum(ScorerType, native_enum=False, length=16, values_callable=lambda enum: [item.value for item in enum]), nullable=False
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
        CheckConstraint("min_score >= 0 and max_score <= 100 and min_score <= max_score", name="score_bounds"),
        CheckConstraint("length(trim(prompt_template)) > 0", name="prompt_template_nonblank"),
        {"schema": SCHEMA},
    )

    scorer_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey(f"{SCHEMA}.scorer.id", ondelete="RESTRICT"), nullable=False
    )
    version_no: Mapped[int] = mapped_column(Integer, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    type: Mapped[ScorerType] = mapped_column(
        Enum(ScorerType, native_enum=False, length=16, values_callable=lambda enum: [item.value for item in enum]), nullable=False
    )
    rules: Mapped[dict] = mapped_column(JSONB, nullable=False)
    prompt_template: Mapped[str] = mapped_column(Text, nullable=False)
    check_scope: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    model_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))
    min_score: Mapped[int] = mapped_column(Integer, nullable=False)
    max_score: Mapped[int] = mapped_column(Integer, nullable=False)
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))
