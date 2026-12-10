"""insight 数据访问：调用轨迹写入/读取与运行指标聚合。"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import case, func, literal_column, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.contexts.execution.domain.enums import RunKind, RunStatus
from agent_platform.contexts.execution.infrastructure.tables import Run
from agent_platform.contexts.insight.domain.enums import CallStatus, NodeSpanStatus
from agent_platform.contexts.insight.infrastructure.tables import (
    LLMCall,
    NodeSpan,
    RunMetricBucket,
    ToolCall,
)

_TERMINAL_RUN_STATUSES = (RunStatus.SUCCESS, RunStatus.FAILED, RunStatus.CANCELLED)


def _run_conditions(
    *,
    tenant_id: uuid.UUID,
    agent_id: uuid.UUID | None,
    start: datetime | None,
    end: datetime | None,
    kind: RunKind | None,
    include_preview: bool,
) -> list[Any]:
    """运行指标共用的过滤条件：租户、Agent、窗口与运行种类。"""
    conditions: list[Any] = [Run.tenant_id == tenant_id]
    if agent_id is not None:
        conditions.append(Run.agent_id == agent_id)
    if start is not None:
        conditions.append(Run.started_at >= start)
    if end is not None:
        conditions.append(Run.started_at < end)
    # 默认口径只统计正式调用；显式指定 kind 或 include_preview 才纳入预览
    if kind is not None:
        conditions.append(Run.kind == kind)
    elif not include_preview:
        conditions.append(Run.kind == RunKind.INVOKE)
    return conditions


def _tool_call_conditions(
    *,
    tenant_id: uuid.UUID,
    tool_id: uuid.UUID,
    tool_version_id: uuid.UUID | None,
    start: datetime | None,
    end: datetime | None,
) -> list[Any]:
    conditions: list[Any] = [ToolCall.tenant_id == tenant_id, ToolCall.tool_id == tool_id]
    if tool_version_id is not None:
        conditions.append(ToolCall.tool_version_id == tool_version_id)
    if start is not None:
        conditions.append(ToolCall.started_at >= start)
    if end is not None:
        conditions.append(ToolCall.started_at < end)
    return conditions


class LLMCallRepository:
    async def create(self, session: AsyncSession, **values: Any) -> LLMCall:
        call = LLMCall(**values)
        session.add(call)
        await session.flush()
        return call

    async def list_for_run(
        self, session: AsyncSession, *, tenant_id: uuid.UUID, run_id: uuid.UUID
    ) -> list[LLMCall]:
        result = await session.scalars(
            select(LLMCall)
            .where(LLMCall.tenant_id == tenant_id, LLMCall.run_id == run_id)
            .order_by(LLMCall.started_at, LLMCall.span_id)
        )
        return list(result)

    async def sum_tokens_by_run(
        self,
        session: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        run_ids: list[uuid.UUID],
    ) -> dict[uuid.UUID, tuple[int, int]]:
        """按运行聚合 Token，一次查询覆盖整页运行，避免逐行 N+1。"""
        if not run_ids:
            return {}
        rows = await session.execute(
            select(
                LLMCall.run_id,
                func.coalesce(func.sum(LLMCall.input_tokens), 0),
                func.coalesce(func.sum(LLMCall.output_tokens), 0),
            )
            .where(LLMCall.tenant_id == tenant_id, LLMCall.run_id.in_(run_ids))
            .group_by(LLMCall.run_id)
        )
        return {row[0]: (int(row[1]), int(row[2])) for row in rows.all()}


class ToolCallRepository:
    async def create(self, session: AsyncSession, **values: Any) -> ToolCall:
        call = ToolCall(**values)
        session.add(call)
        await session.flush()
        return call

    async def list_for_run(
        self, session: AsyncSession, *, tenant_id: uuid.UUID, run_id: uuid.UUID
    ) -> list[ToolCall]:
        result = await session.scalars(
            select(ToolCall)
            .where(ToolCall.tenant_id == tenant_id, ToolCall.run_id == run_id)
            .order_by(ToolCall.started_at, ToolCall.span_id)
        )
        return list(result)

    async def list_for_runs(
        self, session: AsyncSession, *, tenant_id: uuid.UUID, run_ids: list[uuid.UUID]
    ) -> list[ToolCall]:
        """批量取多个运行的工具调用，供会话历史一次组装。"""
        if not run_ids:
            return []
        result = await session.scalars(
            select(ToolCall)
            .where(ToolCall.tenant_id == tenant_id, ToolCall.run_id.in_(run_ids))
            .order_by(ToolCall.started_at, ToolCall.span_id)
        )
        return list(result)

    async def list_for_tool(
        self,
        session: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        tool_id: uuid.UUID,
        tool_version_id: uuid.UUID | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
        limit: int = 20,
    ) -> list[ToolCall]:
        conditions = _tool_call_conditions(
            tenant_id=tenant_id,
            tool_id=tool_id,
            tool_version_id=tool_version_id,
            start=start,
            end=end,
        )
        result = await session.scalars(
            select(ToolCall)
            .where(*conditions)
            .order_by(ToolCall.started_at.desc(), ToolCall.span_id.desc())
            .limit(limit)
        )
        return list(result)

    async def summary_for_tool(
        self,
        session: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        tool_id: uuid.UUID,
        tool_version_id: uuid.UUID | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> dict[str, Any]:
        conditions = _tool_call_conditions(
            tenant_id=tenant_id,
            tool_id=tool_id,
            tool_version_id=tool_version_id,
            start=start,
            end=end,
        )
        statement = select(
            func.count().label("total"),
            func.count().filter(ToolCall.status == CallStatus.SUCCESS).label("succeeded"),
            func.count().filter(ToolCall.status == CallStatus.FAILED).label("failed"),
            func.avg(ToolCall.latency_ms).label("avg_latency"),
        ).where(*conditions)
        row = (await session.execute(statement)).one()
        return {
            "total": int(row.total or 0),
            "succeeded": int(row.succeeded or 0),
            "failed": int(row.failed or 0),
            "avg_latency_ms": float(row.avg_latency) if row.avg_latency is not None else None,
        }

    async def error_counts_for_tool(
        self,
        session: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        tool_id: uuid.UUID,
        tool_version_id: uuid.UUID | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> list[tuple[str, int]]:
        conditions = [
            *_tool_call_conditions(
                tenant_id=tenant_id,
                tool_id=tool_id,
                tool_version_id=tool_version_id,
                start=start,
                end=end,
            ),
            ToolCall.error_code.is_not(None),
        ]
        count_label = func.count().label("count")
        statement = (
            select(ToolCall.error_code, count_label)
            .where(*conditions)
            .group_by(ToolCall.error_code)
            .order_by(count_label.desc(), ToolCall.error_code)
        )
        rows = await session.execute(statement)
        return [(str(code), int(count)) for code, count in rows.all()]


class NodeSpanRepository:
    async def create(self, session: AsyncSession, **values: Any) -> NodeSpan:
        span = NodeSpan(**values)
        session.add(span)
        await session.flush()
        return span

    async def finish(
        self,
        session: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        span_id: str,
        status: NodeSpanStatus,
        io_summary: dict[str, Any],
        ended_at: datetime,
        latency_ms: int,
    ) -> None:
        await session.execute(
            update(NodeSpan)
            .where(NodeSpan.tenant_id == tenant_id, NodeSpan.span_id == span_id)
            .values(
                status=status,
                io_summary=io_summary,
                ended_at=ended_at,
                latency_ms=latency_ms,
            )
        )

    async def list_for_run(
        self, session: AsyncSession, *, tenant_id: uuid.UUID, run_id: uuid.UUID
    ) -> list[NodeSpan]:
        result = await session.scalars(
            select(NodeSpan)
            .where(NodeSpan.tenant_id == tenant_id, NodeSpan.run_id == run_id)
            .order_by(NodeSpan.seq, NodeSpan.started_at)
        )
        return list(result)


class MetricsRepository:
    """按租户/Agent 聚合运行指标，数据来源为 execution.run（只读）。

    口径：``total`` 是窗口内全部运行；``completed`` 只含终态（成功/失败/已取消）。
    成功率、失败率与延迟分位值都只用终态运行，避免在途运行把分母撑大。
    """

    async def run_summary(
        self,
        session: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        agent_id: uuid.UUID | None,
        start: datetime | None,
        end: datetime | None,
        kind: RunKind | None = None,
        include_preview: bool = False,
    ) -> dict[str, Any]:
        conditions = _run_conditions(
            tenant_id=tenant_id,
            agent_id=agent_id,
            start=start,
            end=end,
            kind=kind,
            include_preview=include_preview,
        )
        latency = func.extract("epoch", Run.finished_at - Run.started_at) * 1000.0
        # 分位与均值只在终态运行上计算：percentile_cont 会忽略 NULL 输入
        terminal_latency = case(
            (Run.status.in_(_TERMINAL_RUN_STATUSES), latency), else_=None
        )

        statement = select(
            func.count().label("total"),
            func.count().filter(Run.status.in_(_TERMINAL_RUN_STATUSES)).label("completed"),
            func.count().filter(Run.status == RunStatus.SUCCESS).label("succeeded"),
            func.count().filter(Run.status == RunStatus.FAILED).label("failed"),
            func.count().filter(Run.status == RunStatus.CANCELLED).label("cancelled"),
            func.count(func.distinct(Run.execution_session_id)).label("sessions"),
            func.avg(terminal_latency).label("avg_latency"),
            func.percentile_cont(0.5).within_group(terminal_latency).label("p50"),
            func.percentile_cont(0.95).within_group(terminal_latency).label("p95"),
        ).where(*conditions)
        row = (await session.execute(statement)).one()
        return {
            "total": int(row.total or 0),
            "completed": int(row.completed or 0),
            "succeeded": int(row.succeeded or 0),
            "failed": int(row.failed or 0),
            "cancelled": int(row.cancelled or 0),
            "sessions": int(row.sessions or 0),
            "avg_latency_ms": float(row.avg_latency) if row.avg_latency is not None else None,
            "p50_latency_ms": float(row.p50) if row.p50 is not None else None,
            "p95_latency_ms": float(row.p95) if row.p95 is not None else None,
        }

    async def status_distribution(
        self,
        session: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        agent_id: uuid.UUID | None,
        start: datetime | None,
        end: datetime | None,
        kind: RunKind | None = None,
        include_preview: bool = False,
    ) -> dict[str, int]:
        """窗口内按运行状态计数；未出现的状态补 0，便于前端直接求和。"""
        conditions = _run_conditions(
            tenant_id=tenant_id,
            agent_id=agent_id,
            start=start,
            end=end,
            kind=kind,
            include_preview=include_preview,
        )
        count_label = func.count().label("count")
        statement = (
            select(Run.status, count_label)
            .where(*conditions)
            .group_by(Run.status)
            .order_by(Run.status)
        )
        counts = {status.value: 0 for status in RunStatus}
        for status, count in (await session.execute(statement)).all():
            key = getattr(status, "value", str(status))
            counts[key] = counts.get(key, 0) + int(count)
        return counts

    async def llm_summary(
        self,
        session: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        agent_id: uuid.UUID | None,
        start: datetime | None,
        end: datetime | None,
        kind: RunKind | None = None,
        include_preview: bool = False,
    ) -> dict[str, int]:
        """窗口内运行的模型调用次数与 Token 总量。

        归属按 ``execution.run.started_at``：跨窗口边界的长运行，
        其调用全部计入运行起始窗口，与运行统计保持同一批数据。
        """
        conditions = _run_conditions(
            tenant_id=tenant_id,
            agent_id=agent_id,
            start=start,
            end=end,
            kind=kind,
            include_preview=include_preview,
        )
        statement = (
            select(
                func.count().label("calls"),
                func.coalesce(func.sum(LLMCall.input_tokens), 0).label("input_tokens"),
                func.coalesce(func.sum(LLMCall.output_tokens), 0).label("output_tokens"),
            )
            .select_from(LLMCall)
            .join(Run, Run.id == LLMCall.run_id)
            .where(LLMCall.tenant_id == tenant_id, *conditions)
        )
        row = (await session.execute(statement)).one()
        return {
            "calls": int(row.calls or 0),
            "input_tokens": int(row.input_tokens or 0),
            "output_tokens": int(row.output_tokens or 0),
        }

    async def error_distribution(
        self,
        session: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        agent_id: uuid.UUID | None,
        start: datetime | None,
        end: datetime | None,
        kind: RunKind | None = None,
        include_preview: bool = False,
        limit: int = 5,
    ) -> list[tuple[str, int]]:
        """窗口内的错误分类汇总：失败运行的 error.code 与失败工具调用的 error_code。

        只统计失败运行，等待人工输入的运行（status=WAITING）不进入异常统计。
        """
        conditions = _run_conditions(
            tenant_id=tenant_id,
            agent_id=agent_id,
            start=start,
            end=end,
            kind=kind,
            include_preview=include_preview,
        )
        code = Run.error["code"].astext
        count_label = func.count().label("count")
        run_statement = (
            select(code.label("code"), count_label)
            .where(*conditions, Run.status == RunStatus.FAILED, code.is_not(None))
            .group_by(code)
        )
        tool_statement = (
            select(ToolCall.error_code.label("code"), count_label)
            .select_from(ToolCall)
            .join(Run, Run.id == ToolCall.run_id)
            .where(
                ToolCall.tenant_id == tenant_id,
                ToolCall.error_code.is_not(None),
                *conditions,
            )
            .group_by(ToolCall.error_code)
        )

        merged: dict[str, int] = {}
        for statement in (run_statement, tool_statement):
            for raw_code, count in (await session.execute(statement)).all():
                if raw_code is None:
                    continue
                key = str(raw_code)
                merged[key] = merged.get(key, 0) + int(count)

        ordered = sorted(merged.items(), key=lambda item: (-item[1], item[0]))
        return ordered[:limit]


class RunMetricBucketRepository:
    """小时桶的读取与增量覆盖写入。"""

    async def list_buckets(
        self,
        session: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        agent_id: uuid.UUID | None,
        start: datetime,
        end: datetime,
    ) -> list[RunMetricBucket]:
        conditions: list[Any] = [
            RunMetricBucket.tenant_id == tenant_id,
            RunMetricBucket.bucket_start >= start,
            RunMetricBucket.bucket_start < end,
        ]
        if agent_id is not None:
            conditions.append(RunMetricBucket.agent_id == agent_id)
        result = await session.scalars(
            select(RunMetricBucket)
            .where(*conditions)
            .order_by(RunMetricBucket.agent_id, RunMetricBucket.bucket_start)
        )
        return list(result)

    async def replace_buckets(
        self,
        session: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        agent_id: uuid.UUID,
        start: datetime,
        end: datetime,
        rows: list[dict[str, Any]],
    ) -> int:
        """重算窗口内的桶：先删后插，保证重复执行结果一致。"""
        await session.execute(
            RunMetricBucket.__table__.delete().where(
                RunMetricBucket.tenant_id == tenant_id,
                RunMetricBucket.agent_id == agent_id,
                RunMetricBucket.bucket_start >= start,
                RunMetricBucket.bucket_start < end,
            )
        )
        if not rows:
            return 0
        await session.execute(
            insert(RunMetricBucket.__table__),
            [{"tenant_id": tenant_id, "agent_id": agent_id, **row} for row in rows],
        )
        return len(rows)


class RunMetricsAggregationRepository:
    """把运行明细折算成小时桶（只读 execution.run 与 insight.llm_call）。"""

    async def hourly_buckets(
        self,
        session: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        start: datetime,
        end: datetime,
    ) -> list[Any]:
        latency = func.extract("epoch", Run.finished_at - Run.started_at) * 1000.0
        tokens = (
            select(
                LLMCall.run_id.label("run_id"),
                func.sum(LLMCall.input_tokens).label("input_tokens"),
                func.sum(LLMCall.output_tokens).label("output_tokens"),
            )
            .where(LLMCall.tenant_id == tenant_id)
            .group_by(LLMCall.run_id)
            .subquery()
        )
        statement = (
            select(
                func.date_trunc(literal_column("'hour'"), Run.started_at).label("bucket_start"),
                Run.agent_id.label("agent_id"),
                func.count().label("total"),
                func.count().filter(Run.status == RunStatus.SUCCESS).label("succeeded"),
                func.count().filter(Run.status == RunStatus.FAILED).label("failed"),
                func.count(func.distinct(Run.execution_session_id)).label("sessions"),
                func.percentile_cont(0.5).within_group(latency).label("p50"),
                func.percentile_cont(0.95).within_group(latency).label("p95"),
                func.coalesce(func.sum(tokens.c.input_tokens), 0).label("input_tokens"),
                func.coalesce(func.sum(tokens.c.output_tokens), 0).label("output_tokens"),
            )
            .select_from(Run)
            .outerjoin(tokens, tokens.c.run_id == Run.id)
            .where(
                Run.tenant_id == tenant_id,
                Run.kind == RunKind.INVOKE,
                # 只统计已结束的运行，运行中的桶留给下一轮重算
                Run.status.in_([RunStatus.SUCCESS, RunStatus.FAILED, RunStatus.CANCELLED]),
                Run.started_at >= start,
                Run.started_at < end,
            )
            .group_by(
                func.date_trunc(literal_column("'hour'"), Run.started_at),
                Run.agent_id,
            )
            .order_by(Run.agent_id, func.date_trunc(literal_column("'hour'"), Run.started_at))
        )
        return list((await session.execute(statement)).all())
