"""execution 上下文的仓储。"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import String, and_, cast, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.contexts.agent.domain.enums import Environment
from agent_platform.contexts.agent.infrastructure.tables import AgentVersion
from agent_platform.contexts.execution.domain.enums import (
    RunKind,
    RunStatus,
    SessionStatus,
    WorkerStatus,
)
from agent_platform.contexts.execution.infrastructure.tables import (
    CheckpointRef,
    ExecutionEvent,
    ExecutionSession,
    Run,
    WorkerInstance,
)


class RunRepository:
    async def create(
        self, session: AsyncSession, *, tenant_id: uuid.UUID, **values: Any
    ) -> Run:
        run = Run(tenant_id=tenant_id, **values)
        session.add(run)
        await session.flush()
        return run

    async def by_id(
        self, session: AsyncSession, *, tenant_id: uuid.UUID, run_id: uuid.UUID
    ) -> Run | None:
        return await session.scalar(
            select(Run).where(Run.tenant_id == tenant_id, Run.id == run_id)
        )

    async def count_for_agent(
        self, session: AsyncSession, *, tenant_id: uuid.UUID, agent_id: uuid.UUID
    ) -> int:
        return int(
            await session.scalar(
                select(func.count())
                .select_from(Run)
                .where(Run.tenant_id == tenant_id, Run.agent_id == agent_id)
            )
            or 0
        )

    async def latest_preview_for_config(
        self,
        session: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        agent_id: uuid.UUID,
        config_hash: str,
    ) -> Run | None:
        return await session.scalar(
            select(Run)
            .where(
                Run.tenant_id == tenant_id,
                Run.agent_id == agent_id,
                Run.kind == RunKind.PREVIEW,
                Run.config_hash == config_hash,
            )
            .order_by(Run.started_at.desc())
            .limit(1)
        )

    async def list_runs(
        self,
        session: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        agent_id: uuid.UUID | None = None,
        kind: RunKind | None = None,
        status: RunStatus | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
        q: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[Run], int]:
        conditions: list[Any] = [Run.tenant_id == tenant_id]
        if agent_id is not None:
            conditions.append(Run.agent_id == agent_id)
        if kind is not None:
            conditions.append(Run.kind == kind)
        if status is not None:
            conditions.append(Run.status == status)
        if start is not None:
            conditions.append(Run.started_at >= start)
        if end is not None:
            conditions.append(Run.started_at < end)
        if q:
            # 运行标识按 uuid 文本包含匹配；去掉连字符后两种输入形式都能命中
            needle = q.strip().lower().replace("-", "")
            if needle:
                conditions.append(
                    func.replace(cast(Run.id, String), "-", "").ilike(f"%{needle}%")
                )

        total = int(
            await session.scalar(select(func.count()).select_from(Run).where(*conditions)) or 0
        )
        rows = await session.scalars(
            select(Run)
            .where(*conditions)
            .order_by(Run.started_at.desc(), Run.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        return list(rows), total

    async def list_for_session(
        self,
        session: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        execution_session_id: uuid.UUID,
    ) -> list[Run]:
        """会话内的运行，按开始时间升序：历史轮次依此对齐。"""
        rows = await session.scalars(
            select(Run)
            .where(
                Run.tenant_id == tenant_id,
                Run.execution_session_id == execution_session_id,
            )
            .order_by(Run.started_at, Run.id)
        )
        return list(rows)

    async def finish(
        self,
        session: AsyncSession,
        run: Run,
        *,
        status: RunStatus,
        finished_at: datetime,
        error: dict[str, Any] | None = None,
    ) -> None:
        run.status = status
        run.finished_at = finished_at
        run.error = error

    async def claim(
        self,
        session: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        run_id: uuid.UUID,
        worker_id: str,
        now: datetime,
        lease_expires_at: datetime,
    ) -> bool:
        """原子抢占：待执行/已排队 → 执行中，写入执行所有权与租约并递增尝试次数。

        并发下只有一条语句能把状态推进到 RUNNING；取消请求已写入的任务不会被领取。
        """
        stmt = (
            update(Run)
            .where(
                Run.tenant_id == tenant_id,
                Run.id == run_id,
                Run.status.in_([RunStatus.PENDING, RunStatus.QUEUED]),
                Run.cancel_requested_at.is_(None),
            )
            .values(
                status=RunStatus.RUNNING,
                worker_id=worker_id,
                attempt_no=Run.attempt_no + 1,
                lease_expires_at=lease_expires_at,
                heartbeat_at=now,
                dispatched_at=now,
                started_at=now,
            )
            .execution_options(synchronize_session=False)
        )
        result = await session.execute(stmt)
        return result.rowcount == 1

    async def mark_queued(
        self,
        session: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        run_id: uuid.UUID,
        now: datetime,
    ) -> None:
        await session.execute(
            update(Run)
            .where(
                Run.tenant_id == tenant_id,
                Run.id == run_id,
                Run.status == RunStatus.PENDING,
            )
            .values(status=RunStatus.QUEUED, queued_at=now)
            .execution_options(synchronize_session=False)
        )

    async def renew_lease(
        self,
        session: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        run_id: uuid.UUID,
        worker_id: str,
        now: datetime,
        lease_expires_at: datetime,
    ) -> bool:
        """执行期间续约：仅当仍由当前 Worker 持有所有权时生效。"""
        result = await session.execute(
            update(Run)
            .where(
                Run.tenant_id == tenant_id,
                Run.id == run_id,
                Run.status == RunStatus.RUNNING,
                Run.worker_id == worker_id,
            )
            .values(heartbeat_at=now, lease_expires_at=lease_expires_at)
            .execution_options(synchronize_session=False)
        )
        return result.rowcount == 1

    async def finish_if_owner(
        self,
        session: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        run_id: uuid.UUID,
        worker_id: str,
        attempt_no: int,
        status: RunStatus,
        now: datetime,
        error: dict[str, Any] | None = None,
    ) -> bool:
        """fencing 写入：只有当前所有权（worker + attempt）匹配才落终态。"""
        result = await session.execute(
            update(Run)
            .where(
                Run.tenant_id == tenant_id,
                Run.id == run_id,
                Run.worker_id == worker_id,
                Run.attempt_no == attempt_no,
                Run.status.in_([RunStatus.RUNNING, RunStatus.WAITING]),
            )
            .values(
                status=status,
                finished_at=now,
                error=error,
                lease_expires_at=None,
            )
            .execution_options(synchronize_session=False)
        )
        return result.rowcount == 1

    async def mark_waiting(
        self,
        session: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        run_id: uuid.UUID,
        worker_id: str,
        attempt_no: int,
        now: datetime,
        interrupt_payload: dict[str, Any],
    ) -> bool:
        result = await session.execute(
            update(Run)
            .where(
                Run.tenant_id == tenant_id,
                Run.id == run_id,
                Run.worker_id == worker_id,
                Run.attempt_no == attempt_no,
                Run.status == RunStatus.RUNNING,
            )
            .values(
                status=RunStatus.WAITING,
                lease_expires_at=None,
                heartbeat_at=now,
                error={"code": "WAITING", "interrupt": interrupt_payload},
            )
            .execution_options(synchronize_session=False)
        )
        return result.rowcount == 1

    async def claim_resume(
        self,
        session: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        run_id: uuid.UUID,
        worker_id: str,
        now: datetime,
        lease_expires_at: datetime,
    ) -> bool:
        """恢复等待中的任务：WAITING → RUNNING，重新写入所有权并递增尝试次数。"""
        result = await session.execute(
            update(Run)
            .where(
                Run.tenant_id == tenant_id,
                Run.id == run_id,
                Run.status == RunStatus.WAITING,
                Run.cancel_requested_at.is_(None),
            )
            .values(
                status=RunStatus.RUNNING,
                worker_id=worker_id,
                attempt_no=Run.attempt_no + 1,
                lease_expires_at=lease_expires_at,
                heartbeat_at=now,
                error=None,
            )
            .execution_options(synchronize_session=False)
        )
        return result.rowcount == 1

    async def mark_cancelled(
        self,
        session: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        run_id: uuid.UUID,
        now: datetime,
        reason: str,
    ) -> bool:
        """取消：仅对非终态任务生效，直接进入取消终态。"""
        result = await session.execute(
            update(Run)
            .where(
                Run.tenant_id == tenant_id,
                Run.id == run_id,
                Run.status.in_(
                    [RunStatus.PENDING, RunStatus.QUEUED, RunStatus.RUNNING, RunStatus.WAITING]
                ),
            )
            .values(
                status=RunStatus.CANCELLED,
                finished_at=now,
                cancel_requested_at=now,
                cancel_reason=reason,
                lease_expires_at=None,
            )
            .execution_options(synchronize_session=False)
        )
        return result.rowcount == 1

    async def request_cancel(
        self,
        session: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        run_id: uuid.UUID,
        now: datetime,
        reason: str,
    ) -> bool:
        result = await session.execute(
            update(Run)
            .where(
                Run.tenant_id == tenant_id,
                Run.id == run_id,
                Run.status.in_(
                    [RunStatus.PENDING, RunStatus.QUEUED, RunStatus.RUNNING, RunStatus.WAITING]
                ),
                Run.cancel_requested_at.is_(None),
            )
            .values(cancel_requested_at=now, cancel_reason=reason)
            .execution_options(synchronize_session=False)
        )
        return result.rowcount == 1

    async def list_expired_running(
        self,
        session: AsyncSession,
        *,
        now: datetime,
        limit: int = 100,
    ) -> list[Run]:
        """跨租户扫描执行所有权过期的运行，供失效恢复重新投递。"""
        return list(
            await session.scalars(
                select(Run)
                .where(
                    Run.status == RunStatus.RUNNING,
                    Run.lease_expires_at.is_not(None),
                    Run.lease_expires_at < now,
                )
                .order_by(Run.started_at)
                .limit(limit)
            )
        )


class ExecutionSessionRepository:
    """会话唯一键寻址、运行抢占与活跃时间维护。

    抢占用条件更新实现（IDLE 或 BUSY 但已超时），并发下只有一条语句能成功，
    不需要额外加锁；会话之间互不影响。
    """

    async def by_scope(
        self,
        session: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        agent_id: uuid.UUID,
        env: Environment,
        kind: RunKind,
        session_key: str,
    ) -> ExecutionSession | None:
        return await session.scalar(
            select(ExecutionSession).where(
                ExecutionSession.tenant_id == tenant_id,
                ExecutionSession.agent_id == agent_id,
                ExecutionSession.env == env,
                ExecutionSession.kind == kind,
                ExecutionSession.session_key == session_key,
                # 墓碑不参与寻址：标识已释放，再次使用按新会话处理
                ExecutionSession.deleted_at.is_(None),
            )
        )

    async def by_id(
        self,
        session: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        session_id: uuid.UUID,
    ) -> ExecutionSession | None:
        return await session.scalar(
            select(ExecutionSession).where(
                ExecutionSession.tenant_id == tenant_id,
                ExecutionSession.id == session_id,
                ExecutionSession.deleted_at.is_(None),
            )
        )

    async def create(
        self,
        session: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        agent_id: uuid.UUID,
        env: Environment,
        kind: RunKind,
        session_key: str,
        expires_at: datetime,
        agent_release_id: uuid.UUID | None = None,
        agent_version_id: uuid.UUID | None = None,
        preview_snapshot: dict[str, Any] | None = None,
        created_by: uuid.UUID | None = None,
        title: str | None = None,
    ) -> ExecutionSession:
        row = ExecutionSession(
            tenant_id=tenant_id,
            agent_id=agent_id,
            env=env,
            kind=kind,
            session_key=session_key,
            agent_release_id=agent_release_id,
            agent_version_id=agent_version_id,
            preview_snapshot=preview_snapshot,
            created_by=created_by,
            title=title,
            turn_count=0,
            status=SessionStatus.IDLE,
            last_active_at=datetime.now(tz=expires_at.tzinfo),
            expires_at=expires_at,
        )
        session.add(row)
        await session.flush()
        return row

    async def acquire(
        self,
        session: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        session_id: uuid.UUID,
        now: datetime,
        stale_before: datetime,
        lease_expires_at: datetime | None = None,
    ) -> bool:
        """IDLE → BUSY；持有者崩溃才允许抢占。

        - 有租约：租约过期（持有者未续约）才抢占；
        - 无租约（存量行）：busy_since 超时抢占，向后兼容旧行为。
        """
        statement = (
            update(ExecutionSession)
            .where(
                ExecutionSession.tenant_id == tenant_id,
                ExecutionSession.id == session_id,
                or_(
                    ExecutionSession.status == SessionStatus.IDLE,
                    ExecutionSession.busy_since.is_(None),
                    and_(
                        ExecutionSession.lease_expires_at.is_not(None),
                        ExecutionSession.lease_expires_at < now,
                    ),
                    and_(
                        ExecutionSession.lease_expires_at.is_(None),
                        ExecutionSession.busy_since < stale_before,
                    ),
                ),
            )
            .values(
                status=SessionStatus.BUSY,
                busy_since=now,
                lease_expires_at=lease_expires_at,
                heartbeat_at=now,
            )
            .execution_options(synchronize_session=False)
        )
        result = await session.execute(statement)
        return result.rowcount == 1

    async def release(
        self,
        session: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        session_id: uuid.UUID,
        now: datetime,
        expires_at: datetime,
    ) -> None:
        statement = (
            update(ExecutionSession)
            .where(
                ExecutionSession.tenant_id == tenant_id,
                ExecutionSession.id == session_id,
            )
            .values(
                status=SessionStatus.IDLE,
                busy_since=None,
                lease_expires_at=None,
                heartbeat_at=None,
                last_active_at=now,
                expires_at=expires_at,
            )
            .execution_options(synchronize_session=False)
        )
        await session.execute(statement)

    async def release_idle(
        self,
        session: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        session_id: uuid.UUID,
        now: datetime,
    ) -> None:
        """Worker 执行完成后释放会话租约：只回到 IDLE，不改变过期时间。"""
        statement = (
            update(ExecutionSession)
            .where(
                ExecutionSession.tenant_id == tenant_id,
                ExecutionSession.id == session_id,
            )
            .values(
                status=SessionStatus.IDLE,
                busy_since=None,
                lease_expires_at=None,
                heartbeat_at=None,
                last_active_at=now,
            )
            .execution_options(synchronize_session=False)
        )
        await session.execute(statement)

    async def renew_lease(
        self,
        session: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        session_id: uuid.UUID,
        now: datetime,
        lease_expires_at: datetime,
    ) -> None:
        statement = (
            update(ExecutionSession)
            .where(
                ExecutionSession.tenant_id == tenant_id,
                ExecutionSession.id == session_id,
                ExecutionSession.status == SessionStatus.BUSY,
            )
            .values(heartbeat_at=now, lease_expires_at=lease_expires_at)
            .execution_options(synchronize_session=False)
        )
        await session.execute(statement)

    async def record_turn(
        self,
        session: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        session_id: uuid.UUID,
        title: str | None = None,
        now: datetime,
    ) -> None:
        """一轮成功受理后累加轮数，首轮同时写入标题（仅在标题为空时）。"""
        values: dict[str, Any] = {
            "turn_count": ExecutionSession.turn_count + 1,
            "last_active_at": now,
        }
        statement = (
            update(ExecutionSession)
            .where(
                ExecutionSession.tenant_id == tenant_id,
                ExecutionSession.id == session_id,
            )
            .values(**values)
            .execution_options(synchronize_session=False)
        )
        if title:
            statement = statement.values(
                title=func.coalesce(ExecutionSession.title, title)
            )
        await session.execute(statement)

    async def mark_deleted(
        self, session: AsyncSession, row: ExecutionSession, *, now: datetime
    ) -> None:
        """落删除墓碑：会话立即从可见集合消失，内容交由清理进程回收。

        不在这里物理删除：Run.execution_session_id 是 ON DELETE SET NULL，
        删行会切断回收进程定位子数据的唯一线索。
        """
        row.deleted_at = now
        row.status = SessionStatus.IDLE
        row.busy_since = None
        await session.flush()

    async def list_for_agent(
        self,
        session: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        agent_id: uuid.UUID,
        kind: RunKind | None = None,
        env: Environment | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
        owner_id: uuid.UUID | None = None,
        include_expired: bool = True,
        now: datetime | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[tuple[ExecutionSession, int | None]], int]:
        conditions: list[Any] = [
            ExecutionSession.tenant_id == tenant_id,
            ExecutionSession.agent_id == agent_id,
            # 已删除的会话不进列表，与其待回收的内容无关
            ExecutionSession.deleted_at.is_(None),
        ]
        if kind is not None:
            conditions.append(ExecutionSession.kind == kind)
        if env is not None:
            conditions.append(ExecutionSession.env == env)
        if start is not None:
            conditions.append(ExecutionSession.last_active_at >= start)
        if end is not None:
            conditions.append(ExecutionSession.last_active_at < end)
        if owner_id is not None:
            # 本人会话 + 未记录归属的存量会话；其他成员的会话不可见
            conditions.append(
                or_(
                    ExecutionSession.created_by == owner_id,
                    ExecutionSession.created_by.is_(None),
                )
            )
        if not include_expired:
            conditions.append(ExecutionSession.expires_at > (now or datetime.now(UTC)))

        total = int(
            await session.scalar(
                select(func.count()).select_from(ExecutionSession).where(*conditions)
            )
            or 0
        )
        rows = await session.execute(
            select(ExecutionSession, AgentVersion.version_no)
            .outerjoin(AgentVersion, AgentVersion.id == ExecutionSession.agent_version_id)
            .where(*conditions)
            .order_by(ExecutionSession.last_active_at.desc(), ExecutionSession.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        return [(row[0], row[1]) for row in rows], total


class ExecutionEventRepository:
    async def next_seq(self, session: AsyncSession, *, run_id: uuid.UUID) -> int:
        current = await session.scalar(
            select(func.max(ExecutionEvent.seq)).where(ExecutionEvent.run_id == run_id)
        )
        return int(current or 0) + 1

    async def append(
        self,
        session: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        run_id: uuid.UUID,
        type: str,
        payload: dict[str, Any],
    ) -> ExecutionEvent:
        event = ExecutionEvent(
            tenant_id=tenant_id,
            run_id=run_id,
            seq=await self.next_seq(session, run_id=run_id),
            type=type,
            payload=payload,
        )
        session.add(event)
        await session.flush()
        return event

    async def list_for_run(
        self, session: AsyncSession, *, tenant_id: uuid.UUID, run_id: uuid.UUID
    ) -> list[ExecutionEvent]:
        return list(
            await session.scalars(
                select(ExecutionEvent)
                .where(ExecutionEvent.tenant_id == tenant_id, ExecutionEvent.run_id == run_id)
                .order_by(ExecutionEvent.seq)
            )
        )

    async def completed_output(
        self, session: AsyncSession, *, tenant_id: uuid.UUID, run_id: uuid.UUID
    ) -> str | None:
        payload = await session.scalar(
            select(ExecutionEvent.payload)
            .where(
                ExecutionEvent.tenant_id == tenant_id,
                ExecutionEvent.run_id == run_id,
                ExecutionEvent.type == "run.completed",
            )
            .order_by(ExecutionEvent.seq.desc())
            .limit(1)
        )
        if payload is None:
            return None
        return payload.get("output")


class CheckpointRepository:
    async def record(
        self,
        session: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        run_id: uuid.UUID,
        thread_id: str,
        checkpoint_id: str,
    ) -> CheckpointRef:
        ref = CheckpointRef(
            tenant_id=tenant_id,
            run_id=run_id,
            thread_id=thread_id,
            checkpoint_id=checkpoint_id,
        )
        session.add(ref)
        await session.flush()
        return ref

    async def by_run(
        self, session: AsyncSession, *, tenant_id: uuid.UUID, run_id: uuid.UUID
    ) -> CheckpointRef | None:
        return await session.scalar(
            select(CheckpointRef).where(
                CheckpointRef.tenant_id == tenant_id, CheckpointRef.run_id == run_id
            )
        )


class WorkerInstanceRepository:
    """Worker 注册、心跳与负载指标（平台级，跨租户共享，使用系统连接访问）。"""

    async def upsert(
        self,
        session: AsyncSession,
        *,
        worker_id: str,
        hostname: str,
        now: datetime,
        max_concurrency: int,
        running_count: int,
        cpu_usage: float | None = None,
        memory_usage: float | None = None,
    ) -> WorkerInstance:
        row = await session.scalar(
            select(WorkerInstance).where(WorkerInstance.worker_id == worker_id)
        )
        if row is None:
            row = WorkerInstance(
                worker_id=worker_id,
                hostname=hostname,
                status=WorkerStatus.ONLINE,
                max_concurrency=max_concurrency,
                running_count=running_count,
                cpu_usage=cpu_usage,
                memory_usage=memory_usage,
                last_heartbeat=now,
            )
            session.add(row)
        else:
            row.hostname = hostname
            row.status = WorkerStatus.ONLINE
            row.max_concurrency = max_concurrency
            row.running_count = running_count
            row.cpu_usage = cpu_usage
            row.memory_usage = memory_usage
            row.last_heartbeat = now
        await session.flush()
        return row

    async def list_all(self, session: AsyncSession) -> list[WorkerInstance]:
        return list(
            await session.scalars(
                select(WorkerInstance).order_by(WorkerInstance.created_at)
            )
        )

    async def mark_stale_offline(
        self, session: AsyncSession, *, stale_before: datetime
    ) -> int:
        result = await session.execute(
            update(WorkerInstance)
            .where(
                WorkerInstance.status == WorkerStatus.ONLINE,
                WorkerInstance.last_heartbeat < stale_before,
            )
            .values(status=WorkerStatus.OFFLINE)
            .execution_options(synchronize_session=False)
        )
        return result.rowcount
