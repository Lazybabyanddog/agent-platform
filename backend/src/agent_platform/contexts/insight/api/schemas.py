"""insight API 的请求/响应结构。"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict


class TraceTokenUsage(BaseModel):
    input: int
    output: int


class TraceContent(BaseModel):
    request: Any | None = None
    response: Any | None = None


class TraceEntryResponse(BaseModel):
    type: str
    trace_id: str
    span_id: str
    label: str
    status: str
    error_code: str | None = None
    started_at: datetime
    ended_at: datetime
    latency_ms: int
    summary: dict[str, Any]
    tokens: TraceTokenUsage | None = None
    content: TraceContent | None = None
    is_slowest: bool = False
    parent_span_id: str | None = None


class TraceNodeResponse(BaseModel):
    """一次运行中的一个 Graph 节点及其下属调用。"""

    span_id: str
    parent_span_id: str | None = None
    node_name: str
    seq: int
    retry_no: int
    status: str
    started_at: datetime
    ended_at: datetime | None = None
    latency_ms: int | None = None
    io_summary: dict[str, Any]
    calls: list[TraceEntryResponse]
    is_slowest: bool = False


class TraceRunResponse(BaseModel):
    run_id: uuid.UUID
    trace_id: str
    agent_id: uuid.UUID
    env: str
    kind: str
    config_hash: str | None = None
    agent_release_id: uuid.UUID | None = None
    agent_version_id: uuid.UUID | None = None
    execution_session_id: uuid.UUID | None = None
    session_id: str | None = None
    status: str
    caller_type: str
    started_at: datetime
    finished_at: datetime | None = None
    error: dict[str, Any] | None = None
    # 本次执行实际应用的 Skill（标识 + 版本号）；无 Skill 时为 null
    applied_skills: list[dict[str, Any]] | None = None


class RunTraceResponse(BaseModel):
    run: TraceRunResponse
    # 平铺列表保留给未升级的调用方，过渡期后再下线
    entries: list[TraceEntryResponse]
    slowest_span_id: str | None = None
    slowest_latency_ms: int | None = None
    root_span_id: str | None = None
    nodes: list[TraceNodeResponse] = []
    # 无法归属到节点的调用（历史数据或未采集节点）
    unattributed: list[TraceEntryResponse] = []


class RunSummaryItemResponse(BaseModel):
    run_id: uuid.UUID
    trace_id: str
    agent_id: uuid.UUID
    env: str
    kind: str
    status: str
    config_hash: str | None = None
    agent_release_id: uuid.UUID | None = None
    agent_version_id: uuid.UUID | None = None
    execution_session_id: uuid.UUID | None = None
    session_id: str | None = None
    started_at: datetime
    finished_at: datetime | None = None
    # 列表用于回答"跑在哪台机器、花了多少 token"；无归属/无调用时保持 null，前端显示占位符
    worker_id: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    applied_skills: list[dict[str, Any]] | None = None


class RunPageResponse(BaseModel):
    items: list[RunSummaryItemResponse]
    total: int
    page: int
    page_size: int


class RunMetricsResponse(BaseModel):
    agent_id: uuid.UUID | None = None
    window_start: datetime | None = None
    window_end: datetime | None = None
    kind: str | None = None
    include_preview: bool = False
    total: int
    # 终态运行量（成功 + 失败 + 已取消）；成功率与失败率以它为分母
    completed: int = 0
    succeeded: int
    failed: int
    cancelled: int = 0
    sessions: int = 0
    success_rate: float
    failure_rate: float
    avg_latency_ms: float | None = None
    p50_latency_ms: float | None = None
    p95_latency_ms: float | None = None


class ErrorCountItem(BaseModel):
    code: str
    count: int


class RunOverviewResponse(BaseModel):
    """工作台与监控中心共用的一次性窗口概览。"""

    agent_id: uuid.UUID | None = None
    window_start: datetime
    window_end: datetime
    total: int
    completed: int
    succeeded: int
    failed: int
    cancelled: int
    success_rate: float
    failure_rate: float
    avg_latency_ms: float | None = None
    p50_latency_ms: float | None = None
    p95_latency_ms: float | None = None
    # 按状态计数，未出现的状态补 0，各项之和等于 total
    status_counts: dict[str, int]
    model_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    errors: list[ErrorCountItem] = []


class TrendPointResponse(BaseModel):
    bucket_start: datetime
    total: int
    succeeded: int
    failed: int
    success_rate: float
    input_tokens: int
    output_tokens: int
    p50_latency_ms: float | None = None
    p95_latency_ms: float | None = None


class RunTrendResponse(BaseModel):
    agent_id: uuid.UUID | None = None
    bucket_minutes: int
    window_start: datetime
    window_end: datetime
    points: list[TrendPointResponse]
    # 窗口内是否存在预聚合桶：false 说明指标聚合任务没跑，全零补位不能当作"零调用"
    has_data: bool = True


class ToolCallItemResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    tool_id: uuid.UUID | None = None
    tool_version_id: uuid.UUID
    status: str
    error_code: str | None = None
    latency_ms: int
    started_at: datetime


class ToolCallErrorCount(BaseModel):
    code: str
    count: int


class ToolCallOverviewResponse(BaseModel):
    tool_id: uuid.UUID
    window_start: datetime
    window_end: datetime
    total: int
    succeeded: int
    failed: int
    success_rate: float | None = None
    avg_latency_ms: float | None = None
    errors: list[ToolCallErrorCount]
    items: list[ToolCallItemResponse]
