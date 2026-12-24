from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from agent_platform.contexts.evaluation.domain.enums import CaseStatus, Partition, ScorerType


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
