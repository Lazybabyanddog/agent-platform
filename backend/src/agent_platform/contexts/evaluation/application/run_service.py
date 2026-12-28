"""离线评估运行受理、候选快照冻结与查询服务。"""

from __future__ import annotations

import copy
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.contexts.agent.application.agent_service import agent_service
from agent_platform.contexts.agent.infrastructure.repositories import AgentVersionRepository
from agent_platform.contexts.catalog.domain.render import render_messages
from agent_platform.contexts.evaluation.api.schemas import (
    CandidateOverridesRequest,
    CandidateRequest,
    EvalRunCreateRequest,
)
from agent_platform.contexts.evaluation.application.repository import EvaluationRepository
from agent_platform.contexts.evaluation.application.scoring_service import (
    ensure_supported_scorer_type,
)
from agent_platform.contexts.evaluation.domain.enums import (
    TERMINAL_EVAL_RUN_STATUSES,
    EvalRunStatus,
    UnitStatus,
)
from agent_platform.contexts.evaluation.infrastructure.tables import (
    Attempt,
    Candidate,
    CaseVersion,
    DatasetVersion,
    EvalRun,
    ScorerVersion,
    ScoringResult,
    Unit,
)
from agent_platform.contexts.execution.infrastructure.tables import Run as ExecutionRun
from agent_platform.contexts.platform.application.audit_service import audit_service
from agent_platform.contexts.platform.domain.enums import AuditResult
from agent_platform.shared.context import ActorContext
from agent_platform.shared.db import session_scope
from agent_platform.shared.errors import (
    AppError,
    ConflictError,
    NotFoundError,
    ValidationFailedError,
)
from agent_platform.shared.hashing import config_hash
from agent_platform.shared.ids import new_id
from agent_platform.shared.logging import get_logger

logger = get_logger(__name__)

EVAL_RUN_STARTED = "evaluation.run.started"
EVAL_RUN_CANCELLED = "evaluation.run.cancelled"
EVAL_RUN_RERUN = "evaluation.run.rerun"
DEFAULT_UNIQUE_INPUT_KEYS = ("report_key",)
FINE_DIFF_ORDER = ("model", "prompt", "skills", "tools", "policy", "runtime_context")
COMPONENT_OVERRIDE_FIELDS = (
    "model_id",
    "prompt_version_id",
    "skill_version_ids",
    "skills",
    "tool_version_ids",
    "params",
    "policy",
    "runtime_context",
)

ACTIVE_UNIT_STATUSES = (UnitStatus.PENDING, UnitStatus.EXECUTING, UnitStatus.SCORING)


@dataclass(frozen=True, slots=True)
class ResolvedCandidate:
    key: str
    label: str
    direct_agent_version_id: uuid.UUID | None
    base_agent_version_id: uuid.UUID
    snapshot: dict[str, Any]
    config_hash: str
    input_overrides: dict[str, Any]
    has_component_overrides: bool
    stored_overrides: dict[str, Any]


def merge_unit_values(
    *,
    case_input: dict[str, Any],
    run_overrides: dict[str, Any],
    candidate_overrides: dict[str, Any],
    unique_input_keys: list[str],
    declared_variables: list[dict[str, Any]],
    unit_id: uuid.UUID,
) -> dict[str, Any]:
    """按「用例输入 < 运行公共覆盖 < 候选公共覆盖」合并，并对未显式提供的已声明唯一键注入单元唯一值。"""
    values: dict[str, Any] = {
        **case_input,
        **run_overrides,
        **candidate_overrides,
    }
    declared_names = {str(item["name"]) for item in declared_variables if item.get("name")}
    for key in unique_input_keys:
        if key not in values and key in declared_names:
            # UUIDv7 前 12 位 hex 为毫秒时间戳（同毫秒批量生成会撞车），取末尾 12 位随机位保证唯一
            values[key] = f"eval-{unit_id.hex[-12:]}"
    return values


