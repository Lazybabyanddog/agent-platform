"""会话内容回收：删除的异步阶段。

同步阶段只落墓碑（``deleted_at``），回收在这里完成。顺序是硬约束：

1. checkpoint 三表按 ``thread_id`` 精确清理（无外键，靠约定关联）；
2. 先取 ``run.id`` 再删追踪记录（追踪表按 ``run_id`` 关联，无外键）；
3. 删运行记录（级联事件与 checkpoint 引用）；
4. 最后删会话行——行还在就说明没回收完，下一轮扫描会重新捡起，因此天然可重试。

追踪表是只追加的（应用角色没有 DELETE 权限），所以整段回收必须在平台级连接下执行。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import bindparam, text
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.contexts.execution.application.session_service import STALE_BUSY_SECONDS
from agent_platform.shared.db import system_session_scope
from agent_platform.shared.logging import get_logger

logger = get_logger(__name__)

SCAN_SQL = text(
    """
    select id from execution.execution_session
    where deleted_at is not null
      and (status <> 'BUSY' or busy_since is null or busy_since < :cutoff)
    order by deleted_at
    limit 1
    for update skip locked
    """
)

CHECKPOINT_TABLES = ("checkpoint_writes", "checkpoint_blobs", "checkpoints")
TRACE_TABLES = ("tool_call", "llm_call")


@dataclass(frozen=True)
class PurgeResult:
    """单次回收的影响行数，用于日志与测试断言。"""

    session_id: uuid.UUID
    checkpoints: int
    traces: int
    runs: int
    sessions: int

    @property
    def total(self) -> int:
        return self.checkpoints + self.traces + self.runs + self.sessions


class SessionPurgeService:
    """按会话回收删除后残留的全部内容。"""

    async def purge_one(self) -> PurgeResult | None:
        """锁定一条可回收的墓碑并清理它；没有待处理会话时返回 None。

        每次调用一个独立事务，锁只覆盖当前会话，多进程可并行。
        """
        cutoff = datetime.now(UTC) - timedelta(seconds=STALE_BUSY_SECONDS)
        async with system_session_scope() as session:
            session_id = await session.scalar(SCAN_SQL, {"cutoff": cutoff})
            if session_id is None:
                return None
            result = await self.purge(session, uuid.UUID(str(session_id)))
        logger.info(
            "session_purge.recycled",
            session_id=str(result.session_id),
            checkpoints=result.checkpoints,
            traces=result.traces,
            runs=result.runs,
            sessions=result.sessions,
        )
        return result

    async def purge(self, session: AsyncSession, session_id: uuid.UUID) -> PurgeResult:
        """在给定事务内回收一条会话；调用方负责事务边界与加锁。"""
        thread_id = f"sess-{session_id}"

        checkpoints = 0
        for table in CHECKPOINT_TABLES:
            outcome = await session.execute(
                text(f"delete from agent.{table} where thread_id = :thread_id"),
                {"thread_id": thread_id},
            )
            checkpoints += int(getattr(outcome, "rowcount", 0) or 0)

        run_ids = list(
            (
                await session.execute(
                    text("select id from execution.run where execution_session_id = :sid"),
                    {"sid": session_id},
                )
            ).scalars()
        )

        traces = 0
        if run_ids:
            for table in TRACE_TABLES:
                outcome = await session.execute(
                    text(f"delete from insight.{table} where run_id in :run_ids").bindparams(
                        bindparam("run_ids", expanding=True)
                    ),
                    {"run_ids": run_ids},
                )
                traces += int(getattr(outcome, "rowcount", 0) or 0)

        run_result = await session.execute(
            text("delete from execution.run where execution_session_id = :sid"),
            {"sid": session_id},
        )
        runs = int(getattr(run_result, "rowcount", 0) or 0)

        session_result = await session.execute(
            text("delete from execution.execution_session where id = :sid"),
            {"sid": session_id},
        )
        sessions = int(getattr(session_result, "rowcount", 0) or 0)

        return PurgeResult(
            session_id=session_id,
            checkpoints=checkpoints,
            traces=traces,
            runs=runs,
            sessions=sessions,
        )


session_purge_service = SessionPurgeService()
