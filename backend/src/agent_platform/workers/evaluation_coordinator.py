"""离线评估协调器进程入口：``python -m agent_platform.workers.evaluation_coordinator [--once]``。"""

from __future__ import annotations

import argparse
import asyncio

from agent_platform.contexts.evaluation.application.coordinator_service import coordinator_service
from agent_platform.settings import get_settings
from agent_platform.shared.db import dispose_engines
from agent_platform.shared.logging import configure_logging, get_logger

logger = get_logger(__name__)


async def main() -> None:
    parser = argparse.ArgumentParser(description="离线评估协调器（派发、回收、评分、收尾）")
    parser.add_argument(
        "--once",
        action="store_true",
        help="推进协调器四步状态机直到当前无状态变化后退出，便于测试与一次性排障",
    )
    args = parser.parse_args()

    settings = get_settings()
    configure_logging(settings, service="evaluation-coordinator")
    logger.info(
        "evaluation_coordinator.started",
        poll_interval_s=settings.evaluation_coordinator_poll_interval_s,
        once=args.once,
    )
    try:
        while True:
            try:
                totals = await coordinator_service.run_once()
                if any(totals.values()):
                    logger.info("evaluation_coordinator.cycle", **totals)
            except Exception:
                logger.warning("evaluation_coordinator.cycle_failed", exc_info=True)
                if args.once:
                    raise
            if args.once:
                logger.info("evaluation_coordinator.done")
                return
            await asyncio.sleep(settings.evaluation_coordinator_poll_interval_s)
    finally:
        await dispose_engines()


if __name__ == "__main__":
    asyncio.run(main())
