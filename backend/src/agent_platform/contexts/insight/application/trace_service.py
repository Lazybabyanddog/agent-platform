"""运行轨迹查询：按节点组织模型/工具调用，并标记最耗时步骤。

``entries`` 保留平铺列表（老调用方与过渡期前端仍在用），``nodes`` 是按 Graph
节点分组的树状视图；历史数据没有节点归属时归入 ``unattributed``。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from agent_platform.contexts.execution.domain.enums import RunKind, RunStatus
from agent_platform.contexts.execution.infrastructure.repositories import RunRepository
from agent_platform.contexts.execution.infrastructure.tables import Run
from agent_platform.contexts.insight.domain.enums import NodeSpanStatus
from agent_platform.contexts.insight.infrastructure.repositories import (
    LLMCallRepository,
    NodeSpanRepository,
    ToolCallRepository,
)
from agent_platform.shared.db import session_scope
from agent_platform.shared.errors import NotFoundError


@dataclass(frozen=True, slots=True)
class TraceEntry:
    type: str
    trace_id: str
    span_id: str
    label: str
    status: str
    error_code: str | None
    started_at: datetime
    ended_at: datetime
    latency_ms: int
    summary: dict[str, Any]
    tokens: dict[str, int] | None
    content: dict[str, Any] | None
    # 所属节点 span；为空表示无法归属（历史数据或未采集节点）
    parent_span_id: str | None = None


@dataclass(frozen=True, slots=True)
class TraceNode:
    span_id: str
    parent_span_id: str | None
    node_name: str
    seq: int
    retry_no: int
    status: str
    started_at: datetime
    ended_at: datetime | None
    latency_ms: int | None
    io_summary: dict[str, Any]
    calls: list[TraceEntry] = field(default_factory=list)
    is_slowest: bool = False


@dataclass(frozen=True, slots=True)
class TraceView:
    run: Run
    entries: list[TraceEntry]
    slowest_span_id: str | None
    slowest_latency_ms: int | None
    root_span_id: str | None = None
    nodes: list[TraceNode] = field(default_factory=list)
    unattributed: list[TraceEntry] = field(default_factory=list)


class TraceService:
    async def list_runs(
        self,
        *,
        tenant_id: uuid.UUID,
        agent_id: uuid.UUID | None,
        kind: RunKind | None,
        status: RunStatus | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
        q: str | None = None,
        page: int,
        page_size: int,
    ) -> tuple[list[Run], int, dict[uuid.UUID, tuple[int, int]]]:
        """返回当前页运行、总数与该页各运行的 Token 汇总（一次查询覆盖整页）。"""
        async with session_scope(tenant_id) as session:
            rows, total = await RunRepository().list_runs(
                session,
                tenant_id=tenant_id,
                agent_id=agent_id,
                kind=kind,
                status=status,
                start=start,
                end=end,
                q=q,
                page=page,
                page_size=page_size,
            )
            usage = await LLMCallRepository().sum_tokens_by_run(
                session, tenant_id=tenant_id, run_ids=[row.id for row in rows]
            )
        return rows, total, usage

    async def get(
        self, *, tenant_id: uuid.UUID, run_id: uuid.UUID, actor_can_read_content: bool
    ) -> TraceView:
        async with session_scope(tenant_id) as session:
            run = await RunRepository().by_id(session, tenant_id=tenant_id, run_id=run_id)
            if run is None:
                raise NotFoundError("run not found")
            llm_calls = await LLMCallRepository().list_for_run(
                session, tenant_id=tenant_id, run_id=run_id
            )
            tool_calls = await ToolCallRepository().list_for_run(
                session, tenant_id=tenant_id, run_id=run_id
            )
            node_spans = await NodeSpanRepository().list_for_run(
                session, tenant_id=tenant_id, run_id=run_id
            )

        include_content = actor_can_read_content

        entries: list[TraceEntry] = [
            TraceEntry(
                type="LLM_CALL",
                trace_id=call.trace_id,
                span_id=call.span_id,
                label=call.model_name,
                status=str(call.status),
                error_code=call.error_code,
                started_at=call.started_at,
                ended_at=call.ended_at,
                latency_ms=call.latency_ms,
                summary={
                    **dict(call.request_summary or {}),
                    # 0 表示确实没带工具，None 表示该记录产生时尚未采集
                    "tool_count": call.tool_count,
                },
                tokens={"input": call.input_tokens, "output": call.output_tokens},
                content=(
                    {"request": call.request_body, "response": call.response_body}
                    if include_content
                    else None
                ),
                parent_span_id=call.parent_span_id,
            )
            for call in llm_calls
        ]
        entries.extend(
            TraceEntry(
                type="TOOL_CALL",
                trace_id=call.trace_id,
                span_id=call.span_id,
                label=call.tool_code,
                status=str(call.status),
                error_code=call.error_code,
                started_at=call.started_at,
                ended_at=call.ended_at,
                latency_ms=call.latency_ms,
                summary={
                    **dict(call.request_summary or {}),
                    "response": dict(call.response_summary or {}),
                },
                tokens=None,
                content=(
                    {"request": call.request_body, "response": call.response_body}
                    if include_content
                    else None
                ),
                parent_span_id=call.parent_span_id,
            )
            for call in tool_calls
        )
        entries.sort(key=lambda item: (item.started_at, item.span_id))

        slowest = max(entries, key=lambda item: item.latency_ms, default=None)
        nodes, unattributed = _build_nodes(node_spans=node_spans, entries=entries)
        return TraceView(
            run=run,
            entries=entries,
            slowest_span_id=slowest.span_id if slowest else None,
            slowest_latency_ms=slowest.latency_ms if slowest else None,
            root_span_id=node_spans[0].parent_span_id if node_spans else None,
            nodes=nodes,
            unattributed=unattributed,
        )


def _build_nodes(
    *, node_spans: list[Any], entries: list[TraceEntry]
) -> tuple[list[TraceNode], list[TraceEntry]]:
    """按 parent_span_id 把调用挂到节点下；找不到节点的调用进入 unattributed。"""
    if not node_spans:
        return [], list(entries)

    by_span: dict[str, list[TraceEntry]] = {}
    node_ids = {span.span_id for span in node_spans}
    unattributed: list[TraceEntry] = []
    for entry in entries:
        if entry.parent_span_id and entry.parent_span_id in node_ids:
            by_span.setdefault(entry.parent_span_id, []).append(entry)
        else:
            unattributed.append(entry)

    slowest = max(
        (span for span in node_spans if span.latency_ms is not None),
        key=lambda span: span.latency_ms or 0,
        default=None,
    )
    nodes = [
        TraceNode(
            span_id=span.span_id,
            parent_span_id=span.parent_span_id,
            node_name=span.node_name,
            seq=span.seq,
            retry_no=span.retry_no,
            # 未收尾的节点保留 RUNNING，便于区分"执行中断"与"执行失败"
            status=str(span.status or NodeSpanStatus.RUNNING),
            started_at=span.started_at,
            ended_at=span.ended_at,
            latency_ms=span.latency_ms,
            io_summary=dict(span.io_summary or {}),
            calls=sorted(
                by_span.get(span.span_id, []), key=lambda item: (item.started_at, item.span_id)
            ),
            is_slowest=slowest is not None and span.span_id == slowest.span_id,
        )
        for span in node_spans
    ]
    nodes.sort(key=lambda item: item.seq)
    return nodes, unattributed


__all__ = ["TraceEntry", "TraceNode", "TraceService", "TraceView"]
