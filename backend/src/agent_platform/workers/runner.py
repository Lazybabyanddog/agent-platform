"""执行 Worker 进程入口：``python -m agent_platform.workers.runner``。

消费任务队列（``run.dispatch`` / ``run.resume``），原子抢占 Run 后执行，
执行期间周期续约并检查取消标志；同时注册自身实例、周期上报心跳与负载，
并扫描租约过期的执行中任务做失效恢复。

可靠性分层：
- outbox 事务  -> DB 提交 ⟹ MQ 必有消息（at-least-once 投递）
- consumer ack -> 消息被可靠消费（消费确认）
- lease + attempt_no -> 崩溃后重调度，旧所有权结果不覆盖（fencing）
"""

from __future__ import annotations

import asyncio
import json
import socket
import uuid
from datetime import UTC, datetime, timedelta

import aio_pika

from agent_platform.contexts.execution.application.invocation_service import (
    invocation_service,
)
from agent_platform.contexts.execution.infrastructure.repositories import (
    RunRepository,
    WorkerInstanceRepository,
)
from agent_platform.settings import get_settings
from agent_platform.shared.db import dispose_engines, session_scope, system_session_scope
from agent_platform.shared.logging import configure_logging, get_logger
from agent_platform.shared.messaging.envelope import EXCHANGE_NAME
from agent_platform.shared.messaging.outbox import record_event

logger = get_logger(__name__)


