"""运行指标预聚合：把已结束的运行折算成小时桶，供趋势查询只读。

重算窗口固定向下对齐到小时并覆盖执行，重复运行结果一致；每次只处理最近窗口，
避免随数据增长退化成全量扫描。
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Any

from agent_platform.contexts.execution.domain.enums import RunStatus
from agent_platform.contexts.insight.infrastructure.repositories import (
    RunMetricBucketRepository,
    RunMetricsAggregationRepository,
)
from agent_platform.shared.db import session_scope
from agent_platform.shared.logging import get_logger

logger = get_logger(__name__)

BUCKET_MINUTES = 60

TERMINAL_STATUSES = (RunStatus.SUCCESS, RunStatus.FAILED, RunStatus.CANCELLED)


def floor_to_hour(moment: datetime) -> datetime:
    return moment.astimezone(UTC).replace(minute=0, second=0, microsecond=0)


class MetricsAggregationService:
    async def aggregate(
        self,
        *,
        start: datetime,
        end: datetime,
    ) -> int:
        """重算 [start, end) 内的小时桶，返回写入的桶数量。"""
        window_start = floor_to_hour(start)
        if window_start >= end:
            return 0

        async with session_scope() as session:
            rows = await RunMetricsAggregationRepository().hourly_buckets(
                session, start=window_start, end=end
            )
            grouped: dict[uuid.UUID, list[dict[str, Any]]] = defaultdict(list)
            for row in rows:
                grouped[row.agent_id].append(
                    {
                        "bucket_start": row.bucket_start,
                        "bucket_minutes": BUCKET_MINUTES,
                        "total": int(row.total or 0),
                        "succeeded": int(row.succeeded or 0),
                        "failed": int(row.failed or 0),
                        "sessions": int(row.sessions or 0),
                        "input_tokens": int(row.input_tokens or 0),
                        "output_tokens": int(row.output_tokens or 0),
                        "p50_latency_ms": float(row.p50) if row.p50 is not None else None,
                        "p95_latency_ms": float(row.p95) if row.p95 is not None else None,
                    }
                )
            written = 0
            for agent_id, buckets in grouped.items():
                written += await RunMetricBucketRepository().replace_buckets(
                    session,
                    agent_id=agent_id,
                    start=window_start,
                    end=end,
                    rows=buckets,
                )
        return written

    async def aggregate_recent(self, *, lookback_minutes: int) -> int:
        """按全局时间窗口重算最近的小时桶；失败只记录日志，不中断调度。"""
        end = datetime.now(UTC)
        start = floor_to_hour(end - timedelta(minutes=lookback_minutes))
        try:
            return await self.aggregate(start=start, end=end)
        except Exception:  # noqa: BLE001 - 聚合失败不影响调度器
            logger.warning("metrics.aggregate_failed", exc_info=True)
            return 0


metrics_aggregation_service = MetricsAggregationService()

__all__ = ["BUCKET_MINUTES", "MetricsAggregationService", "floor_to_hour", "metrics_aggregation_service"]
