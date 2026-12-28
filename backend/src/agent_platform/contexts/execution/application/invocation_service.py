"""同步调用：解析发布版本 → 复检引用 → 校验入参 → 建 run → 执行 → 落结果。"""

from __future__ import annotations

import copy
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.contexts.agent.application.release_service import agent_release_service
from agent_platform.contexts.agent.domain.enums import AgentStatus, Environment
from agent_platform.contexts.agent.infrastructure.repositories import (
    AgentRepository,
    AgentVersionRepository,
    PointerRepository,
)
from agent_platform.contexts.agent.infrastructure.tables import AgentRelease, AgentVersion
from agent_platform.contexts.catalog.domain.render import render_messages
from agent_platform.contexts.catalog.infrastructure.repositories import (
    ModelRepository,
    ProviderRepository,
)
from agent_platform.contexts.execution.application.session_service import (
    binding_unavailable,
    session_service,
)
from agent_platform.contexts.execution.domain.enums import (
    CallerType,
    RunErrorCode,
    RunKind,
    RunStatus,
)
from agent_platform.contexts.execution.domain.ports import (
    ModelPort,
    ToolPort,
    TraceRecorder,
)
from agent_platform.contexts.execution.infrastructure.checkpoint_store import checkpoint_store
from agent_platform.contexts.execution.infrastructure.repositories import (
    CheckpointRepository,
    ExecutionEventRepository,
    ExecutionSessionRepository,
    RunRepository,
)
from agent_platform.contexts.execution.infrastructure.tables import Run
from agent_platform.contexts.execution.infrastructure.tool_adapter import CatalogToolPort
from agent_platform.contexts.execution.infrastructure.tracing import (
    TracingModelPort,
    TracingToolPort,
    tool_index,
)
from agent_platform.contexts.execution.runtime.executor import (
    AgentRuntimeError,
    RunInterrupted,
    RuntimeResult,
    execute_snapshot,
)
from agent_platform.contexts.platform.application.secret_service import secret_service
from agent_platform.contexts.platform.domain.enums import SecretUse
from agent_platform.settings import get_settings
from agent_platform.shared.context import ActorContext, get_trace_id
from agent_platform.shared.db import session_scope
from agent_platform.shared.errors import (
    ConflictError,
    NotFoundError,
    ResourceUnavailableError,
    SyncTimeoutExceededError,
)
from agent_platform.shared.logging import get_logger
from agent_platform.shared.messaging.outbox import record_event

ModelFactory = Callable[[ActorContext, dict[str, Any], float], Awaitable[ModelPort]]

# Worker 进程内的发布快照缓存：version 一经创建不可变，按 version_id 缓存安全
_snapshot_cache: dict[uuid.UUID, dict[str, Any]] = {}
_SNAPSHOT_CACHE_MAX = 256
ToolFactory = Callable[[ActorContext], ToolPort]
RecorderFactory = Callable[[ActorContext], TraceRecorder]

logger = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class InvocationResult:
    run_id: uuid.UUID
    trace_id: str
    status: RunStatus
    output: str | None
    usage: dict[str, int]
    error: dict[str, Any] | None = None
    checkpoint_id: str | None = None


