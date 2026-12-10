"""运行指标聚合：调用量、成功率/失败率与延迟分位数。"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from agent_platform.contexts.execution.domain.enums import RunKind
from agent_platform.contexts.insight.infrastructure.repositories import (
    MetricsRepository,
    RunMetricBucketRepository,
)
from agent_platform.shared.db import session_scope
from agent_platform.shared.errors import ValidationFailedError

TREND_BUCKET_MINUTES = 60


@dataclass(frozen=True, slots=True)
class RunMetrics:
    agent_id: uuid.UUID | None
    window_start: datetime | None
    window_end: datetime | None
    total: int
    completed: int
    succeeded: int
    failed: int
    cancelled: int
    sessions: int
    success_rate: float
    failure_rate: float
    avg_latency_ms: float | None
    p50_latency_ms: float | None
    p95_latency_ms: float | None


@dataclass(frozen=True, slots=True)
class TrendPoint:
    bucket_start: datetime
    total: int
    succeeded: int
    failed: int
    success_rate: float
    input_tokens: int
    output_tokens: int
    p50_latency_ms: float | None
    p95_latency_ms: float | None


@dataclass(frozen=True, slots=True)
class RunTrend:
    agent_id: uuid.UUID | None
    bucket_minutes: int
    window_start: datetime
    window_end: datetime
    points: list[TrendPoint]
    # 窗口内是否真的存在预聚合桶；全零补位不代表"这段时间没有运行"
    has_data: bool = True


@dataclass(frozen=True, slots=True)
class RunOverview:
    """窗口级概览：运行统计、状态分布、模型调用与异常分布共用同一窗口。"""

    agent_id: uuid.UUID | None
    window_start: datetime
    window_end: datetime
    total: int
    completed: int
    succeeded: int
    failed: int
    cancelled: int
    success_rate: float
    failure_rate: float
    avg_latency_ms: float | None
    p50_latency_ms: float | None
    p95_latency_ms: float | None
    status_counts: dict[str, int]
    model_calls: int
    input_tokens: int
    output_tokens: int
    errors: list[tuple[str, int]]


class MetricsService:
    def __init__(self) -> None:
        self._repository = MetricsRepository()

    async def run_metrics(
        self,
        *,
        tenant_id: uuid.UUID,
        agent_id: uuid.UUID | None,
        start: datetime | None,
        end: datetime | None,
        kind: RunKind | None = None,
        include_preview: bool = False,
    ) -> RunMetrics:
        if start is not None and end is not None and start >= end:
            raise ValidationFailedError.for_field("start", "must be before end")

        async with session_scope(tenant_id) as session:
            summary = await self._repository.run_summary(
                session,
                tenant_id=tenant_id,
                agent_id=agent_id,
                start=start,
                end=end,
                kind=kind,
                include_preview=include_preview,
            )

        total = summary["total"]
        completed = summary["completed"]
        succeeded = summary["succeeded"]
        failed = summary["failed"]
        return RunMetrics(
            agent_id=agent_id,
            window_start=start,
            window_end=end,
            total=total,
            completed=completed,
            succeeded=succeeded,
            failed=failed,
            cancelled=summary["cancelled"],
            sessions=summary["sessions"],
            # 成功率以终态为分母：在途运行不参与，已取消的运行计入分母但不计入失败
            success_rate=round(succeeded / completed, 4) if completed else 0.0,
            failure_rate=round(failed / completed, 4) if completed else 0.0,
            avg_latency_ms=summary["avg_latency_ms"],
            p50_latency_ms=summary["p50_latency_ms"],
            p95_latency_ms=summary["p95_latency_ms"],
        )

    async def overview(
        self,
        *,
        tenant_id: uuid.UUID,
        agent_id: uuid.UUID | None,
        start: datetime,
        end: datetime,
        kind: RunKind | None = None,
        include_preview: bool = False,
    ) -> RunOverview:
        """一次查询返回窗口级概览；所有指标在同一事务、同一窗口内计算。"""
        if start >= end:
            raise ValidationFailedError.for_field("start", "must be before end")

        async with session_scope(tenant_id) as session:
            repository = self._repository
            summary = await repository.run_summary(
                session,
                tenant_id=tenant_id,
                agent_id=agent_id,
                start=start,
                end=end,
                kind=kind,
                include_preview=include_preview,
            )
            status_counts = await repository.status_distribution(
                session,
                tenant_id=tenant_id,
                agent_id=agent_id,
                start=start,
                end=end,
                kind=kind,
                include_preview=include_preview,
            )
            llm = await repository.llm_summary(
                session,
                tenant_id=tenant_id,
                agent_id=agent_id,
                start=start,
                end=end,
                kind=kind,
                include_preview=include_preview,
            )
            errors = await repository.error_distribution(
                session,
                tenant_id=tenant_id,
                agent_id=agent_id,
                start=start,
                end=end,
                kind=kind,
                include_preview=include_preview,
            )

        completed = summary["completed"]
        return RunOverview(
            agent_id=agent_id,
            window_start=start,
            window_end=end,
            total=summary["total"],
            completed=completed,
            succeeded=summary["succeeded"],
            failed=summary["failed"],
            cancelled=summary["cancelled"],
            success_rate=round(summary["succeeded"] / completed, 4) if completed else 0.0,
            failure_rate=round(summary["failed"] / completed, 4) if completed else 0.0,
            avg_latency_ms=summary["avg_latency_ms"],
            p50_latency_ms=summary["p50_latency_ms"],
            p95_latency_ms=summary["p95_latency_ms"],
            status_counts=status_counts,
            model_calls=llm["calls"],
            input_tokens=llm["input_tokens"],
            output_tokens=llm["output_tokens"],
            errors=errors,
        )


    async def run_trend(
        self,
        *,
        tenant_id: uuid.UUID,
        agent_id: uuid.UUID | None,
        start: datetime,
        end: datetime,
    ) -> RunTrend:
        """按小时桶返回趋势；缺失的桶补零，保证序列连续。"""
        if start >= end:
            raise ValidationFailedError.for_field("start", "must be before end")

        async with session_scope(tenant_id) as session:
            buckets = await RunMetricBucketRepository().list_buckets(
                session, tenant_id=tenant_id, agent_id=agent_id, start=start, end=end
            )

        return RunTrend(
            agent_id=agent_id,
            bucket_minutes=TREND_BUCKET_MINUTES,
            window_start=start,
            window_end=end,
            has_data=bool(buckets),
            points=fill_trend_buckets(
                [
                    (
                        bucket.bucket_start,
                        bucket.total,
                        bucket.succeeded,
                        bucket.failed,
                        bucket.input_tokens,
                        bucket.output_tokens,
                        bucket.p50_latency_ms,
                        bucket.p95_latency_ms,
                    )
                    for bucket in buckets
                ],
                start=start,
                end=end,
            ),
        )


def _floor_to_hour(moment: datetime) -> datetime:
    return moment.astimezone(UTC).replace(minute=0, second=0, microsecond=0)


def fill_trend_buckets(
    buckets: list[tuple[datetime, int, int, int, int, int, float | None, float | None]],
    *,
    start: datetime,
    end: datetime,
) -> list[TrendPoint]:
    """把稀疏桶铺成连续小时序列；同一小时多个 Agent 合并计数。

    分位数无法跨桶精确合并，取各 Agent 桶内的最大值作为保守近似。
    """
    merged: dict[datetime, dict[str, float | int | None]] = {}
    for (
        bucket_start,
        total,
        succeeded,
        failed,
        input_tokens,
        output_tokens,
        p50,
        p95,
    ) in buckets:
        key = _floor_to_hour(bucket_start)
        current = merged.setdefault(
            key,
            {
                "total": 0,
                "succeeded": 0,
                "failed": 0,
                "input_tokens": 0,
                "output_tokens": 0,
                "p50": None,
                "p95": None,
            },
        )
        current["total"] = int(current["total"] or 0) + total
        current["succeeded"] = int(current["succeeded"] or 0) + succeeded
        current["failed"] = int(current["failed"] or 0) + failed
        current["input_tokens"] = int(current["input_tokens"] or 0) + input_tokens
        current["output_tokens"] = int(current["output_tokens"] or 0) + output_tokens
        for field in ("p50", "p95"):
            value = p50 if field == "p50" else p95
            previous = current[field]
            if value is not None:
                current[field] = value if previous is None else max(previous, value)

    points: list[TrendPoint] = []
    cursor = _floor_to_hour(start)
    limit = _floor_to_hour(end)
    while cursor <= limit:
        item = merged.get(cursor)
        total = int(item["total"]) if item else 0
        succeeded = int(item["succeeded"]) if item else 0
        points.append(
            TrendPoint(
                bucket_start=cursor,
                total=total,
                succeeded=succeeded,
                failed=int(item["failed"]) if item else 0,
                success_rate=round(succeeded / total, 4) if total else 0.0,
                input_tokens=int(item["input_tokens"]) if item else 0,
                output_tokens=int(item["output_tokens"]) if item else 0,
                p50_latency_ms=float(item["p50"]) if item and item["p50"] is not None else None,
                p95_latency_ms=float(item["p95"]) if item and item["p95"] is not None else None,
            )
        )
        cursor += timedelta(minutes=TREND_BUCKET_MINUTES)
    return points


__all__ = [
    "MetricsService",
    "RunMetrics",
    "RunOverview",
    "RunTrend",
    "TrendPoint",
    "fill_trend_buckets",
]
