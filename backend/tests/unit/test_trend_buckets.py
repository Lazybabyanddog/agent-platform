"""趋势桶补齐：缺失小时补零、同小时多 Agent 合并。"""

from __future__ import annotations

from datetime import UTC, datetime

from agent_platform.contexts.insight.application.metrics_service import fill_trend_buckets


def _hour(hour: int) -> datetime:
    return datetime(2026, 12, 8, hour, tzinfo=UTC)


def test_missing_buckets_are_zero_filled() -> None:
    points = fill_trend_buckets(
        [(_hour(1), 4, 3, 1, 100, 50, 120.0, 300.0)],
        start=_hour(0),
        end=_hour(3),
    )

    assert [point.bucket_start for point in points] == [_hour(0), _hour(1), _hour(2), _hour(3)]
    assert points[0].total == 0
    assert points[0].success_rate == 0.0
    assert points[0].p95_latency_ms is None
    assert points[1].total == 4
    assert points[1].success_rate == 0.75
    assert points[1].input_tokens == 100
    assert points[1].output_tokens == 50


def test_same_hour_multiple_agents_are_merged() -> None:
    points = fill_trend_buckets(
        [
            (_hour(2), 2, 2, 0, 10, 5, 100.0, 200.0),
            (_hour(2), 2, 0, 2, 30, 15, 400.0, 800.0),
        ],
        start=_hour(2),
        end=_hour(2),
    )

    assert len(points) == 1
    point = points[0]
    assert (point.total, point.succeeded, point.failed) == (4, 2, 2)
    assert point.success_rate == 0.5
    assert (point.input_tokens, point.output_tokens) == (40, 20)
    # 分位数跨桶无法精确合并，取保守最大值
    assert (point.p50_latency_ms, point.p95_latency_ms) == (400.0, 800.0)