@dataclass(slots=True)
class InvocationService:
    _model_factory: ModelFactory | None = None
    _tool_factory: ToolFactory | None = None
    _recorder_factory: RecorderFactory | None = None
    _checkpoint_provider: Any = field(default=checkpoint_store)

    async def invoke(
        self,
        *,
        actor: ActorContext,
        agent_id: uuid.UUID,
        env: Environment,
        values: dict[str, Any],
        session_id: str | None = None,
        timeout_s: float | None = None,
    ) -> InvocationResult:
        release_id: uuid.UUID | None
        version_id: uuid.UUID | None
        digest: str | None
        thread_id: str | None
        binding = await session_service.resolve_invoke(
            actor=actor, agent_id=agent_id, env=env, session_key=session_id
        )
        if binding is None:
            release, version = await self._resolve_release(
                actor=actor, agent_id=agent_id, env=env
            )
            snapshot = version.snapshot
            release_id = release.id
            version_id = version.id
            digest = version.config_hash
            thread_id = None
        else:
            # 绑定会话不再重解析指针；引用复检失败即失败关闭，避免静默换配置
            problems = await self._reference_problems(actor=actor, snapshot=binding.snapshot)
            if problems:
                raise binding_unavailable(problems)
            await session_service.acquire(actor=actor, binding=binding)
            snapshot = binding.snapshot
            release_id = binding.agent_release_id
            version_id = binding.agent_version_id
            digest = binding.config_hash
            thread_id = binding.thread_id

        try:
            result = await self.execute_snapshot(
                actor=actor,
                agent_id=agent_id,
                env=env,
                snapshot=snapshot,
                values=values,
                timeout_s=timeout_s,
                kind=RunKind.INVOKE,
                agent_release_id=release_id,
                agent_version_id=version_id,
                config_hash=digest,
                session_id=session_id,
                execution_session_id=binding.session_id if binding else None,
                thread_id=thread_id,
                skip_reference_check=binding is not None,
            )
        finally:
            if binding is not None:
                await session_service.release(actor=actor, binding=binding)
        if binding is not None:
            await session_service.record_turn(actor=actor, binding=binding, values=values)
        return result

    async def execute_snapshot(
        self,
        *,
        actor: ActorContext,
        agent_id: uuid.UUID,
        env: Environment,
        snapshot: dict[str, Any],
        values: dict[str, Any],
        timeout_s: float | None,
        kind: RunKind,
        agent_release_id: uuid.UUID | None = None,
        agent_version_id: uuid.UUID | None = None,
        config_hash: str | None = None,
        preview_snapshot: dict[str, Any] | None = None,
        session_id: str | None = None,
        execution_session_id: uuid.UUID | None = None,
        thread_id: str | None = None,
        skip_reference_check: bool = False,
    ) -> InvocationResult:
        """发布调用与调试预览共用的执行路径，只有 run 绑定方式不同。"""
        if not skip_reference_check:
            problems = await self._reference_problems(actor=actor, snapshot=snapshot)
            if problems:
                raise ResourceUnavailableError(
                    "referenced resources are not available", details=problems
                )

        # 入参校验失败直接 422，不产生 run
        render_messages(
            snapshot["prompt"]["messages"],
            snapshot["prompt"]["variables"],
            values,
        )

        policy = snapshot["policy"]
        requested = float(timeout_s) if timeout_s is not None else float(policy["timeout_s"])
        if requested > get_settings().sync_max_timeout_s:
            raise SyncTimeoutExceededError(
                "requested timeout exceeds the synchronous invocation limit",
                details=[
                    {
                        "field": "timeout_s",
                        "reason": f"must be <= {get_settings().sync_max_timeout_s}",
                        "code": "ASYNC_REQUIRED",
                    }
                ],
            )
        effective_timeout = min(requested, float(policy["timeout_s"]))

        started = time.perf_counter()
        trace_id = get_trace_id() or str(uuid.uuid4())
        run_id = await self._create_run(
            actor=actor,
            agent_id=agent_id,
            release_id=agent_release_id,
            version_id=agent_version_id,
            env=env,
            values=values,
            session_id=session_id,
            execution_session_id=execution_session_id,
            trace_id=trace_id,
            kind=kind,
            config_hash=config_hash,
            preview_snapshot=preview_snapshot,
            applied_skills=_applied_skills(snapshot),
        )
        thread_id = thread_id or str(run_id)

        # 本次运行的所有日志（含模型/工具/MCP 调用）自动带上 run_id
        with structlog.contextvars.bound_contextvars(run_id=str(run_id)):

            def _log_end(status: RunStatus, steps: int, tokens: int, error_code: str | None = None) -> None:
                logger.info(
                    "invocation.end",
                    agent_id=str(agent_id),
                    status=status.value,
                    steps=steps,
                    tokens=tokens,
                    latency_ms=int((time.perf_counter() - started) * 1000),
                    error_code=error_code,
                )

            logger.info(
                "invocation.start",
                agent_id=str(agent_id),
                release_id=str(agent_release_id),
                env=getattr(env, "value", str(env)),
                kind=getattr(kind, "value", kind),
                timeout_s=effective_timeout,
                session_id=session_id,
            )
            try:
                model = await (self._model_factory or default_model_factory)(
                    actor, snapshot, effective_timeout
                )
            except Exception as exc:  # noqa: BLE001 - 失败必须落到 run，不能留下 RUNNING
                error: dict[str, Any] = {
                    "code": RunErrorCode.MODEL_ERROR.value,
                    "message": "model is not available for execution",
                    "details": {"reason": "model_unavailable", "message": str(exc)},
                }
                await self._finish_failed(actor=actor, run_id=run_id, error=error)
                _log_end(RunStatus.FAILED, 0, 0, error["code"])
                return InvocationResult(
                    run_id=run_id,
                    trace_id=trace_id,
                    status=RunStatus.FAILED,
                    output=None,
                    usage={"steps": 0, "tokens": 0},
                    error=error,
                )
            tool_port = (self._tool_factory or default_tool_factory)(actor)
            try:
                checkpointer = await self._checkpoint_provider.saver()
            except Exception as exc:  # noqa: BLE001 - checkpoint 属于辅助能力，不阻断执行
                logger.warning("checkpointer.unavailable", error=str(exc))
                checkpointer = None

            # 轨迹记录挂在端口外层：失败不影响执行，且同一次运行共享 trace_id
            recorder = (self._recorder_factory or default_recorder_factory)(actor)
            model = TracingModelPort(
                model,
                recorder=recorder,
                run_id=run_id,
                trace_id=trace_id,
                model_id=uuid.UUID(str(snapshot["model"]["model_id"])),
                model_name=str(snapshot["model"]["model_name"]),
            )
            tool_port = TracingToolPort(
                tool_port,
                recorder=recorder,
                run_id=run_id,
                trace_id=trace_id,
                tools=tool_index(snapshot),
            )

            try:
                result = await execute_snapshot(
                    snapshot=snapshot,
                    model=model,
                    tools=tool_port,
                    input_values=values,
                    timeout_s=effective_timeout,
                    checkpointer=checkpointer,
                    thread_id=thread_id,
                    node_recorder=recorder,
                    run_id=run_id,
                    trace_id=trace_id,
                )
            except AgentRuntimeError as exc:
                error = {
                    "code": exc.code.value,
                    "message": exc.message,
                    "details": exc.details,
                }
                await self._finish_failed(actor=actor, run_id=run_id, error=error)
                _log_end(
                    RunStatus.FAILED,
                    int(exc.details.get("used_steps") or 0),
                    int(exc.details.get("used_tokens") or 0),
                    error["code"],
                )
                return InvocationResult(
                    run_id=run_id,
                    trace_id=trace_id,
                    status=RunStatus.FAILED,
                    output=None,
                    usage={
                        "steps": int(exc.details.get("used_steps") or 0),
                        "tokens": int(exc.details.get("used_tokens") or 0),
                    },
                    error=error,
                )

            await self._finish_success(
                actor=actor,
                run_id=run_id,
                result=result,
                thread_id=thread_id,
                history_token_limit=int(policy.get("history_token_limit") or 4000),
            )
            _log_end(RunStatus.SUCCESS, result.used_steps, result.used_tokens)
            return InvocationResult(
                run_id=run_id,
                trace_id=trace_id,
                status=RunStatus.SUCCESS,
                output=result.output,
                usage={"steps": result.used_steps, "tokens": result.used_tokens},
                checkpoint_id=result.checkpoint_id,
            )

    # ------------------------------------------------------------------

    async def _resolve_release(
        self, *, actor: ActorContext, agent_id: uuid.UUID, env: Environment
    ) -> tuple[AgentRelease, AgentVersion]:
        """受理时一次性固定发布记录与版本，后续步骤不再读指针。"""
        async with session_scope() as session:
            # 这里要区分"从未存在"与"已软删除"，所以包含已删除行一起取。
            agent = await AgentRepository().by_id_including_deleted(
                session, agent_id=agent_id
            )
            if agent is None:
                raise NotFoundError("agent not found")
            if agent.deleted_at is not None:
                raise ConflictError(
                    "agent has been deleted",
                    code="AGENT_DELETED",
                    details=[
                        {"field": "agent_id", "deleted_at": agent.deleted_at.isoformat()}
                    ],
                )
            # 状态门禁先于指针读取：停用/归档立即失败关闭，错误码可区分。
            # DRAFT 尚无发布，继续走指针查询以保留 404 语义。
            if agent.status == AgentStatus.ARCHIVED:
                raise ConflictError("agent is archived", code="AGENT_ARCHIVED")
            if agent.status == AgentStatus.INACTIVE:
                raise ConflictError(
                    "agent is not active",
                    code="AGENT_INACTIVE",
                    details=[{"field": "status", "current": agent.status.value}],
                )
            found = await PointerRepository().get_with_release(
                session, agent_id=agent_id, env=env
            )
            if found is None:
                raise NotFoundError("agent is not published in this environment")

            _, release, _ = found
            version = await AgentVersionRepository().by_id(
                session, version_id=release.agent_version_id
            )
            if version is None:
                raise NotFoundError("agent version not found")
            return release, version

    async def _reference_problems(
        self, *, actor: ActorContext, snapshot: dict[str, Any]
    ) -> list[dict[str, Any]]:
        async with session_scope() as session:
            # 调用路径不复检模型/供应商状态：已发布版本按快照继续运行（D7）
            return await agent_release_service.reference_problems(
                session,
                snapshot=snapshot,
                check_model_status=False,
            )

    async def _create_run(
        self,
        *,
        actor: ActorContext,
        agent_id: uuid.UUID,
        release_id: uuid.UUID | None,
        version_id: uuid.UUID | None,
        env: Environment,
        values: dict[str, Any],
        session_id: str | None,
        execution_session_id: uuid.UUID | None,
        trace_id: str,
        kind: RunKind,
        config_hash: str | None,
        preview_snapshot: dict[str, Any] | None,
        applied_skills: list[dict[str, Any]] | None = None,
    ) -> uuid.UUID:
        async with session_scope() as session:
            run = await RunRepository().create(
                session,
                agent_id=agent_id,
                agent_release_id=release_id,
                agent_version_id=version_id,
                env=env,
                kind=kind,
                config_hash=config_hash,
                preview_snapshot=preview_snapshot,
                applied_skills=applied_skills,
                caller_type=(
                    CallerType.API_KEY if actor.actor_type == "API_KEY" else CallerType.USER
                ),
                caller_id=actor.actor_id,
                session_id=session_id,
                execution_session_id=execution_session_id,
                input=values,
                status=RunStatus.RUNNING,
                trace_id=trace_id,
            )
            return run.id

    async def _finish_success(
        self,
        *,
        actor: ActorContext,
        run_id: uuid.UUID,
        result,
        thread_id: str,
        history_token_limit: int,
    ) -> None:
        async with session_scope() as session:
            run = await RunRepository().by_id(
                session, run_id=run_id
            )
            if run is None:
                return
            await RunRepository().finish(
                session, run, status=RunStatus.SUCCESS, finished_at=datetime.now(UTC)
            )
            if result.checkpoint_id:
                await CheckpointRepository().record(
                    session,
                    run_id=run_id,
                    thread_id=thread_id,
                    checkpoint_id=result.checkpoint_id,
                )
            if getattr(result, "history_trimmed", 0):
                await ExecutionEventRepository().append(
                    session,
                    run_id=run_id,
                    type="session.history_trimmed",
                    payload={
                        "dropped": result.history_trimmed,
                        "kept": getattr(result, "history_kept", 0),
                        "limit": history_token_limit,
                    },
                )
            await ExecutionEventRepository().append(
                session,
                run_id=run_id,
                type="run.completed",
                payload={
                    "output": result.output,
                    "usage": {"steps": result.used_steps, "tokens": result.used_tokens},
                },
            )

    async def _finish_failed(
        self, *, actor: ActorContext, run_id: uuid.UUID, error: dict[str, Any]
    ) -> None:
        async with session_scope() as session:
            run = await RunRepository().by_id(
                session, run_id=run_id
            )
            if run is None:
                return
            await RunRepository().finish(
                session,
                run,
                status=RunStatus.FAILED,
                finished_at=datetime.now(UTC),
                error=error,
            )
            await ExecutionEventRepository().append(
                session,
                run_id=run_id,
                type="run.failed",
                payload=error,
            )

    async def submit_async(
        self,
        *,
        actor: ActorContext,
        agent_id: uuid.UUID,
        env: Environment,
        values: dict[str, Any],
        session_id: str | None = None,
        timeout_s: float | None = None,
    ) -> InvocationResult:
        """异步受理：固定发布快照、校验入参、建 PENDING run 并投递，不等待执行。"""
        snapshot: dict[str, Any]
        release_id: uuid.UUID | None
        version_id: uuid.UUID | None
        digest: str | None
        execution_session_id: uuid.UUID | None
        binding = await session_service.resolve_invoke(
            actor=actor, agent_id=agent_id, env=env, session_key=session_id
        )
        if binding is None:
            release, version = await self._resolve_release(
                actor=actor, agent_id=agent_id, env=env
            )
            snapshot = version.snapshot
            release_id = release.id
            version_id = version.id
            digest = version.config_hash
            execution_session_id = None
        else:
            problems = await self._reference_problems(
                actor=actor, snapshot=binding.snapshot
            )
            if problems:
                raise binding_unavailable(problems)
            await session_service.acquire(actor=actor, binding=binding)
            snapshot = binding.snapshot
            release_id = binding.agent_release_id
            version_id = binding.agent_version_id
            digest = binding.config_hash
            execution_session_id = binding.session_id

        render_messages(
            snapshot["prompt"]["messages"],
            snapshot["prompt"]["variables"],
            values,
        )

        trace_id = get_trace_id() or str(uuid.uuid4())
        async with session_scope() as session:
            run = await RunRepository().create(
                session,
                agent_id=agent_id,
                agent_release_id=release_id,
                agent_version_id=version_id,
                env=env,
                kind=RunKind.INVOKE,
                config_hash=digest,
                preview_snapshot=None,
                applied_skills=_applied_skills(snapshot),
                caller_type=(
                    CallerType.API_KEY if actor.actor_type == "API_KEY" else CallerType.USER
                ),
                caller_id=actor.actor_id,
                session_id=session_id,
                execution_session_id=execution_session_id,
                input=values,
                status=RunStatus.PENDING,
                trace_id=trace_id,
            )
            run_id = run.id
            # Transactional Outbox：run 与投递意图同事务，保证至少一次投递
            await record_event(
                session,
                event_type="run.dispatch",
                payload={
                    "run_id": str(run_id),
                    "trace_id": trace_id,
                },
                trace_id=trace_id,
            )

        return InvocationResult(
            run_id=run_id,
            trace_id=trace_id,
            status=RunStatus.PENDING,
            output=None,
            usage={"steps": 0, "tokens": 0},
        )

    async def submit_evaluation_snapshot(
        self,
        *,
        actor: ActorContext,
        agent_id: uuid.UUID,
        env: Environment,
        snapshot: dict[str, Any],
        config_hash: str | None,
        values: dict[str, Any],
        evaluation_owner_id: uuid.UUID,
        evaluation_unit_id: uuid.UUID,
        session: AsyncSession | None = None,
    ) -> uuid.UUID:
        """内部受控入口：为离线评估单元提交一个携带冻结快照的 PREVIEW 异步 Run。

        不暴露公网 HTTP 路由。传入外部 ``session`` 时加入调用方事务（由调用方提交），
        从而保证 execution.run、Outbox 与评估 attempt/unit 同事务原子落库。
        """
        render_messages(
            snapshot["prompt"]["messages"],
            snapshot["prompt"]["variables"],
            values,
        )
        if session is not None:
            return await self._create_evaluation_run(
                session=session,
                actor=actor,
                agent_id=agent_id,
                env=env,
                snapshot=snapshot,
                config_hash=config_hash,
                values=values,
                evaluation_owner_id=evaluation_owner_id,
                evaluation_unit_id=evaluation_unit_id,
            )
        async with session_scope() as owned_session:
            return await self._create_evaluation_run(
                session=owned_session,
                actor=actor,
                agent_id=agent_id,
                env=env,
                snapshot=snapshot,
                config_hash=config_hash,
                values=values,
                evaluation_owner_id=evaluation_owner_id,
                evaluation_unit_id=evaluation_unit_id,
            )

    async def _create_evaluation_run(
        self,
        *,
        session: AsyncSession,
        actor: ActorContext,
        agent_id: uuid.UUID,
        env: Environment,
        snapshot: dict[str, Any],
        config_hash: str | None,
        values: dict[str, Any],
        evaluation_owner_id: uuid.UUID,
        evaluation_unit_id: uuid.UUID,
    ) -> uuid.UUID:
        trace_id = get_trace_id() or str(uuid.uuid4())
        run = await RunRepository().create(
            session,
            agent_id=agent_id,
            agent_release_id=None,
            agent_version_id=None,
            env=env,
            kind=RunKind.PREVIEW,
            config_hash=config_hash,
            preview_snapshot=copy.deepcopy(snapshot),
            evaluation_owner_id=evaluation_owner_id,
            evaluation_unit_id=evaluation_unit_id,
            applied_skills=_applied_skills(snapshot),
            caller_type=(
                CallerType.API_KEY if actor.actor_type == "API_KEY" else CallerType.USER
            ),
            caller_id=actor.actor_id,
            session_id=None,
            execution_session_id=None,
            input=values,
            status=RunStatus.PENDING,
            trace_id=trace_id,
        )
        await record_event(
            session,
            event_type="run.dispatch",
            payload={"run_id": str(run.id), "trace_id": trace_id},
            trace_id=trace_id,
        )
        return run.id

    async def execute_pending_run(
        self,
        *,
        run_id: uuid.UUID,
        resume_value: dict | None = None,
    ) -> None:
        """Worker 领取任务后执行：读 run + 快照，执行 graph，落终态。"""
        async with session_scope() as session:
            run = await RunRepository().by_id(
                session, run_id=run_id
            )
            if run is None:
                return
            snapshot: dict[str, Any]
            if run.agent_version_id is None:
                if run.preview_snapshot is None:
                    return
                # 评估派发的冻结快照 Run：直接按 Run 上固化的快照执行，
                # 不读 AgentVersion、不写版本缓存、不做运行期引用复检（受理时已校验）。
                snapshot = copy.deepcopy(run.preview_snapshot)
            else:
                cached_snapshot = _snapshot_cache.get(run.agent_version_id)
                if cached_snapshot is None:
                    version = await AgentVersionRepository().by_id(
                        session, version_id=run.agent_version_id
                    )
                    if version is None:
                        error: dict[str, Any] = {
                            "code": RunErrorCode.RESOURCE_UNAVAILABLE.value,
                            "message": "agent version not found",
                        }
                        await self._finish_fenced(
                            run_id=run_id,
                            worker_id=run.worker_id,
                            attempt_no=run.attempt_no,
                            status=RunStatus.FAILED,
                            error=error,
                        )
                        return
                    snapshot = version.snapshot
                else:
                    snapshot = cached_snapshot
                    if len(_snapshot_cache) >= _SNAPSHOT_CACHE_MAX:
                        _snapshot_cache.clear()
                    _snapshot_cache[run.agent_version_id] = snapshot
            values = dict(run.input or {})
            trace_id = run.trace_id
            caller_type = run.caller_type
            caller_id = run.caller_id
            execution_session_id = run.execution_session_id
            worker_id = run.worker_id
            attempt_no = run.attempt_no

        actor = ActorContext(
            actor_type=caller_type.value,
            actor_id=caller_id,
        )
        thread_id = (
            f"sess-{execution_session_id}" if execution_session_id else str(run_id)
        )
        policy = snapshot["policy"]
        timeout_s = float(policy.get("timeout_s") or get_settings().sync_max_timeout_s)

        with structlog.contextvars.bound_contextvars(
            run_id=str(run_id), trace_id=trace_id
        ):
            try:
                model = await (self._model_factory or default_model_factory)(
                    actor, snapshot, timeout_s
                )
            except Exception as exc:  # noqa: BLE001 - 与同步路径一致
                error = {
                    "code": RunErrorCode.MODEL_ERROR.value,
                    "message": "model is not available for execution",
                    "details": {"reason": "model_unavailable", "message": str(exc)},
                }
                await self._finish_fenced(
                    run_id=run_id,
                    worker_id=worker_id,
                    attempt_no=attempt_no,
                    status=RunStatus.FAILED,
                    error=error,
                )
                await self._release_session(
                    execution_session_id=execution_session_id
                )
                return

            tool_port = default_tool_factory(actor)
            recorder = default_recorder_factory(actor)
            model = TracingModelPort(
                model,
                recorder=recorder,
                run_id=run_id,
                trace_id=trace_id,
                model_id=uuid.UUID(str(snapshot["model"]["model_id"])),
                model_name=str(snapshot["model"]["model_name"]),
            )
            tool_port = TracingToolPort(
                tool_port,
                recorder=recorder,
                run_id=run_id,
                trace_id=trace_id,
                tools=tool_index(snapshot),
            )
            try:
                checkpointer = await self._checkpoint_provider.saver()
            except Exception:  # noqa: BLE001
                checkpointer = None

            try:
                result = await execute_snapshot(
                    snapshot=snapshot,
                    model=model,
                    tools=tool_port,
                    input_values=values,
                    timeout_s=timeout_s,
                    checkpointer=checkpointer,
                    thread_id=thread_id,
                    resume_value=resume_value,
                    node_recorder=recorder,
                    run_id=run_id,
                    trace_id=trace_id,
                )
            except RunInterrupted as exc:
                interrupt_payload = (
                    exc.payload if isinstance(exc.payload, dict) else {"value": exc.payload}
                )
                async with session_scope() as session:
                    await RunRepository().mark_waiting(
                        session,
                        run_id=run_id,
                        worker_id=worker_id or "",
                        attempt_no=attempt_no,
                        now=datetime.now(UTC),
                        interrupt_payload=interrupt_payload,
                    )
                # WAITING 释放 Worker lease（mark_waiting 已置空），保留会话租约
                return
            except AgentRuntimeError as exc:
                error = {
                    "code": exc.code.value,
                    "message": exc.message,
                    "details": exc.details,
                }
                await self._finish_fenced(
                    run_id=run_id,
                    worker_id=worker_id,
                    attempt_no=attempt_no,
                    status=RunStatus.FAILED,
                    error=error,
                )
                await self._release_session(
                    execution_session_id=execution_session_id
                )
                return

            await self._finish_fenced(
                run_id=run_id,
                worker_id=worker_id,
                attempt_no=attempt_no,
                status=RunStatus.SUCCESS,
                result=result,
                thread_id=thread_id,
                history_token_limit=int(policy.get("history_token_limit") or 4000),
            )
            await self._release_session(
                execution_session_id=execution_session_id
            )

    async def _finish_fenced(
        self,
        *,
        run_id: uuid.UUID,
        worker_id: str | None,
        attempt_no: int,
        status: RunStatus,
        result: RuntimeResult | None = None,
        error: dict[str, Any] | None = None,
        thread_id: str | None = None,
        history_token_limit: int = 4000,
    ) -> bool:
        """fencing 写入终态：仅当前所有权（worker + attempt）匹配时生效。"""
        async with session_scope() as session:
            ok = await RunRepository().finish_if_owner(
                session,
                run_id=run_id,
                worker_id=worker_id or "",
                attempt_no=attempt_no,
                status=status,
                now=datetime.now(UTC),
                error=error,
            )
            if not ok:
                return False
            if status == RunStatus.SUCCESS and result is not None:
                if result.checkpoint_id:
                    await CheckpointRepository().record(
                        session,
                        run_id=run_id,
                        thread_id=thread_id or str(run_id),
                        checkpoint_id=result.checkpoint_id,
                    )
                if result.history_trimmed:
                    await ExecutionEventRepository().append(
                        session,
                        run_id=run_id,
                        type="session.history_trimmed",
                        payload={
                            "dropped": result.history_trimmed,
                            "kept": result.history_kept,
                            "limit": history_token_limit,
                        },
                    )
                await ExecutionEventRepository().append(
                    session,
                    run_id=run_id,
                    type="run.completed",
                    payload={
                        "output": result.output,
                        "usage": {
                            "steps": result.used_steps,
                            "tokens": result.used_tokens,
                        },
                    },
                )
            elif status == RunStatus.FAILED and error is not None:
                await ExecutionEventRepository().append(
                    session,
                    run_id=run_id,
                    type="run.failed",
                    payload=error,
                )
            return True

    async def _release_session(
        self, *, execution_session_id: uuid.UUID | None
    ) -> None:
        if execution_session_id is None:
            return
        async with session_scope() as session:
            await ExecutionSessionRepository().release_idle(
                session,
                session_id=execution_session_id,
                now=datetime.now(UTC),
            )

    async def get_run(self, *, actor: ActorContext, run_id: uuid.UUID) -> Run:
        async with session_scope() as session:
            run = await RunRepository().by_id(
                session, run_id=run_id
            )
            if run is None:
                raise NotFoundError("run not found")
            return run

    async def cancel_run(
        self,
        *,
        actor: ActorContext,
        run_id: uuid.UUID,
        reason: str = "cancelled by user",
    ) -> Run:
        async with session_scope() as session:
            run = await RunRepository().by_id(
                session, run_id=run_id
            )
            if run is None:
                raise NotFoundError("run not found")
            now = datetime.now(UTC)
            if run.status in (
                RunStatus.PENDING,
                RunStatus.QUEUED,
                RunStatus.WAITING,
            ):
                await RunRepository().mark_cancelled(
                    session,
                    run_id=run_id,
                    now=now,
                    reason=reason,
                )
            else:
                # RUNNING 由 Worker 在协作点检查标志后置 CANCELLED
                await RunRepository().request_cancel(
                    session,
                    run_id=run_id,
                    now=now,
                    reason=reason,
                )
            # bulk update 不改 identity map，强制刷新后再读，避免返回陈旧状态
            session.expire_all()
            refreshed = await RunRepository().by_id(session, run_id=run_id)
            if refreshed is None:
                raise NotFoundError("run not found")
            return refreshed

    async def resume_run(
        self, *, actor: ActorContext, run_id: uuid.UUID, resume_value: dict[str, Any]
    ) -> Run:
        async with session_scope() as session:
            run = await RunRepository().by_id(
                session, run_id=run_id
            )
            if run is None:
                raise NotFoundError("run not found")
            if run.status != RunStatus.WAITING:
                raise ConflictError("run is not waiting for input")
            await record_event(
                session,
                event_type="run.resume",
                payload={
                    "run_id": str(run_id),
                    "resume_value": resume_value,
                },
                trace_id=run.trace_id,
            )
            return run


