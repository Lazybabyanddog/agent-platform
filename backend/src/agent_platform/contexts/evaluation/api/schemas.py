from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from agent_platform.contexts.evaluation.domain.enums import (
    CaseStatus,
    EvalRunStatus,
    Partition,
    ScorerType,
    UnitStatus,
    VerdictStatus,
)


class DatasetRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str = Field(min_length=1, max_length=96, pattern=r"^[A-Za-z0-9_.\-]+$")
    name: str = Field(min_length=1, max_length=160)
    description: str | None = Field(default=None, max_length=4000)


class DatasetResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    code: str
    name: str
    description: str | None
    created_at: datetime


class CaseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str = Field(min_length=1, max_length=96)
    input: dict[str, Any]
    expected_behavior: str = Field(min_length=1)
    tags: list[str] = Field(min_length=1)
    scenarios: list[str] = Field(min_length=1)
    partitions: list[Partition] = Field(min_length=1)


class CaseResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    dataset_id: uuid.UUID
    key: str
    input: dict[str, Any]
    expected_behavior: str
    tags: list[str]
    scenarios: list[str]
    partitions: list[str]
    status: CaseStatus
    source_run_id: uuid.UUID | None
    created_at: datetime


class DatasetVersionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    dataset_id: uuid.UUID
    version_no: int
    content_hash: str
    case_count: int
    tuning_count: int
    validation_count: int
    pending_count: int
    created_at: datetime


class CaseVersionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    dataset_version_id: uuid.UUID
    case_id: uuid.UUID
    key: str
    content_hash: str
    input: dict[str, Any]
    expected_behavior: str
    tags: list[str]
    scenarios: list[str]
    partitions: list[str]
    source_run_id: uuid.UUID | None


class VersionDetailResponse(BaseModel):
    version: DatasetVersionResponse
    cases: list[CaseVersionResponse]


class ScorerRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str = Field(min_length=1, max_length=96, pattern=r"^[A-Za-z0-9_.\-]+$")
    name: str = Field(min_length=1, max_length=160)
    type: ScorerType
    rules: dict[str, Any] = Field(default_factory=dict)
    prompt_template: str = Field(min_length=1)
    check_scope: list[str] = Field(min_length=1)
    model_id: uuid.UUID | None = None
    min_score: int = Field(default=60, ge=0, le=100)
    max_score: int = Field(default=100, ge=0, le=100)


class ScorerEditRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=1, max_length=160)
    type: ScorerType | None = None
    rules: dict[str, Any] | None = None
    prompt_template: str | None = Field(default=None, min_length=1)
    check_scope: list[str] | None = Field(default=None, min_length=1)
    model_id: uuid.UUID | None = None
    min_score: int | None = Field(default=None, ge=0, le=100)
    max_score: int | None = Field(default=None, ge=0, le=100)


class ScorerResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    code: str
    name: str
    type: ScorerType
    rules: dict[str, Any]
    prompt_template: str
    check_scope: list[str]
    model_id: uuid.UUID | None
    min_score: int
    max_score: int
    created_at: datetime


class ScorerListItemResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    code: str
    name: str
    type: ScorerType
    rules: dict[str, Any]
    check_scope: list[str]
    min_score: int
    max_score: int
    latest_version_no: int | None = None
    created_at: datetime


class ScorerVersionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    scorer_id: uuid.UUID
    version_no: int
    content_hash: str
    type: ScorerType
    rules: dict[str, Any]
    prompt_template: str
    check_scope: list[str]
    model_id: uuid.UUID | None
    min_score: int
    max_score: int
    created_at: datetime


class CandidateOverridesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    model_id: uuid.UUID | None = None
    prompt_version_id: uuid.UUID | None = None
    skill_version_ids: list[uuid.UUID] | None = None
    skills: list[dict[str, Any]] | None = None
    tool_version_ids: list[uuid.UUID] | None = None
    params: dict[str, Any] | None = None
    policy: dict[str, Any] | None = None
    runtime_context: list[str] | None = None
    # 候选级公共 Prompt 入参覆盖（不改快照组件，优先级高于用例与运行级覆盖）
    input: dict[str, Any] = Field(default_factory=dict)


class CandidateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str = Field(min_length=1, max_length=64)
    label: str | None = Field(default=None, max_length=160)
    agent_version_id: uuid.UUID | None = None
    base_agent_version_id: uuid.UUID | None = None
    overrides: CandidateOverridesRequest | None = None

    @model_validator(mode="after")
    def _check_binding(self) -> CandidateRequest:
        if (self.agent_version_id is None) == (self.base_agent_version_id is None):
            raise ValueError("exactly one of agent_version_id or base_agent_version_id is required")
        if self.agent_version_id is not None and self.overrides is not None:
            component_fields = (
                "model_id",
                "prompt_version_id",
                "skill_version_ids",
                "skills",
                "tool_version_ids",
                "params",
                "policy",
                "runtime_context",
            )
            if any(getattr(self.overrides, name) is not None for name in component_fields):
                raise ValueError("component overrides require base_agent_version_id, not agent_version_id")
        return self


class EvalRunCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dataset_version_id: uuid.UUID
    scorer_version_id: uuid.UUID
    candidates: list[CandidateRequest] = Field(max_length=50)
    input_overrides: dict[str, Any] = Field(default_factory=dict)
    unique_input_keys: list[str] | None = None
    allow_multi_diff: bool = False
    env: str = Field(default="DEV", pattern=r"^(DEV|TEST|PROD)$")
    max_units: int | None = Field(default=None, ge=1)
    max_tokens: int | None = Field(default=None, ge=1)


class CandidateSummaryResponse(BaseModel):
    id: uuid.UUID
    key: str
    label: str
    base_agent_version_id: uuid.UUID | None
    agent_version_id: uuid.UUID | None
    config_hash: str
    model_id: str | None
    model_code: str | None
    prompt_version_id: str | None
    tool_version_ids: list[str]
    skill_codes: list[str]
    input_overrides: dict[str, Any]


class UnitProgressResponse(BaseModel):
    total: int
    pending: int
    executing: int
    scoring: int
    completed: int
    failed: int
    cancelled: int
    skipped_budget: int
    processed: int


class FailureCountsResponse(BaseModel):
    rate_limit: int
    execution_error: int
    scoring_error: int
    trace_missing: int
    budget_exceeded: int
    cancelled: int


class EvalRunResponse(BaseModel):
    id: uuid.UUID
    status: EvalRunStatus
    dataset_version_id: uuid.UUID
    scorer_version_id: uuid.UUID
    source_run_id: uuid.UUID | None
    allow_multi_diff: bool
    diff_dimensions: list[str]
    diff_detail: list[str]
    input_overrides: dict[str, Any]
    unique_input_keys: list[str]
    env: str
    max_units: int | None
    max_tokens: int | None
    cancel_requested_at: datetime | None
    started_at: datetime | None
    finished_at: datetime | None
    revision: int
    error: dict[str, Any] | None
    summary: dict[str, Any] | None
    created_by: uuid.UUID | None
    created_at: datetime
    updated_at: datetime
    progress: UnitProgressResponse
    failure_counts: FailureCountsResponse
    candidates: list[CandidateSummaryResponse] = Field(default_factory=list)
    can_cancel: bool
    can_rerun: bool
    coordinator_hint: str | None = None


class UnitResultResponse(BaseModel):
    id: uuid.UUID
    run_id: uuid.UUID
    candidate_id: uuid.UUID
    candidate_key: str | None
    case_version_id: uuid.UUID
    case_key: str
    partitions: list[str]
    tags: list[str]
    status: UnitStatus
    execution_outcome: str | None
    failure_category: str | None
    input_values: dict[str, Any]
    expected_behavior: str | None
    execution_run_id: uuid.UUID | None
    trace_id: str | None
    attempt_id: uuid.UUID | None
    attempt_no: int | None
    verdict_status: VerdictStatus | None
    score: float | None
    passed: bool | None
    actual_output: str | None
    output_source: dict[str, Any] | None
    evidence: list[dict[str, Any]]
    error: dict[str, Any] | None
    started_at: datetime | None
    finished_at: datetime | None


