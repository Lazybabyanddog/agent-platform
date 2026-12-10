"""运行指标聚合进程入口：``python -m agent_platform.workers.metrics_aggregation``。

按固定间隔重算最近窗口的小时桶，趋势查询只读预聚合结果，不再扫明细。
与 outbox、session_purge 进程并列常驻。
"""

from __future__ import annotations

import argparse
import asyncio

from agent_platform.contexts.insight.application.metrics_aggregation_service import (
    metrics_aggregation_service,
)
from agent_platform.settings import get_settings
from agent_platform.shared.db import dispose_engines
from agent_platform.shared.logging import configure_logging, get_logger

logger = get_logger(__name__)


async def main() -> None:
    parser = argparse.ArgumentParser(description="按小时桶重算运行指标")
    parser.add_argument(
        "--once",
        action="store_true",
        help="重算一次最近窗口后退出，便于测试与一次性补齐",
    )
    args = parser.parse_args()

    settings = get_settings()
    configure_logging(settings, service="metrics-aggregation")
    logger.info(
        "metrics_aggregation.started",
        poll_interval_s=settings.metrics_aggregation_poll_interval_s,
        lookback_minutes=settings.metrics_aggregation_lookback_minutes,
    )
    try:
        while True:
            written = await metrics_aggregation_service.aggregate_recent(
                lookback_minutes=settings.metrics_aggregation_lookback_minutes
            )
            if written:
                logger.info("metrics_aggregation.batch", buckets=written)
            if args.once:
                logger.info("metrics_aggregation.done", buckets=written)
                return
            await asyncio.sleep(settings.metrics_aggregation_poll_interval_s)
    finally:
        await dispose_engines()


if __name__ == "__main__":
    asyncio.run(main())