def _applied_skills(snapshot: dict[str, Any]) -> list[dict[str, Any]] | None:
    """执行记录中的应用 Skill：只保存标识与版本号，不落正文。"""
    skills = snapshot.get("skills") or []
    if not skills:
        return None
    return [
        {
            "skill_id": item.get("skill_id"),
            "skill_code": item.get("skill_code"),
            "skill_version_id": item.get("skill_version_id"),
            "version_no": item.get("version_no"),
        }
        for item in skills
    ]


def _effective_client_timeout(snapshot: dict[str, Any], timeout_s: float) -> float:
    """模型级 ``params.timeout`` 只能收紧客户端超时，永远受本次运行预算约束。"""
    params = snapshot["model"].get("params") or {}
    configured = params.get("timeout")
    if isinstance(configured, (int, float)) and not isinstance(configured, bool):
        if configured > 0:
            return min(float(configured), float(timeout_s))
    return float(timeout_s)


async def default_model_factory(
    actor: ActorContext, snapshot: dict[str, Any], timeout_s: float
) -> ModelPort:
    from agent_platform.contexts.execution.infrastructure.llm.langchain_adapter import (
        LangChainModelAdapter,
    )

    async with session_scope() as session:
        model = await ModelRepository().by_id(
            session,
            model_id=uuid.UUID(str(snapshot["model"]["model_id"])),
        )
        if model is None:
            raise ResourceUnavailableError("model is no longer available")
        provider = await ProviderRepository().by_id(
            session, provider_id=model.provider_id
        )
        if provider is None:
            raise ResourceUnavailableError("model provider is no longer available")

    api_key = "not-configured"
    if provider.secret_ref_id is not None:
        api_key = await secret_service.resolve_for(
            use=SecretUse.MODEL,
            secret_id=provider.secret_ref_id,
        )
    return LangChainModelAdapter(
        base_url=provider.base_url,
        api_key=api_key,
        timeout_s=_effective_client_timeout(snapshot, timeout_s),
    )


def default_tool_factory(actor: ActorContext) -> ToolPort:
    return CatalogToolPort(actor=actor)


def default_recorder_factory(actor: ActorContext) -> TraceRecorder:
    from agent_platform.contexts.insight.application.recorder import InsightCallRecorder

    return InsightCallRecorder()


invocation_service = InvocationService()
