"""离线评估协调器：DB 租约 + 行锁驱动的四步状态机（dispatch / collect / score / finalize）。"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import cast

from sqlalchemy import func, or_, select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.contexts.agent.domain.enums import Environment
from agent_platform.contexts.agent.infrastructure.repositories import AgentRepository
from agent_platform.contexts.evaluation.application.run_service import merge_unit_values
from agent_platform.contexts.evaluation.application.scoring_service import (
    build_scoring_result,
    insert_scoring_result,
    resolve_scoring_input,
)
from agent_platform.contexts.evaluation.domain.enums import (
    TERMINAL_EVAL_RUN_STATUSES,
    EvalRunStatus,
    ExecutionOutcome,
    FailureCategory,
    ScorerType,
    UnitStatus,
    VerdictStatus,
)
from agent_platform.contexts.evaluation.infrastructure.tables import (
    Attempt,
    Candidate,
    EvalRun,
    ScorerVersion,
    Unit,
)
from agent_platform.contexts.execution.application.invocation_service import invocation_service
from agent_platform.contexts.execution.domain.enums import RunStatus
from agent_platform.contexts.execution.infrastructure.tables import Run as ExecutionRun
from agent_platform.contexts.insight.infrastructure.tables import LLMCall
from agent_platform.settings import get_settings
from agent_platform.shared.context import ActorContext
from agent_platform.shared.db import session_scope
from agent_platform.shared.errors import AppError
from agent_platform.shared.ids import new_id
from agent_platform.shared.logging import get_logger

logger = get_logger(__name__)

DEFAULT_TOKEN_RESERVATION = 2000
EXEC_ACTIVE_STATUSES = (RunStatus.PENDING, RunStatus.QUEUED, RunStatus.RUNNING, RunStatus.WAITING)
UNIT_ACTIVE_STATUSES = (UnitStatus.PENDING, UnitStatus.EXECUTING, UnitStatus.SCORING)


def _now() -> datetime:
    return datetime.now(UTC)


def is_rate_limited_error(exec_run: ExecutionRun, llm_error_codes: list[str | None]) -> bool:
    if any(code and "RATE_LIMIT" in str(code).upper() for code in llm_error_codes):
        return True
    err = exec_run.error or {}
    blob = f"{err.get('code', '')} {err.get('message', '')} {err.get('details', '')}".upper()
    return "RATE_LIMIT" in blob or "429" in blob


def compute_budget_limit(
    *,
    max_units: int | None,
    max_tokens: int | None,
    dispatched_count: int,
    actual_tokens: int,
    in_flight_count: int,
    finished_dispatched_count: int,
) -> str | None:
    """返回触发的预算上限类型（MAX_UNITS / MAX_TOKENS），未触发返回 None。"""
    if max_units is not None and dispatched_count >= max_units:
        return "MAX_UNITS"
    if max_tokens is not None:
        if actual_tokens >= max_tokens:
            return "MAX_TOKENS"
        if in_flight_count > 0:
            avg_tokens = (
                actual_tokens / finished_dispatched_count
                if finished_dispatched_count > 0 and actual_tokens > 0
                else float(DEFAULT_TOKEN_RESERVATION)
            )
            if actual_tokens + int(in_flight_count * avg_tokens) >= max_tokens:
                return "MAX_TOKENS"
    return None


class CoordinatorService:
    """可独立调用四步步骤，也可通过 run_once 推进至当前无状态变化。"""

    def __init__(self, *, owner_id: str | None = None, lease_seconds: int | None = None) -> None:
        settings = get_settings()
        self.owner_id = owner_id or f"coord-{uuid.uuid4().hex[:12]}"
        self.lease_seconds = lease_seconds or settings.evaluation_coordinator_lease_seconds

    def _lease_until(self, now: datetime) -> datetime:
        return now + timedelta(seconds=self.lease_seconds)

    async def _run_tokens_used(self, session: AsyncSession, run_id: uuid.UUID) -> int:
        return int(
            await session.scalar(
                select(func.coalesce(func.sum(LLMCall.input_tokens + LLMCall.output_tokens), 0))
                .join(Unit, Unit.execution_run_id == LLMCall.run_id)
                .where(Unit.run_id == run_id)
            )
            or 0
        )

    async def _mark_remaining_budget_skipped(
        self,
        session: AsyncSession,
        *,
        run: EvalRun,
        limit_type: str,
        now: datetime,
    ) -> int:
        # sessionmaker 关闭了 autoflush，必须先落盘本轮已改 ORM 单元，避免批量更新统计失真及提交时覆盖
        await session.flush()
        result = cast(
            CursorResult,
            await session.execute(
                update(Unit)
                .where(Unit.run_id == run.id, Unit.status == UnitStatus.PENDING)
                .values(
                    status=UnitStatus.SKIPPED_BUDGET,
                    failure_category=FailureCategory.BUDGET_EXCEEDED.value,
                    finished_at=now,
                    lease_owner=None,
                    lease_expires_at=None,
                )
            ),
        )
        count = int(result.rowcount or 0)
        unfinished_count = int(
            await session.scalar(
                select(func.count())
                .select_from(Unit)
                .where(
                    Unit.run_id == run.id,
                    Unit.status.in_(
                        (
                            UnitStatus.PENDING,
                            UnitStatus.EXECUTING,
                            UnitStatus.SCORING,
                            UnitStatus.SKIPPED_BUDGET,
                        )
                    ),
                )
            )
            or 0
        )
        prev_budget = (run.summary or {}).get("budget") or {}
        skipped_total = int(prev_budget.get("skipped_count") or 0) + count
        summary = dict(run.summary or {})
        budget = dict(summary.get("budget") or {})
        budget.update(
            {
                "limit_type": limit_type,
                "last_skipped_count": count,
                "skipped_count": skipped_total,
                "unfinished_count": unfinished_count,
            }
        )
        summary["budget"] = budget
        run.summary = summary
        run.revision = (run.revision or 0) + 1
        return count

    async def dispatch_step(self, *, batch_size: int = 50, max_runs: int = 50) -> dict[str, int]:
        stats = {"dispatched": 0, "skipped_budget": 0, "cancelled_pending": 0, "adopted": 0}
        now = _now()
        async with session_scope() as session:
            # 已请求取消的批次：不再领取任何 PENDING 单元，统一置 CANCELLED
            cancel_runs = list(
                (
                    await session.scalars(
                        select(EvalRun)
                        .where(
                            EvalRun.status.in_([EvalRunStatus.PENDING, EvalRunStatus.RUNNING]),
                            EvalRun.cancel_requested_at.is_not(None),
                        )
                        .limit(max_runs)
                    )
                ).all()
            )
            for crun in cancel_runs:
                if crun.status == EvalRunStatus.PENDING:
                    crun.status = EvalRunStatus.RUNNING
                    crun.started_at = crun.started_at or now
                result = cast(
                    CursorResult,
                    await session.execute(
                        update(Unit)
                        .where(Unit.run_id == crun.id, Unit.status == UnitStatus.PENDING)
                        .values(
                            status=UnitStatus.CANCELLED,
                            execution_outcome=ExecutionOutcome.CANCELLED.value,
                            failure_category=FailureCategory.CANCELLED.value,
                            finished_at=now,
                            lease_owner=None,
                            lease_expires_at=None,
                        )
                    ),
                )
                stats["cancelled_pending"] += int(result.rowcount or 0)

            run_ids = list(
                await session.scalars(
                    select(EvalRun.id)
                    .where(
                        EvalRun.status.in_([EvalRunStatus.PENDING, EvalRunStatus.RUNNING]),
                        EvalRun.cancel_requested_at.is_(None),
                    )
                    .order_by(EvalRun.created_at.asc())
                    .limit(max_runs)
                )
            )
            for run_id in run_ids:
                # 锁定评估 Run 行，串行化同一批次的预算判断与单元派发
                run = await session.scalar(
                    select(EvalRun).where(EvalRun.id == run_id).with_for_update(skip_locked=True)
                )
                if run is None or run.status in TERMINAL_EVAL_RUN_STATUSES:
                    continue
                if run.status == EvalRunStatus.PENDING:
                    run.status = EvalRunStatus.RUNNING
                    run.started_at = run.started_at or now

                dispatched_count = int(
                    await session.scalar(
                        select(func.count())
                        .select_from(Attempt)
                        .join(Unit, Unit.id == Attempt.unit_id)
                        .where(Unit.run_id == run.id)
                    )
                    or 0
                )
                in_flight_count = int(
                    await session.scalar(
                        select(func.count())
                        .select_from(Unit)
                        .where(Unit.run_id == run.id, Unit.status == UnitStatus.EXECUTING)
                    )
                    or 0
                )
                finished_dispatched_count = max(0, dispatched_count - in_flight_count)
                actual_tokens = await self._run_tokens_used(session, run.id)

                limit_type = compute_budget_limit(
                    max_units=run.max_units,
                    max_tokens=run.max_tokens,
                    dispatched_count=dispatched_count,
                    actual_tokens=actual_tokens,
                    in_flight_count=in_flight_count,
                    finished_dispatched_count=finished_dispatched_count,
                )
                if limit_type is not None:
                    stats["skipped_budget"] += await self._mark_remaining_budget_skipped(
                        session, run=run, limit_type=limit_type, now=now
                    )
                    continue

                units = list(
                    (
                        await session.scalars(
                            select(Unit)
                            .where(
                                Unit.run_id == run.id,
                                Unit.status == UnitStatus.PENDING,
                                Unit.available_at <= now,
                                or_(Unit.lease_expires_at.is_(None), Unit.lease_expires_at < now),
                            )
                            .order_by(Unit.created_at.asc(), Unit.id.asc())
                            .limit(batch_size)
                            .with_for_update(skip_locked=True)
                        )
                    ).all()
                )
                cand_cache: dict[uuid.UUID, Candidate] = {}
                agent_cache: dict[str, uuid.UUID | None] = {}
                for unit in units:
                    # 重复派发防护：已有在途执行关联时直接接管恢复，绝不重复创建执行 Run
                    existing_attempt = await session.scalar(
                        select(Attempt)
                        .where(Attempt.unit_id == unit.id)
                        .order_by(Attempt.attempt_no.desc())
                        .limit(1)
                    )
                    if existing_attempt is not None:
                        exec_run = await session.get(ExecutionRun, existing_attempt.execution_run_id)
                        if exec_run is not None and exec_run.status in EXEC_ACTIVE_STATUSES:
                            unit.status = UnitStatus.EXECUTING
                            unit.execution_run_id = exec_run.id
                            unit.lease_owner = self.owner_id
                            unit.lease_expires_at = self._lease_until(now)
                            stats["adopted"] += 1
                            continue

                    if run.max_units is not None and dispatched_count >= run.max_units:
                        stats["skipped_budget"] += await self._mark_remaining_budget_skipped(
                            session, run=run, limit_type="MAX_UNITS", now=now
                        )
                        break
                    if run.max_tokens is not None:
                        token_limit = compute_budget_limit(
                            max_units=None,
                            max_tokens=run.max_tokens,
                            dispatched_count=dispatched_count,
                            actual_tokens=actual_tokens,
                            in_flight_count=in_flight_count,
                            finished_dispatched_count=finished_dispatched_count,
                        )
                        if token_limit is not None:
                            stats["skipped_budget"] += await self._mark_remaining_budget_skipped(
                                session, run=run, limit_type=token_limit, now=now
                            )
                            break

                    cand = cand_cache.get(unit.candidate_id)
                    if cand is None:
                        cand = await session.get(Candidate, unit.candidate_id)
                        if cand is None:
                            continue
                        cand_cache[cand.id] = cand
                    snapshot = cand.snapshot or {}
                    agent_code = str(snapshot.get("agent_code") or "")
                    if agent_code not in agent_cache:
                        agent = await AgentRepository().by_code(session, code=agent_code)
                        agent_cache[agent_code] = agent.id if agent is not None else None
                    agent_id = agent_cache[agent_code]
                    if agent_id is None:
                        unit.status = UnitStatus.FAILED
                        unit.execution_outcome = ExecutionOutcome.EXEC_FAILED.value
                        unit.failure_category = FailureCategory.EXECUTION_ERROR.value
                        unit.finished_at = now
                        unit.lease_owner = None
                        unit.lease_expires_at = None
                        continue

                    declarations = (snapshot.get("prompt") or {}).get("variables") or []
                    values = merge_unit_values(
                        case_input={**(unit.input_values or {})},
                        run_overrides=run.input_overrides or {},
                        candidate_overrides=dict((cand.overrides or {}).get("input") or {}),
                        unique_input_keys=list(run.unique_input_keys or []),
                        declared_variables=declarations,
                        unit_id=unit.id,
                    )
                    exec_run_id = await invocation_service.submit_evaluation_snapshot(
                        actor=ActorContext(
                            actor_type="USER",
                            actor_id=run.created_by or run.id,
                        ),
                        agent_id=agent_id,
                        env=Environment(str(run.env)),
                        snapshot=snapshot,
                        config_hash=cand.config_hash,
                        values=values,
                        evaluation_owner_id=run.id,
                        evaluation_unit_id=unit.id,
                        session=session,
                    )
                    attempt_no = int(existing_attempt.attempt_no) + 1 if existing_attempt is not None else 1
                    session.add(
                        Attempt(
                            id=new_id(),
                            unit_id=unit.id,
                            attempt_no=attempt_no,
                            execution_run_id=exec_run_id,
                            status=RunStatus.PENDING.value,
                        )
                    )
                    unit.execution_run_id = exec_run_id
                    unit.status = UnitStatus.EXECUTING
                    unit.input_values = values
                    unit.started_at = unit.started_at or now
                    unit.lease_owner = self.owner_id
                    unit.lease_expires_at = self._lease_until(now)
                    dispatched_count += 1
                    in_flight_count += 1
                    stats["dispatched"] += 1
        return stats

    async def collect_step(self, *, batch_size: int = 100) -> dict[str, int]:
        stats = {"collected_success": 0, "collected_failed": 0, "collected_cancelled": 0, "in_flight": 0}
        now = _now()
        to_cancel_exec: list[uuid.UUID] = []
        async with session_scope() as session:
            units = list(
                (
                    await session.scalars(
                        select(Unit)
                        .where(Unit.status == UnitStatus.EXECUTING)
                        .order_by(Unit.created_at.asc(), Unit.id.asc())
                        .limit(batch_size)
                        .with_for_update(skip_locked=True)
                    )
                ).all()
            )
            run_ids = {u.run_id for u in units}
            eval_runs = (
                {
                    r.id: r
                    for r in (await session.scalars(select(EvalRun).where(EvalRun.id.in_(run_ids)))).all()
                }
                if run_ids
                else {}
            )
            for unit in units:
                erun = eval_runs.get(unit.run_id)
                exec_run_id = unit.execution_run_id
                if exec_run_id is None:
                    exec_run_id = await session.scalar(
                        select(Attempt.execution_run_id)
                        .where(Attempt.unit_id == unit.id)
                        .order_by(Attempt.attempt_no.desc())
                        .limit(1)
                    )
                    if exec_run_id is not None:
                        unit.execution_run_id = exec_run_id
                exec_run = await session.get(ExecutionRun, exec_run_id) if exec_run_id is not None else None

                if erun is not None and erun.cancel_requested_at is not None and exec_run is not None:
                    if exec_run.status in EXEC_ACTIVE_STATUSES:
                        to_cancel_exec.append(exec_run.id)

                attempt = await session.scalar(
                    select(Attempt)
                    .where(Attempt.unit_id == unit.id)
                    .order_by(Attempt.attempt_no.desc())
                    .limit(1)
                )
                if exec_run is None:
                    unit.status = UnitStatus.FAILED
                    unit.execution_outcome = ExecutionOutcome.EXEC_FAILED.value
                    unit.failure_category = FailureCategory.EXECUTION_ERROR.value
                    unit.finished_at = now
                    unit.lease_owner = None
                    unit.lease_expires_at = None
                    if attempt is not None:
                        attempt.status = RunStatus.FAILED.value
                        attempt.finished_at = now
                    stats["collected_failed"] += 1
                    continue

                if exec_run.status == RunStatus.SUCCESS:
                    unit.execution_outcome = ExecutionOutcome.SUCCESS.value
                    unit.status = UnitStatus.SCORING
                    unit.lease_owner = None
                    unit.lease_expires_at = None
                    if attempt is not None:
                        attempt.status = RunStatus.SUCCESS.value
                        attempt.finished_at = exec_run.finished_at or now
                    stats["collected_success"] += 1
                elif exec_run.status == RunStatus.FAILED:
                    llm_err_codes = list(
                        await session.scalars(select(LLMCall.error_code).where(LLMCall.run_id == exec_run.id))
                    )
                    rate_limited = is_rate_limited_error(exec_run, llm_err_codes)
                    unit.status = UnitStatus.FAILED
                    unit.execution_outcome = (
                        ExecutionOutcome.RATE_LIMITED.value
                        if rate_limited
                        else ExecutionOutcome.EXEC_FAILED.value
                    )
                    unit.failure_category = (
                        FailureCategory.RATE_LIMIT.value
                        if rate_limited
                        else FailureCategory.EXECUTION_ERROR.value
                    )
                    unit.finished_at = now
                    unit.lease_owner = None
                    unit.lease_expires_at = None
                    if attempt is not None:
                        attempt.status = RunStatus.FAILED.value
                        attempt.finished_at = exec_run.finished_at or now
                    stats["collected_failed"] += 1
                elif exec_run.status == RunStatus.CANCELLED:
                    unit.status = UnitStatus.CANCELLED
                    unit.execution_outcome = ExecutionOutcome.CANCELLED.value
                    unit.failure_category = FailureCategory.CANCELLED.value
                    unit.finished_at = now
                    unit.lease_owner = None
                    unit.lease_expires_at = None
                    if attempt is not None:
                        attempt.status = RunStatus.CANCELLED.value
                        attempt.finished_at = exec_run.finished_at or now
                    stats["collected_cancelled"] += 1
                else:
                    # 仍在执行中：续租并等待下次回收（崩溃恢复同样从这里按真实 exec_run 恢复）
                    unit.lease_owner = self.owner_id
                    unit.lease_expires_at = self._lease_until(now)
                    stats["in_flight"] += 1

        # 取消执行 Run 放到评估事务提交后，复用 invocation_service 取消语义
        if to_cancel_exec:
            actor = ActorContext(actor_type="SYSTEM", actor_id=new_id())
            for exec_id in set(to_cancel_exec):
                try:
                    await invocation_service.cancel_run(
                        actor=actor, run_id=exec_id, reason="evaluation run cancelled"
                    )
                except AppError as exc:
                    logger.warning("evaluation_exec_cancel_skipped", run_id=str(exec_id), code=exc.code)
        return stats

    async def score_step(self, *, batch_size: int = 50) -> dict[str, int]:
        stats = {"scored_valid": 0, "scored_invalid": 0, "missing_attempt": 0}
        now = _now()
        async with session_scope() as session:
            units = list(
                (
                    await session.scalars(
                        select(Unit)
                        .where(
                            Unit.status == UnitStatus.SCORING,
                            or_(Unit.lease_expires_at.is_(None), Unit.lease_expires_at < now),
                        )
                        .order_by(Unit.created_at.asc(), Unit.id.asc())
                        .limit(batch_size)
                        .with_for_update(skip_locked=True)
                    )
                ).all()
            )
            run_cache: dict[uuid.UUID, EvalRun] = {}
            sv_cache: dict[uuid.UUID, ScorerVersion | None] = {}
            for unit in units:
                run = run_cache.get(unit.run_id)
                if run is None:
                    run_obj = await session.scalar(
                        select(EvalRun).where(EvalRun.id == unit.run_id).with_for_update()
                    )
                    if run_obj is None:
                        continue
                    run = run_obj
                    run_cache[unit.run_id] = run

                # 批次已终态时不因迟到回收改写单元结果
                if run.status in TERMINAL_EVAL_RUN_STATUSES:
                    continue

                attempt = await session.scalar(
                    select(Attempt)
                    .where(Attempt.unit_id == unit.id)
                    .order_by(Attempt.attempt_no.desc())
                    .limit(1)
                )
                if attempt is None:
                    unit.status = UnitStatus.FAILED
                    unit.failure_category = FailureCategory.SCORING_ERROR.value
                    unit.finished_at = now
                    unit.lease_owner = None
                    unit.lease_expires_at = None
                    stats["missing_attempt"] += 1
                    continue

                sv = sv_cache.get(run.scorer_version_id)
                if run.scorer_version_id not in sv_cache:
                    sv = await session.get(ScorerVersion, run.scorer_version_id)
                    sv_cache[run.scorer_version_id] = sv
                if sv is None or sv.type != ScorerType.RULE:
                    unit.status = UnitStatus.FAILED
                    unit.failure_category = FailureCategory.SCORING_ERROR.value
                    unit.finished_at = now
                    unit.lease_owner = None
                    unit.lease_expires_at = None
                    stats["scored_invalid"] += 1
                    continue

                scoring_input = await resolve_scoring_input(
                    session,
                    execution_run_id=attempt.execution_run_id,
                    rules=sv.rules,
                )
                result = build_scoring_result(
                    unit=unit,
                    attempt_id=attempt.id,
                    scorer_version=sv,
                    scoring_input=scoring_input,
                )
                await insert_scoring_result(session, result)
                unit.status = UnitStatus.COMPLETED
                unit.finished_at = now
                unit.lease_owner = None
                unit.lease_expires_at = None
                if result.verdict_status == VerdictStatus.VALID:
                    unit.failure_category = None
                    stats["scored_valid"] += 1
                else:
                    unit.failure_category = result.verdict_status.value
                    stats["scored_invalid"] += 1
                run.revision = (run.revision or 0) + 1
        return stats

    async def finalize_step(self, *, batch_size: int = 50) -> dict[str, int]:
        stats = {"finalized": 0}
        now = _now()
        async with session_scope() as session:
            runs = list(
                (
                    await session.scalars(
                        select(EvalRun)
                        .where(EvalRun.status.in_([EvalRunStatus.PENDING, EvalRunStatus.RUNNING]))
                        .order_by(EvalRun.created_at.asc())
                        .limit(batch_size)
                        .with_for_update(skip_locked=True)
                    )
                ).all()
            )
            for run in runs:
                active_count = int(
                    await session.scalar(
                        select(func.count())
                        .select_from(Unit)
                        .where(Unit.run_id == run.id, Unit.status.in_(UNIT_ACTIVE_STATUSES))
                    )
                    or 0
                )
                if active_count > 0:
                    continue
                run.status = (
                    EvalRunStatus.CANCELLED if run.cancel_requested_at is not None else EvalRunStatus.SUCCESS
                )
                run.finished_at = now
                summary = dict(run.summary or {})
                rows = (
                    await session.execute(
                        select(Unit.status, func.count()).where(Unit.run_id == run.id).group_by(Unit.status)
                    )
                ).all()
                summary["unit_status_counts"] = {
                    (st.value if isinstance(st, UnitStatus) else str(st)): int(cnt) for st, cnt in rows
                }
                run.summary = summary
                run.revision = (run.revision or 0) + 1
                stats["finalized"] += 1
        return stats

    async def run_once(self, *, max_cycles: int = 50) -> dict[str, int]:
        """按 dispatch -> collect -> score -> finalize 推进直到一轮无新进展（有界）。"""
        totals: dict[str, int] = {}
        for _ in range(max_cycles):
            round_counts = [
                await self.dispatch_step(),
                await self.collect_step(),
                await self.score_step(),
                await self.finalize_step(),
            ]
            progressed = False
            for stats in round_counts:
                for key, value in stats.items():
                    if key == "in_flight":
                        continue
                    totals[key] = totals.get(key, 0) + value
                    if value:
                        progressed = True
            if not progressed:
                break
        return totals


coordinator_service = CoordinatorService()


__all__ = [
    "CoordinatorService",
    "coordinator_service",
    "compute_budget_limit",
    "is_rate_limited_error",
]
