"""会话内容回收进程入口：``python -m agent_platform.workers.session_purge``。

同步删除已经让会话从可见集合消失，这里负责把它真正抹掉：checkpoint、
追踪记录、运行记录，最后是会话行。与 outbox 进程并列常驻。
"""

from __future__ import annotations

import argparse
import asyncio

from agent_platform.contexts.execution.application.session_purge_service import (
    session_purge_service,
)
from agent_platform.settings import get_settings
from agent_platform.shared.db import dispose_engines
from agent_platform.shared.logging import configure_logging, get_logger

logger = get_logger(__name__)


async def drain(*, limit: int) -> int:
    """清理至多 ``limit`` 条墓碑，返回本次处理数量。"""
    processed = 0
    while processed < limit:
        result = await session_purge_service.purge_one()
        if result is None:
            break
        processed += 1
    return processed


async def main() -> None:
    parser = argparse.ArgumentParser(description="回收已删除会话的残留内容")
    parser.add_argument(
        "--once",
        action="store_true",
        help="处理完当前积压后退出，便于测试与一次性运维",
    )
    args = parser.parse_args()

    settings = get_settings()
    configure_logging(settings, service="session-purge")
    logger.info(
        "session_purge.started",
        poll_interval_s=settings.session_purge_poll_interval_s,
        batch_size=settings.session_purge_batch_size,
    )
    try:
        while True:
            processed = await drain(limit=settings.session_purge_batch_size)
            if processed:
                logger.info("session_purge.batch", processed=processed)
                continue
            if args.once:
                logger.info("session_purge.drained")
                return
            await asyncio.sleep(settings.session_purge_poll_interval_s)
    finally:
        await dispose_engines()


if __name__ == "__main__":
    asyncio.run(main())