class TaskWorker:
    def __init__(self, worker_id: str, max_concurrency: int) -> None:
        self._settings = get_settings()
        self._worker_id = worker_id
        self._semaphore = asyncio.Semaphore(max_concurrency)
        self._running: set[uuid.UUID] = set()
        self._connection: aio_pika.abc.AbstractRobustConnection | None = None
        self._channel: aio_pika.abc.AbstractRobustChannel | None = None
        # psutil 首次 cpu_percent 必返回 0.0，先预热一次，避免首个心跳把负载报成空载
        self._cpu_primed = False

    async def _setup_consumer(self) -> None:
        self._connection = await aio_pika.connect_robust(self._settings.rabbitmq_url)
        self._channel = await self._connection.channel()
        # prefetch：限制未确认消息数，控制单 Worker 并发
        await self._channel.set_qos(prefetch_count=self._settings.worker_max_concurrency)
        exchange = await self._channel.declare_exchange(
            self._settings.events_exchange, aio_pika.ExchangeType.TOPIC, durable=True
        )
        # 死信：处理异常的消息进入 DLQ，避免无限 requeue
        dlx = await self._channel.declare_exchange(
            "agent_platform.tasks.dlx", aio_pika.ExchangeType.FANOUT, durable=True
        )
        dlq = await self._channel.declare_queue(
            "agent_platform.tasks.dlq", durable=True
        )
        await dlq.bind(dlx)
        queue = await self._channel.declare_queue(
            self._settings.task_queue_name,
            durable=True,
            arguments={"x-dead-letter-exchange": "agent_platform.tasks.dlx"},
        )
        for key in self._settings.task_routing_keys:
            await queue.bind(exchange, routing_key=key)
        await queue.consume(self._on_message)

    async def _on_message(self, message: aio_pika.abc.AbstractIncomingMessage) -> None:
        async with self._semaphore:
            async with message.process():
                await self._handle(message)

    async def _handle(self, message: aio_pika.abc.AbstractIncomingMessage) -> None:
        # 消息体是 EventEnvelope.to_dict() 的结果，任务字段在 payload 内
        body = json.loads(message.body)
        inner = body.get("payload") or {}
        run_id = uuid.UUID(inner["run_id"])
        tenant_id = uuid.UUID(body["tenant_id"])
        trace_id = body.get("trace_id") or inner.get("trace_id")
        resume_value = inner.get("resume_value")

        if resume_value is not None:
            await self._handle_resume(
                tenant_id=tenant_id, run_id=run_id, resume_value=resume_value
            )
            return

        now = datetime.now(UTC)
        lease_expires_at = now + timedelta(seconds=self._settings.worker_lease_ttl_s)
        async with session_scope(tenant_id) as session:
            claimed = await RunRepository().claim(
                session,
                tenant_id=tenant_id,
                run_id=run_id,
                worker_id=self._worker_id,
                now=now,
                lease_expires_at=lease_expires_at,
            )
        if not claimed:
            logger.info("worker.claim_skipped", run_id=str(run_id))
            return

        self._running.add(run_id)
        try:
            await self._execute_with_monitor(
                tenant_id=tenant_id, run_id=run_id, trace_id=trace_id
            )
        finally:
            self._running.discard(run_id)

    async def _handle_resume(
        self, *, tenant_id: uuid.UUID, run_id: uuid.UUID, resume_value: dict
    ) -> None:
        now = datetime.now(UTC)
        lease_expires_at = now + timedelta(seconds=self._settings.worker_lease_ttl_s)
        async with session_scope(tenant_id) as session:
            claimed = await RunRepository().claim_resume(
                session,
                tenant_id=tenant_id,
                run_id=run_id,
                worker_id=self._worker_id,
                now=now,
                lease_expires_at=lease_expires_at,
            )
        if not claimed:
            logger.info("worker.resume_skipped", run_id=str(run_id))
            return

        self._running.add(run_id)
        try:
            await self._execute_with_monitor(
                tenant_id=tenant_id,
                run_id=run_id,
                resume_value=resume_value,
            )
        finally:
            self._running.discard(run_id)

    async def _execute_with_monitor(
        self,
        *,
        tenant_id: uuid.UUID,
        run_id: uuid.UUID,
        trace_id: str | None = None,
        resume_value: dict | None = None,
    ) -> None:
        """执行 + 监控循环：周期续约租约、检查取消标志。"""
        exec_task = asyncio.create_task(
            invocation_service.execute_pending_run(
                tenant_id=tenant_id,
                run_id=run_id,
                resume_value=resume_value,
            )
        )
        try:
            while not exec_task.done():
                await asyncio.sleep(self._settings.worker_lease_renew_interval_s)
                stop = await self._renew_and_check(tenant_id=tenant_id, run_id=run_id)
                if stop:
                    exec_task.cancel()
                    break
            await exec_task
        except asyncio.CancelledError:
            if not exec_task.done():
                exec_task.cancel()
                await asyncio.gather(exec_task, return_exceptions=True)
            raise

    async def _renew_and_check(
        self, *, tenant_id: uuid.UUID, run_id: uuid.UUID
    ) -> bool:
        """续约 run 与会话租约，返回 True 表示已请求取消、应停止执行。"""
        now = datetime.now(UTC)
        lease_expires_at = now + timedelta(seconds=self._settings.worker_lease_ttl_s)
        async with session_scope(tenant_id) as session:
            run = await RunRepository().by_id(
                session, tenant_id=tenant_id, run_id=run_id
            )
            if run is None or run.status.value != "RUNNING":
                return False
            if run.cancel_requested_at is not None:
                await RunRepository().mark_cancelled(
                    session,
                    tenant_id=tenant_id,
                    run_id=run_id,
                    now=now,
                    reason=run.cancel_reason or "cancelled by user",
                )
                return True
            await RunRepository().renew_lease(
                session,
                tenant_id=tenant_id,
                run_id=run_id,
                worker_id=self._worker_id,
                now=now,
                lease_expires_at=lease_expires_at,
            )
            if run.execution_session_id is not None:
                from agent_platform.contexts.execution.infrastructure.repositories import (
                    ExecutionSessionRepository,
                )

                await ExecutionSessionRepository().renew_lease(
                    session,
                    tenant_id=tenant_id,
                    session_id=run.execution_session_id,
                    now=now,
                    lease_expires_at=lease_expires_at,
                )
        return False

    def _sample_cpu(self, psutil_mod) -> float | None:
        """采样 CPU 使用率；首次调用只预热，不把 0.0 当成真实负载上报。"""
        if not self._cpu_primed:
            psutil_mod.cpu_percent(interval=None)
            self._cpu_primed = True
            return None
        return psutil_mod.cpu_percent(interval=None)

    async def heartbeat(self) -> None:
        """注册/续约 Worker 实例并上报负载。"""
        try:
            import psutil
        except Exception:  # noqa: BLE001 - psutil 不可用则资源指标为空
            psutil = None
        now = datetime.now(UTC)
        running_count = len(self._running)
        cpu_usage = None
        memory_usage = None
        if psutil is not None:
            try:
                cpu_usage = self._sample_cpu(psutil)
                memory_usage = psutil.virtual_memory().percent
            except Exception:  # noqa: BLE001
                pass
        async with system_session_scope() as session:
            repo = WorkerInstanceRepository()
            await repo.upsert(
                session,
                worker_id=self._worker_id,
                hostname=socket.gethostname(),
                now=now,
                max_concurrency=self._settings.worker_max_concurrency,
                running_count=running_count,
                cpu_usage=cpu_usage,
                memory_usage=memory_usage,
            )
            # 心跳超时判定离线：超过两倍心跳间隔未上报即离线
            stale_before = now - timedelta(
                seconds=2 * self._settings.worker_heartbeat_interval_s
            )
            await repo.mark_stale_offline(session, stale_before=stale_before)

    async def recover_expired(self) -> int:
        """失效任务恢复：扫描租约过期的执行中任务，重新投递。"""
        now = datetime.now(UTC)
        async with system_session_scope() as session:
            expired = await RunRepository().list_expired_running(session, now=now)
            recovered = 0
            for run in expired:
                await record_event(
                    session,
                    tenant_id=run.tenant_id,
                    event_type="run.dispatch",
                    payload={
                        "run_id": str(run.id),
                        "tenant_id": str(run.tenant_id),
                        "trace_id": run.trace_id,
                    },
                    trace_id=run.trace_id,
                )
                recovered += 1
        return recovered

    async def run_forever(self, *, stop: asyncio.Event | None = None) -> None:
        stop = stop or asyncio.Event()
        await self._setup_consumer()
        try:
            while not stop.is_set():
                try:
                    await self.heartbeat()
                except Exception:  # noqa: BLE001 - 心跳失败不影响执行
                    logger.exception("worker.heartbeat_failed")
                try:
                    recovered = await self.recover_expired()
                except Exception:  # noqa: BLE001 - 恢复失败不影响执行
                    logger.exception("worker.recover_failed")
                    recovered = 0
                if recovered:
                    logger.info("worker.recovered_expired", recovered=recovered)
                try:
                    await asyncio.wait_for(
                        stop.wait(), timeout=self._settings.worker_heartbeat_interval_s
                    )
                except TimeoutError:
                    pass
        finally:
            if self._connection is not None:
                await self._connection.close()


async def main() -> None:
    settings = get_settings()
    configure_logging(settings, service="worker")
    worker_id = settings.worker_id
    if worker_id == "worker-01" and settings.environment != "test":
        worker_id = f"{worker_id}-{socket.gethostname()}"
    logger.info(
        "worker.started",
        worker_id=worker_id,
        max_concurrency=settings.worker_max_concurrency,
        queue=settings.task_queue_name,
    )
    worker = TaskWorker(worker_id=worker_id, max_concurrency=settings.worker_max_concurrency)
    try:
        await worker.run_forever()
    finally:
        await dispose_engines()


if __name__ == "__main__":
    asyncio.run(main())