def _fine_diff(base: dict[str, Any], target: dict[str, Any]) -> list[str]:
    changed: list[str] = []
    base_model, target_model = base.get("model") or {}, target.get("model") or {}
    if (base_model.get("model_id"), base_model.get("params") or {}) != (
        target_model.get("model_id"),
        target_model.get("params") or {},
    ):
        changed.append("model")

    base_prompt, target_prompt = base.get("prompt") or {}, target.get("prompt") or {}
    if (
        base_prompt.get("prompt_version_id") != target_prompt.get("prompt_version_id")
        or (base_prompt.get("messages") or []) != (target_prompt.get("messages") or [])
        or (base_prompt.get("variables") or []) != (target_prompt.get("variables") or [])
    ):
        changed.append("prompt")

    def skills_view(snap: dict[str, Any]) -> list[tuple[Any, ...]]:
        return sorted(
            (
                item.get("skill_code"),
                item.get("skill_version_id"),
                item.get("load_mode"),
            )
            for item in (snap.get("skills") or [])
        )

    if skills_view(base) != skills_view(target):
        changed.append("skills")

    def tools_view(snap: dict[str, Any]) -> list[str]:
        return sorted(str(item.get("tool_version_id")) for item in (snap.get("tools") or []))

    if tools_view(base) != tools_view(target):
        changed.append("tools")

    if (base.get("policy") or {}) != (target.get("policy") or {}):
        changed.append("policy")
    if list(base.get("runtime_context") or []) != list(target.get("runtime_context") or []):
        changed.append("runtime_context")
    return [item for item in FINE_DIFF_ORDER if item in changed]


def compute_diff_dimensions(
    resolved: list[ResolvedCandidate],
) -> tuple[list[str], list[str]]:
    """返回（对外差异维度列表, 细粒度差异子块并集）。"""
    baseline = resolved[0]
    fine_union: list[str] = []
    for other in resolved[1:]:
        for dim in _fine_diff(baseline.snapshot, other.snapshot):
            if dim not in fine_union:
                fine_union.append(dim)
    fine_union = [dim for dim in FINE_DIFF_ORDER if dim in fine_union]

    distinct_refs = {item.base_agent_version_id for item in resolved}
    any_component_override = any(item.has_component_overrides for item in resolved)
    if len(distinct_refs) > 1 and not any_component_override:
        return ["agent_version"], fine_union
    return fine_union, fine_union


def _normalize_skill_bindings(overrides: CandidateOverridesRequest) -> list[dict[str, Any]] | None:
    if overrides.skills is not None:
        return overrides.skills
    if overrides.skill_version_ids is not None:
        return [{"skill_version_id": str(sid), "mode": None} for sid in overrides.skill_version_ids]
    return None


def _candidate_problems(candidate_key: str, problems: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            **problem,
            "field": f"candidates.{candidate_key}.{problem.get('field', 'overrides')}",
            "candidate_key": candidate_key,
        }
        for problem in problems
    ]


