"""insight schema 的表定义：模型调用与工具调用轨迹。"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from agent_platform.contexts.insight.domain.enums import CallStatus, NodeSpanStatus
from agent_platform.shared.base import Base, CreatedAtMixin, IdMixin, TimestampMixin

SCHEMA = "insight"


class LLMCall(Base, IdMixin, CreatedAtMixin):
    __tablename__ = "llm_call"
    __table_args__ = (
        Index("ix_llm_call_tenant_run_started", "tenant_id", "run_id", "started_at"),
        Index("ix_llm_call_tenant_trace", "tenant_id", "trace_id"),
        {"schema": SCHEMA},
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("execution.run.id", ondelete="CASCADE"),
        nullable=False,
    )
    trace_id: Mapped[str] = mapped_column(String(128), nullable=False)
    span_id: Mapped[str] = mapped_column(String(32), nullable=False)
    parent_span_id: Mapped[str | None] = mapped_column(String(32))
    model_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    model_name: Mapped[str] = mapped_column(String(200), nullable=False)
    input_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cost_estimate: Mapped[Decimal | None] = mapped_column(Numeric(18, 8))
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[CallStatus] = mapped_column(
        Enum(CallStatus, native_enum=False, length=16), nullable=False
    )
    error_code: Mapped[str | None] = mapped_column(String(64))
    tool_count: Mapped[int | None] = mapped_column(Integer)
    request_summary: Mapped[dict] = mapped_column(JSONB, nullable=False)
    response_summary: Mapped[dict] = mapped_column(JSONB, nullable=False)
    request_body: Mapped[dict | None] = mapped_column(JSONB)
    response_body: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ended_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ToolCall(Base, IdMixin, CreatedAtMixin):
    __tablename__ = "tool_call"
    __table_args__ = (
        Index("ix_tool_call_tenant_run_started", "tenant_id", "run_id", "started_at"),
        Index("ix_tool_call_tenant_trace", "tenant_id", "trace_id"),
        Index("ix_tool_call_tenant_tool_started", "tenant_id", "tool_id", "started_at"),
        {"schema": SCHEMA},
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("execution.run.id", ondelete="CASCADE"),
        nullable=False,
    )
    trace_id: Mapped[str] = mapped_column(String(128), nullable=False)
    span_id: Mapped[str] = mapped_column(String(32), nullable=False)
    parent_span_id: Mapped[str | None] = mapped_column(String(32))
    tool_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))
    tool_code: Mapped[str] = mapped_column(String(96), nullable=False)
    tool_version_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    request_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    response_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    request_summary: Mapped[dict] = mapped_column(JSONB, nullable=False)
    response_summary: Mapped[dict] = mapped_column(JSONB, nullable=False)
    request_body: Mapped[dict | None] = mapped_column(JSONB)
    response_body: Mapped[dict | None] = mapped_column(JSONB)
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[CallStatus] = mapped_column(
        Enum(CallStatus, native_enum=False, length=16), nullable=False
    )
    error_code: Mapped[str | None] = mapped_column(String(64))
    error_message: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ended_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class NodeSpan(Base, IdMixin, CreatedAtMixin):
    """一次运行中某个 Graph 节点的执行片段：进入时创建，离开时收尾。

    节点之间平级，``parent_span_id`` 指向 run 根；模型/工具调用的
    ``parent_span_id`` 指向所属节点，两者共同组成一次执行的拓扑。
    """

    __tablename__ = "node_span"
    __table_args__ = (
        Index("ix_node_span_tenant_run_seq", "tenant_id", "run_id", "seq"),
        Index("ix_node_span_tenant_trace", "tenant_id", "trace_id"),
        {"schema": SCHEMA},
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("execution.run.id", ondelete="CASCADE"),
        nullable=False,
    )
    trace_id: Mapped[str] = mapped_column(String(128), nullable=False)
    span_id: Mapped[str] = mapped_column(String(32), nullable=False)
    parent_span_id: Mapped[str | None] = mapped_column(String(32))
    node_name: Mapped[str] = mapped_column(String(64), nullable=False)
    # 同一运行内的进入次序，从 1 开始；循环节点每次进入各自一条
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    # 同一节点第几次进入（0 表示首次），用于区分重试与循环
    retry_no: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[NodeSpanStatus] = mapped_column(
        Enum(NodeSpanStatus, native_enum=False, length=16), nullable=False
    )
    io_summary: Mapped[dict] = mapped_column(JSONB, nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    # 收尾前为空：节点执行中或执行被中断
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    latency_ms: Mapped[int | None] = mapped_column(Integer)


class RunMetricBucket(Base, IdMixin, TimestampMixin):
    """运行指标的预聚合桶：定时任务按时间桶重算写入，趋势查询只读这里。"""

    __tablename__ = "run_metric_bucket"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "agent_id",
            "bucket_start",
            "bucket_minutes",
            name="uq_run_metric_bucket_key",
        ),
        Index("ix_run_metric_bucket_tenant_start", "tenant_id", "bucket_start"),
        {"schema": SCHEMA},
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    agent_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    # 桶左边界，按 bucket_minutes 对齐
    bucket_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    bucket_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    total: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    succeeded: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    failed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    sessions: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    input_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    p50_latency_ms: Mapped[float | None] = mapped_column(Numeric(18, 2))
    p95_latency_ms: Mapped[float | None] = mapped_column(Numeric(18, 2))


__all__ = ["LLMCall", "NodeSpan", "RunMetricBucket", "SCHEMA", "ToolCall"]