class ReportMetricBlock(BaseModel):
    """一组单元的结果口径：分母 valid_count 仅含 verdict_status=VALID 的通过+未通过。"""

    total_units: int
    passed: int
    failed_verdict: int
    valid_count: int
    pass_rate: float | None
    avg_score: float | None
    rate_limited: int
    execution_error: int
    scoring_error: int
    trace_missing: int
    cancelled: int
    budget_exceeded: int
    in_progress: int


class CostSummary(BaseModel):
    execution_run_count: int
    llm_call_count: int
    input_tokens: int
    output_tokens: int
    total_tokens: int
    rate_limited_calls: int
    avg_latency_ms: float | None
    p50_latency_ms: float | None
    p95_latency_ms: float | None


class CandidateReportGroup(BaseModel):
    candidate_id: uuid.UUID
    candidate_key: str
    label: str
    config_hash: str
    model_id: str | None
    prompt_version_id: str | None
    skill_codes: list[str]
    validation: ReportMetricBlock
    tuning: ReportMetricBlock
    overall: ReportMetricBlock
    cost: CostSummary


class TagReportGroup(BaseModel):
    tag: str
    note: str
    validation: ReportMetricBlock
    tuning: ReportMetricBlock
    overall: ReportMetricBlock


class ReportFailureItem(BaseModel):
    unit_id: uuid.UUID
    candidate_key: str
    case_key: str
    case_version_id: uuid.UUID
    partitions: list[str]
    tags: list[str]
    status: UnitStatus
    failure_category: str | None
    verdict_status: VerdictStatus | None
    score: float | None
    passed: bool | None
    input_values: dict[str, Any]
    expected_behavior: str | None
    actual_output: str | None
    output_source: dict[str, Any] | None
    execution_run_id: uuid.UUID | None
    trace_id: str | None
    evidence: list[dict[str, Any]]
    reason: str | None


class EvalReportResponse(BaseModel):
    run_id: uuid.UUID
    status: EvalRunStatus
    ready: bool
    snapshot: bool
    revision: int
    dataset_version_id: uuid.UUID
    scorer_version_id: uuid.UUID
    scorer_type: str | None
    diff_dimensions: list[str]
    allow_multi_diff: bool
    source_run_id: uuid.UUID | None
    reuse_source: str
    max_units: int | None
    max_tokens: int | None
    created_at: datetime
    finished_at: datetime | None
    progress: UnitProgressResponse
    tag_note: str
    overall: ReportMetricBlock
    validation: ReportMetricBlock
    tuning: ReportMetricBlock
    by_candidate: list[CandidateReportGroup]
    by_tag: list[TagReportGroup]
    cost: CostSummary
    failures: list[ReportFailureItem]


class ReportCompareRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    run_ids: list[uuid.UUID] = Field(min_length=1, max_length=50)
    candidate_keys: list[str] | None = Field(default=None, max_length=50)


class ReportCompareGroup(BaseModel):
    group_key: str
    run_id: uuid.UUID
    candidate_key: str | None
    label: str
    validation: ReportMetricBlock
    tuning: ReportMetricBlock
    cost: CostSummary


class ReportUniqueFailure(BaseModel):
    case_version_id: uuid.UUID
    case_key: str
    group_key: str
    run_id: uuid.UUID
    candidate_key: str | None


class ReportCompareResponse(BaseModel):
    compatible: bool
    mismatches: list[dict[str, Any]] = Field(default_factory=list)
    groups: list[ReportCompareGroup] = Field(default_factory=list)
    unique_failures: list[ReportUniqueFailure] = Field(default_factory=list)