async def resolve_candidates(
    session: AsyncSession, requests: list[CandidateRequest]
) -> list[ResolvedCandidate]:
    """解析候选输入为冻结快照与 config_hash，不持久化 AgentVersion。"""
    if len(requests) < 2:
        raise ValidationFailedError(
            "at least 2 candidates are required",
            details=[{"field": "candidates", "reason": "at least 2 candidates are required"}],
            code="EVALUATION_CANDIDATE_INVALID",
        )

    keys = [item.key for item in requests]
    if len(set(keys)) != len(keys):
        raise ValidationFailedError(
            "candidate keys must be unique",
            details=[{"field": "candidates.key", "reason": "duplicate candidate key"}],
            code="EVALUATION_CANDIDATE_INVALID",
        )

    repo = AgentVersionRepository()
    resolved: list[ResolvedCandidate] = []
    for req in requests:
        overrides = req.overrides or CandidateOverridesRequest()
        input_overrides = dict(overrides.input or {})
        ov_dump = overrides.model_dump(mode="json", exclude_none=True)
        has_comp = any(getattr(overrides, name) is not None for name in COMPONENT_OVERRIDE_FIELDS)

        if req.agent_version_id is not None:
            version = await repo.by_id(session, version_id=req.agent_version_id)
            if version is None:
                raise ValidationFailedError(
                    "candidate agent version not found",
                    details=[
                        {
                            "field": f"candidates.{req.key}.agent_version_id",
                            "candidate_key": req.key,
                            "reason": "agent version not found",
                        }
                    ],
                    code="EVALUATION_CANDIDATE_INVALID",
                )
            snapshot = copy.deepcopy(version.snapshot)
            base_version_id = req.agent_version_id
            direct_id = req.agent_version_id
            ov_dump["agent_version_id"] = str(req.agent_version_id)
        else:
            assert req.base_agent_version_id is not None
            base = await repo.by_id(session, version_id=req.base_agent_version_id)
            if base is None:
                raise ValidationFailedError(
                    "base agent version not found",
                    details=[
                        {
                            "field": f"candidates.{req.key}.base_agent_version_id",
                            "candidate_key": req.key,
                            "reason": "base agent version not found",
                        }
                    ],
                    code="EVALUATION_CANDIDATE_INVALID",
                )
            base_version_id = req.base_agent_version_id
            direct_id = None
            if has_comp:
                base_snap = base.snapshot
                model_id = overrides.model_id or uuid.UUID(str(base_snap["model"]["model_id"]))
                prompt_version_id = overrides.prompt_version_id or uuid.UUID(
                    str(base_snap["prompt"]["prompt_version_id"])
                )
                if overrides.tool_version_ids is None:
                    explicit_tools = [
                        uuid.UUID(str(t["tool_version_id"]))
                        for t in (base_snap.get("tools") or [])
                        if not t.get("sources") or "explicit" in t.get("sources", [])
                    ]
                else:
                    explicit_tools = list(overrides.tool_version_ids)
                skill_bindings = _normalize_skill_bindings(overrides)
                if skill_bindings is None:
                    skill_bindings = [
                        {
                            "skill_version_id": s["skill_version_id"],
                            "mode": s.get("load_mode"),
                        }
                        for s in (base_snap.get("skills") or [])
                    ]
                params = {**(base_snap["model"].get("params") or {}), **(overrides.params or {})}
                policy = dict(base_snap.get("policy") or {})
                if overrides.policy:
                    policy.update(overrides.policy)
                runtime_context = (
                    overrides.runtime_context
                    if overrides.runtime_context is not None
                    else list(base_snap.get("runtime_context") or [])
                )
                assembled = await agent_service.assemble_snapshot(
                    session,
                    agent_code=str(base_snap["agent_code"]),
                    model_id=model_id,
                    prompt_version_id=prompt_version_id,
                    tool_version_ids=explicit_tools,
                    skills=skill_bindings,
                    params=params,
                    policy=policy,
                    runtime_context=runtime_context,
                )
                if not assembled.available:
                    raise ValidationFailedError(
                        f"candidate {req.key} snapshot assembly failed",
                        details=_candidate_problems(req.key, assembled.problems),
                        code="EVALUATION_CANDIDATE_INVALID",
                    )
                snapshot = copy.deepcopy(assembled.snapshot)
            else:
                snapshot = copy.deepcopy(base.snapshot)

        digest = str(config_hash(snapshot))
        resolved.append(
            ResolvedCandidate(
                key=req.key,
                label=req.label or req.key,
                direct_agent_version_id=direct_id,
                base_agent_version_id=base_version_id,
                snapshot=snapshot,
                config_hash=digest,
                input_overrides=input_overrides,
                has_component_overrides=has_comp,
                stored_overrides=ov_dump,
            )
        )

    by_hash: dict[str, list[str]] = {}
    for item in resolved:
        by_hash.setdefault(item.config_hash, []).append(item.key)
    duplicates = {h: ks for h, ks in by_hash.items() if len(ks) > 1}
    if duplicates:
        raise ValidationFailedError(
            "duplicate candidate snapshots (identical config_hash)",
            details=[
                {
                    "field": "candidates",
                    "candidate_keys": ks,
                    "config_hash": h,
                    "reason": "duplicate config_hash among candidates",
                }
                for h, ks in duplicates.items()
            ],
            code="EVALUATION_CANDIDATE_DUPLICATE",
        )
    return resolved


def validate_run_inputs(
    *,
    resolved: list[ResolvedCandidate],
    cases: list[CaseVersion],
    run_overrides: dict[str, Any],
    unique_input_keys: list[str],
) -> dict[tuple[str, uuid.UUID], tuple[uuid.UUID, dict[str, Any]]]:
    """逐候选×用例校验 Prompt 变量并预计算生效入参（含按单元唯一化的注入值）。"""
    problems: list[dict[str, Any]] = []
    merged_map: dict[tuple[str, uuid.UUID], tuple[uuid.UUID, dict[str, Any]]] = {}
    for cand in resolved:
        prompt = cand.snapshot.get("prompt") or {}
        declarations = prompt.get("variables") or []
        messages = prompt.get("messages") or []
        declared_names = {str(v.get("name")) for v in declarations}
        for case in cases:
            unit_id = new_id()
            values = merge_unit_values(
                case_input=case.input or {},
                run_overrides=run_overrides,
                candidate_overrides=cand.input_overrides,
                unique_input_keys=unique_input_keys,
                declared_variables=declarations,
                unit_id=unit_id,
            )
            try:
                render_messages(messages, declarations, values)
            except ValidationFailedError as exc:
                for detail in exc.details:
                    reason = str(detail.get("reason", ""))
                    field = str(detail.get("field", ""))
                    var_name = field.removeprefix("variables.") if field.startswith("variables.") else ""
                    problems.append(
                        {
                            "field": f"candidates.{cand.key}.cases.{case.key}.{var_name or 'input'}",
                            "candidate_key": cand.key,
                            "case_key": case.key,
                            "variable": var_name,
                            "reason": reason,
                        }
                    )
                continue
            unknown = sorted(set(values) - declared_names)
            if unknown:
                for name in unknown:
                    problems.append(
                        {
                            "field": f"candidates.{cand.key}.cases.{case.key}.{name}",
                            "candidate_key": cand.key,
                            "case_key": case.key,
                            "variable": name,
                            "reason": f"unknown variable {name!r}",
                        }
                    )
                continue
            merged_map[(cand.key, case.id)] = (unit_id, values)
    if problems:
        raise ValidationFailedError(
            "candidate prompt variables validation failed",
            details=problems,
            code="EVALUATION_INPUT_INVALID",
        )
    return merged_map


class RunService:
    def __init__(self) -> None:
        self._repo = EvaluationRepository()

    async def _audit_create_failure(self, actor: ActorContext, error: AppError) -> None:
        try:
            await audit_service.record_detached(
                action=EVAL_RUN_STARTED,
                resource_type="evaluation.run",
                resource_id=None,
                actor=actor,
                result=AuditResult.FAILURE,
                detail={"error": error.code},
            )
        except Exception:
            logger.warning("evaluation_run_failure_audit_failed", exc_info=True)

    async def create(self, *, actor: ActorContext, request: EvalRunCreateRequest) -> uuid.UUID:
        try:
            return await self._create(actor=actor, request=request)
        except AppError as error:
            await self._audit_create_failure(actor, error)
            raise

    async def _create(self, *, actor: ActorContext, request: EvalRunCreateRequest) -> uuid.UUID:
        async with session_scope() as session:
            dataset_version = await session.get(DatasetVersion, request.dataset_version_id)
            if dataset_version is None:
                raise NotFoundError("dataset version not found")
            scorer_version = await session.get(ScorerVersion, request.scorer_version_id)
            if scorer_version is None:
                raise NotFoundError("scorer version not found")
            ensure_supported_scorer_type(scorer_version)

            resolved = await resolve_candidates(session, request.candidates)
            diff_dimensions, diff_detail = compute_diff_dimensions(resolved)
            if not diff_dimensions:
                raise ValidationFailedError(
                    "candidates have no effective differences",
                    details=[
                        {
                            "field": "candidates",
                            "diff_dimensions": [],
                            "reason": "no effective diff dimensions between candidates",
                        }
                    ],
                    code="EVALUATION_DIFF_INVALID",
                )
            if len(diff_dimensions) > 1 and not request.allow_multi_diff:
                raise ValidationFailedError(
                    f"candidates differ in multiple dimensions: {diff_dimensions}; "
                    "set allow_multi_diff=true to allow",
                    details=[
                        {
                            "field": "allow_multi_diff",
                            "diff_dimensions": diff_dimensions,
                            "reason": "multiple diff dimensions require allow_multi_diff=true",
                        }
                    ],
                    code="EVALUATION_DIFF_INVALID",
                )

            unique_keys = (
                list(request.unique_input_keys)
                if request.unique_input_keys is not None
                else list(DEFAULT_UNIQUE_INPUT_KEYS)
            )
            cases = await self._repo.case_versions(session, version_id=dataset_version.id)
            if not cases:
                raise ValidationFailedError(
                    "dataset version has no cases",
                    details=[{"field": "dataset_version_id", "reason": "no case versions"}],
                    code="EVALUATION_DATASET_EMPTY",
                )
            merged_map = validate_run_inputs(
                resolved=resolved,
                cases=cases,
                run_overrides=request.input_overrides,
                unique_input_keys=unique_keys,
            )

            run = EvalRun(
                id=new_id(),
                dataset_version_id=dataset_version.id,
                scorer_version_id=scorer_version.id,
                status=EvalRunStatus.PENDING,
                allow_multi_diff=request.allow_multi_diff,
                diff_dimensions=diff_dimensions,
                input_overrides=request.input_overrides,
                unique_input_keys=unique_keys,
                env=request.env,
                max_units=request.max_units,
                max_tokens=request.max_tokens,
                revision=0,
                summary={"diff_detail": diff_detail},
                created_by=actor.actor_id,
            )
            session.add(run)
            await session.flush()

            for cand in resolved:
                cand_row = Candidate(
                    id=new_id(),
                    run_id=run.id,
                    key=cand.key,
                    label=cand.label,
                    base_agent_version_id=cand.base_agent_version_id,
                    snapshot=cand.snapshot,
                    config_hash=cand.config_hash,
                    overrides=cand.stored_overrides,
                )
                session.add(cand_row)
                await session.flush()
                for case in cases:
                    unit_id, values = merged_map[(cand.key, case.id)]
                    session.add(
                        Unit(
                            id=unit_id,
                            run_id=run.id,
                            candidate_id=cand_row.id,
                            case_version_id=case.id,
                            case_key=case.key,
                            partitions=list(case.partitions),
                            tags=list(case.tags),
                            status=UnitStatus.PENDING,
                            input_values=values,
                        )
                    )

            await audit_service.record(
                session,
                action=EVAL_RUN_STARTED,
                resource_type="evaluation.run",
                resource_id=run.id,
                actor=actor,
                detail={
                    "dataset_version_id": str(dataset_version.id),
                    "scorer_version_id": str(scorer_version.id),
                    "candidate_keys": [c.key for c in resolved],
                    "diff_dimensions": diff_dimensions,
                    "case_count": len(cases),
                },
            )
            await session.flush()
            return run.id

    @staticmethod
    def _candidate_summary(row: Candidate) -> dict[str, Any]:
        snap = row.snapshot or {}
        model = snap.get("model") or {}
        prompt = snap.get("prompt") or {}
        return {
            "id": row.id,
            "key": row.key,
            "label": row.label,
            "base_agent_version_id": row.base_agent_version_id,
            "agent_version_id": (row.overrides or {}).get("agent_version_id"),
            "config_hash": row.config_hash,
            "model_id": model.get("model_id"),
            "model_code": model.get("code"),
            "prompt_version_id": prompt.get("prompt_version_id"),
            "tool_version_ids": [str(t.get("tool_version_id")) for t in (snap.get("tools") or [])],
            "skill_codes": [str(s.get("skill_code")) for s in (snap.get("skills") or [])],
            "input_overrides": dict((row.overrides or {}).get("input") or {}),
        }

    @staticmethod
    def _progress_and_failures(
        status_counts: dict[str, int], failure_cat_counts: dict[str, int]
    ) -> tuple[dict[str, int], dict[str, int]]:
        total = sum(status_counts.values())
        completed = status_counts.get(UnitStatus.COMPLETED.value, 0)
        failed = status_counts.get(UnitStatus.FAILED.value, 0)
        cancelled = status_counts.get(UnitStatus.CANCELLED.value, 0)
        skipped_budget = status_counts.get(UnitStatus.SKIPPED_BUDGET.value, 0)
        pending = status_counts.get(UnitStatus.PENDING.value, 0)
        executing = status_counts.get(UnitStatus.EXECUTING.value, 0)
        scoring = status_counts.get(UnitStatus.SCORING.value, 0)
        progress = {
            "total": total,
            "pending": pending,
            "executing": executing,
            "scoring": scoring,
            "completed": completed,
            "failed": failed,
            "cancelled": cancelled,
            "skipped_budget": skipped_budget,
            "processed": completed + failed + cancelled + skipped_budget,
        }
        failures = {
            "rate_limit": failure_cat_counts.get("RATE_LIMIT", 0),
            "execution_error": failure_cat_counts.get("EXECUTION_ERROR", 0),
            "scoring_error": failure_cat_counts.get("SCORING_ERROR", 0),
            "trace_missing": failure_cat_counts.get("TRACE_MISSING", 0),
            "budget_exceeded": max(skipped_budget, failure_cat_counts.get("BUDGET_EXCEEDED", 0)),
            "cancelled": cancelled,
        }
        return progress, failures

    async def _build_run_views(
        self, session: AsyncSession, runs: list[EvalRun], *, with_candidates: bool
    ) -> list[dict[str, Any]]:
        if not runs:
            return []
        run_ids = [r.id for r in runs]
        status_rows = (
            await session.execute(
                select(Unit.run_id, Unit.status, func.count())
                .where(Unit.run_id.in_(run_ids))
                .group_by(Unit.run_id, Unit.status)
            )
        ).all()
        cat_rows = (
            await session.execute(
                select(Unit.run_id, Unit.failure_category, func.count())
                .where(Unit.run_id.in_(run_ids), Unit.failure_category.is_not(None))
                .group_by(Unit.run_id, Unit.failure_category)
            )
        ).all()
        cand_rows = (
            list(await session.scalars(select(Candidate).where(Candidate.run_id.in_(run_ids))))
            if with_candidates
            else []
        )

        status_map: dict[uuid.UUID, dict[str, int]] = {rid: {} for rid in run_ids}
        for rid, st, cnt in status_rows:
            key = st.value if isinstance(st, UnitStatus) else str(st)
            status_map[rid][key] = int(cnt)
        cat_map: dict[uuid.UUID, dict[str, int]] = {rid: {} for rid in run_ids}
        for rid, cat, cnt in cat_rows:
            key = str(cat)
            cat_map[rid][key] = int(cnt)

        views: list[dict[str, Any]] = []
        for run in runs:
            progress, failures = self._progress_and_failures(status_map[run.id], cat_map[run.id])
            is_terminal = run.status in TERMINAL_EVAL_RUN_STATUSES
            summary = dict(run.summary or {})
            views.append(
                {
                    "id": run.id,
                    "status": run.status,
                    "dataset_version_id": run.dataset_version_id,
                    "scorer_version_id": run.scorer_version_id,
                    "source_run_id": run.source_run_id,
                    "allow_multi_diff": run.allow_multi_diff,
                    "diff_dimensions": list(run.diff_dimensions or []),
                    "diff_detail": list(summary.get("diff_detail") or []),
                    "input_overrides": dict(run.input_overrides or {}),
                    "unique_input_keys": list(run.unique_input_keys or []),
                    "env": run.env,
                    "max_units": run.max_units,
                    "max_tokens": run.max_tokens,
                    "cancel_requested_at": run.cancel_requested_at,
                    "started_at": run.started_at,
                    "finished_at": run.finished_at,
                    "revision": run.revision,
                    "error": run.error,
                    "summary": run.summary,
                    "created_by": run.created_by,
                    "created_at": run.created_at,
                    "updated_at": run.updated_at,
                    "progress": progress,
                    "failure_counts": failures,
                    "candidates": [self._candidate_summary(c) for c in cand_rows if c.run_id == run.id],
                    "can_cancel": not is_terminal and run.cancel_requested_at is None,
                    "can_rerun": is_terminal,
                    "coordinator_hint": (
                        "evaluation-coordinator process is required to dispatch pending units"
                        if run.status == EvalRunStatus.PENDING
                        else None
                    ),
                }
            )
        return views

    async def list_runs(
        self,
        *,
        status: EvalRunStatus | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        async with session_scope() as session:
            stmt = select(EvalRun).order_by(EvalRun.created_at.desc()).limit(limit).offset(offset)
            if status is not None:
                stmt = stmt.where(EvalRun.status == status)
            runs = list(await session.scalars(stmt))
            return await self._build_run_views(session, runs, with_candidates=False)

    async def get_detail(self, *, run_id: uuid.UUID) -> dict[str, Any]:
        async with session_scope() as session:
            run = await session.get(EvalRun, run_id)
            if run is None:
                raise NotFoundError("evaluation run not found")
            views = await self._build_run_views(session, [run], with_candidates=True)
            return views[0]

    async def list_units(
        self,
        *,
        run_id: uuid.UUID,
        candidate_id: uuid.UUID | None = None,
        case_key: str | None = None,
        status: UnitStatus | None = None,
        failure_category: str | None = None,
    ) -> list[dict[str, Any]]:
        async with session_scope() as session:
            run = await session.get(EvalRun, run_id)
            if run is None:
                raise NotFoundError("evaluation run not found")

            stmt = select(Unit).where(Unit.run_id == run_id)
            if candidate_id is not None:
                stmt = stmt.where(Unit.candidate_id == candidate_id)
            if case_key is not None:
                stmt = stmt.where(Unit.case_key == case_key)
            if status is not None:
                stmt = stmt.where(Unit.status == status)
            if failure_category is not None:
                stmt = stmt.where(Unit.failure_category == failure_category)
            units = list(await session.scalars(stmt.order_by(Unit.created_at.asc(), Unit.id.asc())))
            if not units:
                return []

            unit_ids = [u.id for u in units]
            cand_keys = {
                cid: ckey
                for cid, ckey in (
                    await session.execute(
                        select(Candidate.id, Candidate.key).where(Candidate.run_id == run_id)
                    )
                ).all()
            }
            expected_map = {
                cvid: exp
                for cvid, exp in (
                    await session.execute(
                        select(CaseVersion.id, CaseVersion.expected_behavior).where(
                            CaseVersion.dataset_version_id == run.dataset_version_id
                        )
                    )
                ).all()
            }
            attempt_rows = list(
                await session.scalars(
                    select(Attempt).where(Attempt.unit_id.in_(unit_ids)).order_by(Attempt.attempt_no.desc())
                )
            )
            latest_attempt: dict[uuid.UUID, Attempt] = {}
            for attempt_row in attempt_rows:
                if attempt_row.unit_id not in latest_attempt:
                    latest_attempt[attempt_row.unit_id] = attempt_row

            attempt_ids = [a.id for a in latest_attempt.values()]
            scoring_map: dict[uuid.UUID, ScoringResult] = {}
            trace_map: dict[uuid.UUID, str | None] = {}
            if attempt_ids:
                results = await session.scalars(
                    select(ScoringResult).where(ScoringResult.attempt_id.in_(attempt_ids))
                )
                for sr_row in results:
                    scoring_map[sr_row.attempt_id] = sr_row

            exec_error_map: dict[uuid.UUID, dict[str, Any] | None] = {}
            exec_run_ids = list({u.execution_run_id for u in units if u.execution_run_id is not None})
            if exec_run_ids:
                exec_rows = (
                    await session.execute(
                        select(ExecutionRun.id, ExecutionRun.trace_id, ExecutionRun.error).where(
                            ExecutionRun.id.in_(exec_run_ids)
                        )
                    )
                ).all()
                trace_map = {r_id: t_id for r_id, t_id, _ in exec_rows}
                exec_error_map = {r_id: err for r_id, _, err in exec_rows}

            items: list[dict[str, Any]] = []
            for unit in units:
                att = latest_attempt.get(unit.id)
                sr = scoring_map.get(att.id) if att is not None else None
                exec_run_id = att.execution_run_id if att is not None else unit.execution_run_id
                items.append(
                    {
                        "id": unit.id,
                        "run_id": unit.run_id,
                        "candidate_id": unit.candidate_id,
                        "candidate_key": cand_keys.get(unit.candidate_id),
                        "case_version_id": unit.case_version_id,
                        "case_key": unit.case_key,
                        "partitions": list(unit.partitions or []),
                        "tags": list(unit.tags or []),
                        "status": unit.status,
                        "execution_outcome": unit.execution_outcome,
                        "failure_category": unit.failure_category,
                        "input_values": dict(unit.input_values or {}),
                        "expected_behavior": expected_map.get(unit.case_version_id),
                        "execution_run_id": exec_run_id,
                        "trace_id": trace_map.get(exec_run_id) if exec_run_id else None,
                        "attempt_id": att.id if att is not None else None,
                        "attempt_no": att.attempt_no if att is not None else None,
                        "verdict_status": sr.verdict_status if sr is not None else None,
                        "score": sr.score if sr is not None else None,
                        "passed": sr.passed if sr is not None else None,
                        "actual_output": sr.actual_output if sr is not None else None,
                        "output_source": sr.output_source if sr is not None else None,
                        "evidence": list(sr.evidence or []) if sr is not None else [],
                        "error": (
                            sr.error
                            if sr is not None and sr.error is not None
                            else exec_error_map.get(exec_run_id)
                            if exec_run_id is not None
                            else None
                        ),
                        "started_at": unit.started_at,
                        "finished_at": unit.finished_at,
                    }
                )
            return items

    async def ensure_non_terminal(self, session: AsyncSession, run_id: uuid.UUID) -> EvalRun:
        run = await session.get(EvalRun, run_id)
        if run is None:
            raise NotFoundError("evaluation run not found")
        if run.status in TERMINAL_EVAL_RUN_STATUSES:
            raise ConflictError(
                "evaluation run already reached a terminal status",
                code="EVALUATION_RUN_TERMINAL",
            )
        return run

    async def _audit_action_failure(
        self,
        *,
        actor: ActorContext,
        action: str,
        run_id: uuid.UUID | None,
        error: AppError,
    ) -> None:
        try:
            await audit_service.record_detached(
                action=action,
                resource_type="evaluation.run",
                resource_id=run_id,
                actor=actor,
                result=AuditResult.FAILURE,
                detail={"error": error.code},
            )
        except Exception:
            logger.warning("evaluation_action_failure_audit_failed", action=action, exc_info=True)

    async def cancel(self, *, actor: ActorContext, run_id: uuid.UUID) -> dict[str, Any]:
        """请求取消非终态评估批次；终态再次取消抛 409 EVALUATION_RUN_TERMINAL。"""
        try:
            async with session_scope() as session:
                run = await session.scalar(select(EvalRun).where(EvalRun.id == run_id).with_for_update())
                if run is None:
                    raise NotFoundError("evaluation run not found")
                if run.status in TERMINAL_EVAL_RUN_STATUSES:
                    raise ConflictError(
                        "evaluation run already reached a terminal status",
                        code="EVALUATION_RUN_TERMINAL",
                    )
                now = datetime.now(UTC)
                if run.cancel_requested_at is None:
                    run.cancel_requested_at = now
                    run.revision = (run.revision or 0) + 1
                    await audit_service.record(
                        session,
                        action=EVAL_RUN_CANCELLED,
                        resource_type="evaluation.run",
                        resource_id=run.id,
                        actor=actor,
                        detail={"previous_status": str(run.status.value)},
                    )
                    await session.flush()
            return await self.get_detail(run_id=run_id)
        except AppError as error:
            await self._audit_action_failure(
                actor=actor,
                action=EVAL_RUN_CANCELLED,
                run_id=run_id,
                error=error,
            )
            raise

    async def rerun(self, *, actor: ActorContext, run_id: uuid.UUID) -> uuid.UUID:
        """对已终态运行按原冻结绑定创建新的待执行运行，source_run_id 指向来源批次。"""
        try:
            async with session_scope() as session:
                source = await session.scalar(select(EvalRun).where(EvalRun.id == run_id).with_for_update())
                if source is None:
                    raise NotFoundError("evaluation run not found")
                if source.status not in TERMINAL_EVAL_RUN_STATUSES:
                    raise ConflictError(
                        "only terminal evaluation runs can be rerun",
                        code="EVALUATION_RUN_NOT_TERMINAL",
                    )

                src_candidates = list(
                    await session.scalars(select(Candidate).where(Candidate.run_id == source.id))
                )
                src_units = list(await session.scalars(select(Unit).where(Unit.run_id == source.id)))
                case_ids = list({u.case_version_id for u in src_units})
                case_rows = {
                    c.id: c
                    for c in await session.scalars(select(CaseVersion).where(CaseVersion.id.in_(case_ids)))
                }

                summary = dict(source.summary or {})
                summary.pop("unit_status_counts", None)
                summary["source_run_id"] = str(source.id)
                new_run = EvalRun(
                    id=new_id(),
                    dataset_version_id=source.dataset_version_id,
                    scorer_version_id=source.scorer_version_id,
                    status=EvalRunStatus.PENDING,
                    allow_multi_diff=source.allow_multi_diff,
                    diff_dimensions=list(source.diff_dimensions or []),
                    input_overrides=dict(source.input_overrides or {}),
                    unique_input_keys=list(source.unique_input_keys or []),
                    env=source.env,
                    max_units=source.max_units,
                    max_tokens=source.max_tokens,
                    source_run_id=source.id,
                    revision=0,
                    summary=summary,
                    created_by=actor.actor_id,
                )
                session.add(new_run)
                await session.flush()

                unit_count = 0
                for cand in src_candidates:
                    new_cand_id = new_id()
                    session.add(
                        Candidate(
                            id=new_cand_id,
                            run_id=new_run.id,
                            key=cand.key,
                            label=cand.label,
                            base_agent_version_id=cand.base_agent_version_id,
                            snapshot=copy.deepcopy(cand.snapshot or {}),
                            config_hash=cand.config_hash,
                            overrides=copy.deepcopy(cand.overrides or {}),
                        )
                    )
                    await session.flush()
                    cand_units = [u for u in src_units if u.candidate_id == cand.id]
                    for src_unit in cand_units:
                        case = case_rows.get(src_unit.case_version_id)
                        if case is None:
                            raise NotFoundError("source case version not found")
                        new_unit_id = new_id()
                        declarations = (cand.snapshot or {}).get("prompt", {}).get("variables") or []
                        values = merge_unit_values(
                            case_input=dict(case.input or {}),
                            run_overrides=dict(source.input_overrides or {}),
                            candidate_overrides=dict((cand.overrides or {}).get("input") or {}),
                            unique_input_keys=list(source.unique_input_keys or []),
                            declared_variables=declarations,
                            unit_id=new_unit_id,
                        )
                        session.add(
                            Unit(
                                id=new_unit_id,
                                run_id=new_run.id,
                                candidate_id=new_cand_id,
                                case_version_id=case.id,
                                case_key=src_unit.case_key,
                                partitions=list(src_unit.partitions or []),
                                tags=list(src_unit.tags or []),
                                status=UnitStatus.PENDING,
                                input_values=values,
                            )
                        )
                        unit_count += 1

                await audit_service.record(
                    session,
                    action=EVAL_RUN_RERUN,
                    resource_type="evaluation.run",
                    resource_id=new_run.id,
                    actor=actor,
                    detail={
                        "source_run_id": str(source.id),
                        "dataset_version_id": str(new_run.dataset_version_id),
                        "scorer_version_id": str(new_run.scorer_version_id),
                        "unit_count": unit_count,
                    },
                )
                await session.flush()
                return new_run.id
        except AppError as error:
            await self._audit_action_failure(
                actor=actor,
                action=EVAL_RUN_RERUN,
                run_id=run_id,
                error=error,
            )
            raise


run_service = RunService()
