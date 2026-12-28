"""离线评估报告实时聚合与同口径对比服务（不落明细冗余表，按当前有效结果实时计算）。"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.contexts.evaluation.domain.enums import (
    TERMINAL_EVAL_RUN_STATUSES,
    UnitStatus,
    VerdictStatus,
)
from agent_platform.contexts.evaluation.infrastructure.tables import (
    Attempt,
    Candidate,
    CaseVersion,
    EvalRun,
    ScorerVersion,
    ScoringResult,
    Unit,
)
from agent_platform.contexts.execution.infrastructure.tables import Run as ExecutionRun
from agent_platform.contexts.insight.infrastructure.tables import LLMCall
from agent_platform.shared.db import session_scope
from agent_platform.shared.errors import NotFoundError, ValidationFailedError

TAG_NOTE = "各标签分组的分母可能重叠；每组通过率分母为 valid_count（通过+未通过有效判定数）"


@dataclass(slots=True)
class _UnitView:
    unit: Unit
    sr: ScoringResult | None
    exec_run_id: uuid.UUID | None
    trace_id: str | None


@dataclass(slots=True)
class _Bundle:
    run: EvalRun
    scorer_type: str | None
    candidates: list[Candidate]
    views: list[_UnitView]
    llm_calls_by_run: dict[uuid.UUID, list[LLMCall]]
    exec_error_by_id: dict[uuid.UUID, dict[str, Any] | None]
    expected_by_case_version: dict[uuid.UUID, str | None]


def _verdict(sr: ScoringResult | None) -> str | None:
    if sr is None:
        return None
    return sr.verdict_status.value if isinstance(sr.verdict_status, VerdictStatus) else str(sr.verdict_status)


def _percentile(sorted_values: list[int], ratio: float) -> float | None:
    if not sorted_values:
        return None
    if len(sorted_values) == 1:
        return float(sorted_values[0])
    pos = (len(sorted_values) - 1) * ratio
    low = int(pos)
    high = min(low + 1, len(sorted_values) - 1)
    value = sorted_values[low] + (sorted_values[high] - sorted_values[low]) * (pos - low)
    return round(value, 2)


def _metric_block(views: list[_UnitView]) -> dict[str, Any]:
    counts = {
        "passed": 0,
        "failed_verdict": 0,
        "rate_limited": 0,
        "execution_error": 0,
        "scoring_error": 0,
        "trace_missing": 0,
        "cancelled": 0,
        "budget_exceeded": 0,
        "in_progress": 0,
    }
    valid_scores: list[float] = []
    for view in views:
        u, sr = view.unit, view.sr
        verdict = _verdict(sr)
        if sr is not None and verdict == VerdictStatus.VALID.value:
            if sr.passed:
                counts["passed"] += 1
            else:
                counts["failed_verdict"] += 1
            if sr.score is not None:
                valid_scores.append(float(sr.score))
        elif sr is not None and verdict == VerdictStatus.TRACE_MISSING.value:
            counts["trace_missing"] += 1
        elif sr is not None and verdict == VerdictStatus.SCORING_ERROR.value:
            counts["scoring_error"] += 1
        elif u.status == UnitStatus.SKIPPED_BUDGET or u.failure_category == "BUDGET_EXCEEDED":
            counts["budget_exceeded"] += 1
        elif u.status == UnitStatus.CANCELLED or u.failure_category == "CANCELLED":
            counts["cancelled"] += 1
        elif u.failure_category == "RATE_LIMIT" or u.execution_outcome == "RATE_LIMITED":
            counts["rate_limited"] += 1
        elif u.failure_category == "TRACE_MISSING":
            counts["trace_missing"] += 1
        elif u.failure_category == "SCORING_ERROR":
            counts["scoring_error"] += 1
        elif u.status == UnitStatus.FAILED or u.failure_category == "EXECUTION_ERROR":
            counts["execution_error"] += 1
        else:
            counts["in_progress"] += 1

    valid_count = counts["passed"] + counts["failed_verdict"]
    pass_rate = round(counts["passed"] / valid_count, 6) if valid_count else None
    avg_score = round(sum(valid_scores) / len(valid_scores), 4) if valid_scores else None
    return {
        "total_units": len(views),
        "passed": counts["passed"],
        "failed_verdict": counts["failed_verdict"],
        "valid_count": valid_count,
        **counts,
        "pass_rate": pass_rate,
        "avg_score": avg_score,
    }


def _cost_summary(views: list[_UnitView], llm_calls_by_run: dict[uuid.UUID, list[LLMCall]]) -> dict[str, Any]:
    exec_ids = {view.exec_run_id for view in views if view.exec_run_id is not None}
    call_by_id: dict[uuid.UUID, LLMCall] = {}
    for exec_id in exec_ids:
        for call in llm_calls_by_run.get(exec_id, []):
            call_by_id[call.id] = call
    calls = list(call_by_id.values())
    input_tokens = sum(int(c.input_tokens or 0) for c in calls)
    output_tokens = sum(int(c.output_tokens or 0) for c in calls)
    rate_limited_calls = sum(
        1
        for c in calls
        if c.error_code and ("RATE_LIMIT" in str(c.error_code).upper() or "429" in str(c.error_code))
    )
    latencies = sorted(int(c.latency_ms or 0) for c in calls)
    avg_latency = round(sum(latencies) / len(latencies), 2) if latencies else None
    return {
        "execution_run_count": len(exec_ids),
        "llm_call_count": len(calls),
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "total_tokens": input_tokens + output_tokens,
        "rate_limited_calls": rate_limited_calls,
        "avg_latency_ms": avg_latency,
        "p50_latency_ms": _percentile(latencies, 0.5),
        "p95_latency_ms": _percentile(latencies, 0.95),
    }


def _in_partition(view: _UnitView, partition: str) -> bool:
    return partition in list(view.unit.partitions or [])


class ReportService:
    async def _load_bundle(self, session: AsyncSession, run_id: uuid.UUID) -> _Bundle:
        run = await session.get(EvalRun, run_id)
        if run is None:
            raise NotFoundError("evaluation run not found")
        candidates = list(
            await session.scalars(
                select(Candidate)
                .where(Candidate.run_id == run.id)
                .order_by(Candidate.created_at.asc(), Candidate.key.asc())
            )
        )
        units = list(
            await session.scalars(
                select(Unit).where(Unit.run_id == run.id).order_by(Unit.created_at.asc(), Unit.id.asc())
            )
        )
        unit_ids = [u.id for u in units]
        latest_attempt: dict[uuid.UUID, Attempt] = {}
        if unit_ids:
            for att_row in await session.scalars(
                select(Attempt)
                .where(Attempt.unit_id.in_(unit_ids))
                .order_by(Attempt.attempt_no.desc(), Attempt.created_at.desc())
            ):
                if att_row.unit_id not in latest_attempt:
                    latest_attempt[att_row.unit_id] = att_row

        attempt_ids = [a.id for a in latest_attempt.values()]
        sr_by_attempt: dict[uuid.UUID, ScoringResult] = {}
        if attempt_ids:
            for sr_row in await session.scalars(
                select(ScoringResult).where(ScoringResult.attempt_id.in_(attempt_ids))
            ):
                sr_by_attempt[sr_row.attempt_id] = sr_row

        exec_ids = {
            exec_id
            for u in units
            for exec_id in (
                u.execution_run_id,
                latest_attempt[u.id].execution_run_id if u.id in latest_attempt else None,
            )
            if exec_id is not None
        }
        trace_by_id: dict[uuid.UUID, str | None] = {}
        exec_error_by_id: dict[uuid.UUID, dict[str, Any] | None] = {}
        llm_calls_by_run: dict[uuid.UUID, list[LLMCall]] = {}
        if exec_ids:
            exec_list = list(exec_ids)
            for r_id, t_id, err in (
                await session.execute(
                    select(ExecutionRun.id, ExecutionRun.trace_id, ExecutionRun.error).where(
                        ExecutionRun.id.in_(exec_list)
                    )
                )
            ).all():
                trace_by_id[r_id] = t_id
                exec_error_by_id[r_id] = err
            for call in await session.scalars(select(LLMCall).where(LLMCall.run_id.in_(exec_list))):
                llm_calls_by_run.setdefault(call.run_id, []).append(call)

        views: list[_UnitView] = []
        for u in units:
            att = latest_attempt.get(u.id)
            exec_id = att.execution_run_id if att is not None else u.execution_run_id
            sr = sr_by_attempt.get(att.id) if att is not None else None
            views.append(
                _UnitView(
                    unit=u,
                    sr=sr,
                    exec_run_id=exec_id,
                    trace_id=trace_by_id.get(exec_id) if exec_id is not None else None,
                )
            )

        sv = await session.get(ScorerVersion, run.scorer_version_id)
        scorer_type = (
            sv.type.value if sv is not None and hasattr(sv.type, "value") else (str(sv.type) if sv else None)
        )
        expected_map: dict[uuid.UUID, str | None] = {
            cid: exp
            for cid, exp in (
                await session.execute(
                    select(CaseVersion.id, CaseVersion.expected_behavior).where(
                        CaseVersion.dataset_version_id == run.dataset_version_id
                    )
                )
            ).all()
        }
        return _Bundle(
            run=run,
            scorer_type=scorer_type,
            candidates=candidates,
            views=views,
            llm_calls_by_run=llm_calls_by_run,
            exec_error_by_id=exec_error_by_id,
            expected_by_case_version=expected_map,
        )

    def _progress(self, views: list[_UnitView]) -> dict[str, int]:
        status_counts: dict[str, int] = {}
        for v in views:
            key = v.unit.status.value if isinstance(v.unit.status, UnitStatus) else str(v.unit.status)
            status_counts[key] = status_counts.get(key, 0) + 1
        completed = status_counts.get(UnitStatus.COMPLETED.value, 0)
        failed = status_counts.get(UnitStatus.FAILED.value, 0)
        cancelled = status_counts.get(UnitStatus.CANCELLED.value, 0)
        skipped_budget = status_counts.get(UnitStatus.SKIPPED_BUDGET.value, 0)
        return {
            "total": len(views),
            "pending": status_counts.get(UnitStatus.PENDING.value, 0),
            "executing": status_counts.get(UnitStatus.EXECUTING.value, 0),
            "scoring": status_counts.get(UnitStatus.SCORING.value, 0),
            "completed": completed,
            "failed": failed,
            "cancelled": cancelled,
            "skipped_budget": skipped_budget,
            "processed": completed + failed + cancelled + skipped_budget,
        }

    def _failure_item(self, bundle: _Bundle, view: _UnitView, cand_key: str) -> dict[str, Any]:
        u, sr = view.unit, view.sr
        reason: str | None = None
        if sr is not None and sr.error:
            reason = str(sr.error.get("reason") or sr.error.get("message") or "") or None
        if not reason and view.exec_run_id is not None:
            err = bundle.exec_error_by_id.get(view.exec_run_id)
            if err:
                reason = str(err.get("message") or err.get("code") or "") or None
        if not reason:
            if u.status == UnitStatus.SKIPPED_BUDGET:
                budget = (bundle.run.summary or {}).get("budget") or {}
                reason = f"预算未执行（上限类型：{budget.get('limit_type') or 'BUDGET'}）"
            elif u.status == UnitStatus.CANCELLED:
                reason = "单元已取消"
        return {
            "unit_id": u.id,
            "candidate_key": cand_key,
            "case_key": u.case_key,
            "case_version_id": u.case_version_id,
            "partitions": list(u.partitions or []),
            "tags": list(u.tags or []),
            "status": u.status,
            "failure_category": u.failure_category,
            "verdict_status": _verdict(sr),
            "score": float(sr.score) if sr is not None and sr.score is not None else None,
            "passed": sr.passed if sr is not None else None,
            "input_values": dict(u.input_values or {}),
            "expected_behavior": bundle.expected_by_case_version.get(u.case_version_id),
            "actual_output": sr.actual_output if sr is not None else None,
            "output_source": dict(sr.output_source) if sr is not None and sr.output_source else None,
            "execution_run_id": view.exec_run_id,
            "trace_id": view.trace_id,
            "evidence": list(sr.evidence or []) if sr is not None else [],
            "reason": reason,
        }

    def _assemble_report(self, bundle: _Bundle, *, snapshot_requested: bool) -> dict[str, Any]:
        run = bundle.run
        cand_by_id = {c.id: c for c in bundle.candidates}
        is_terminal = run.status in TERMINAL_EVAL_RUN_STATUSES
        ready = is_terminal
        snapshot = snapshot_requested or not is_terminal

        by_candidate: list[dict[str, Any]] = []
        for cand in bundle.candidates:
            c_views = [v for v in bundle.views if v.unit.candidate_id == cand.id]
            model = (cand.snapshot or {}).get("model") or {}
            prompt = (cand.snapshot or {}).get("prompt") or {}
            by_candidate.append(
                {
                    "candidate_id": cand.id,
                    "candidate_key": cand.key,
                    "label": cand.label,
                    "config_hash": cand.config_hash,
                    "model_id": model.get("model_id"),
                    "prompt_version_id": prompt.get("prompt_version_id"),
                    "skill_codes": [
                        str(s.get("skill_code"))
                        for s in ((cand.snapshot or {}).get("skills") or [])
                        if s.get("skill_code")
                    ],
                    "validation": _metric_block([v for v in c_views if _in_partition(v, "VALIDATION")]),
                    "tuning": _metric_block([v for v in c_views if _in_partition(v, "TUNING")]),
                    "overall": _metric_block(c_views),
                    "cost": _cost_summary(c_views, bundle.llm_calls_by_run),
                }
            )

        all_tags = sorted({str(t) for v in bundle.views for t in (v.unit.tags or [])})
        by_tag = [
            {
                "tag": tag,
                "note": TAG_NOTE,
                "validation": _metric_block(
                    [v for v in bundle.views if tag in (v.unit.tags or []) and _in_partition(v, "VALIDATION")]
                ),
                "tuning": _metric_block(
                    [v for v in bundle.views if tag in (v.unit.tags or []) and _in_partition(v, "TUNING")]
                ),
                "overall": _metric_block([v for v in bundle.views if tag in (v.unit.tags or [])]),
            }
            for tag in all_tags
        ]

        failures = [
            self._failure_item(bundle, v, cand_by_id[v.unit.candidate_id].key)
            for v in bundle.views
            if not (v.sr is not None and _verdict(v.sr) == VerdictStatus.VALID.value and v.sr.passed is True)
            and v.unit.candidate_id in cand_by_id
        ]

        return {
            "run_id": run.id,
            "status": run.status,
            "ready": ready,
            "snapshot": snapshot,
            "revision": run.revision or 0,
            "dataset_version_id": run.dataset_version_id,
            "scorer_version_id": run.scorer_version_id,
            "scorer_type": bundle.scorer_type,
            "diff_dimensions": list(run.diff_dimensions or []),
            "allow_multi_diff": bool(run.allow_multi_diff),
            "source_run_id": run.source_run_id,
            "reuse_source": "rerun" if run.source_run_id is not None else "original",
            "max_units": run.max_units,
            "max_tokens": run.max_tokens,
            "created_at": run.created_at,
            "finished_at": run.finished_at,
            "progress": self._progress(bundle.views),
            "tag_note": TAG_NOTE,
            "overall": _metric_block(bundle.views),
            "validation": _metric_block([v for v in bundle.views if _in_partition(v, "VALIDATION")]),
            "tuning": _metric_block([v for v in bundle.views if _in_partition(v, "TUNING")]),
            "by_candidate": by_candidate,
            "by_tag": by_tag,
            "cost": _cost_summary(bundle.views, bundle.llm_calls_by_run),
            "failures": failures,
        }

    async def get_report(self, *, run_id: uuid.UUID, snapshot: bool = False) -> dict[str, Any]:
        async with session_scope() as session:
            bundle = await self._load_bundle(session, run_id)
            return self._assemble_report(bundle, snapshot_requested=snapshot)

    async def compare(
        self,
        *,
        run_ids: list[uuid.UUID],
        candidate_keys: list[str] | None = None,
    ) -> dict[str, Any]:
        # 去重保序
        ordered_ids = list(dict.fromkeys(run_ids))
        async with session_scope() as session:
            bundles = [await self._load_bundle(session, rid) for rid in ordered_ids]
            cand_key_set = set(candidate_keys) if candidate_keys else None

            llm_map = {b.run.id: b.llm_calls_by_run for b in bundles}
            groups_spec: list[tuple[str, uuid.UUID, str | None, str, list[_UnitView]]] = []
            if len(bundles) == 1:
                bundle = bundles[0]
                for cand in bundle.candidates:
                    if cand_key_set is not None and cand.key not in cand_key_set:
                        continue
                    views = [v for v in bundle.views if v.unit.candidate_id == cand.id]
                    groups_spec.append((cand.key, bundle.run.id, cand.key, cand.label, views))
            else:
                for bundle in bundles:
                    views = (
                        [
                            v
                            for v in bundle.views
                            if any(
                                c.key in cand_key_set
                                for c in bundle.candidates
                                if c.id == v.unit.candidate_id
                            )
                        ]
                        if cand_key_set is not None
                        else bundle.views
                    )
                    groups_spec.append((str(bundle.run.id), bundle.run.id, None, str(bundle.run.id), views))

            if len(groups_spec) < 2:
                raise ValidationFailedError(
                    "at least two groups are required to compare",
                    details=[
                        {
                            "field": "candidate_keys" if len(bundles) == 1 else "run_ids",
                            "reason": "need at least two distinct groups after filtering",
                        }
                    ],
                    code="EVALUATION_COMPARE_GROUPS_INSUFFICIENT",
                )

            # 跨运行对比必须先校验数据集版本与评分器版本完全一致
            base_run = bundles[0].run
            mismatches: list[dict[str, Any]] = []
            for field_name in ("dataset_version_id", "scorer_version_id"):
                base_val = getattr(base_run, field_name)
                if any(getattr(b.run, field_name) != base_val for b in bundles[1:]):
                    mismatches.append(
                        {
                            "field": field_name,
                            "expected": str(base_val),
                            "actual_by_run": {
                                str(b.run.id): str(getattr(b.run, field_name)) for b in bundles
                            },
                        }
                    )
            if mismatches:
                # 严格不返回任何通过率差异、得分差值或优劣结论字段
                return {
                    "compatible": False,
                    "mismatches": mismatches,
                    "groups": [],
                    "unique_failures": [],
                }

            group_items: list[dict[str, Any]] = []
            failed_cases_by_group: dict[str, set[str]] = {}
            case_meta: dict[str, tuple[uuid.UUID, str | None]] = {}
            present_count: dict[str, int] = {}
            for group_key, run_id, cand_key, label, views in groups_spec:
                failed_set = {
                    v.unit.case_key
                    for v in views
                    if v.sr is not None
                    and _verdict(v.sr) == VerdictStatus.VALID.value
                    and v.sr.passed is False
                }
                failed_cases_by_group[group_key] = failed_set
                present_cases: set[str] = set()
                for v in views:
                    present_cases.add(v.unit.case_key)
                    case_meta.setdefault(v.unit.case_key, (v.unit.case_version_id, cand_key))
                for ck in present_cases:
                    present_count[ck] = present_count.get(ck, 0) + 1

                group_items.append(
                    {
                        "group_key": group_key,
                        "run_id": run_id,
                        "candidate_key": cand_key,
                        "label": label,
                        "validation": _metric_block([v for v in views if _in_partition(v, "VALIDATION")]),
                        "tuning": _metric_block([v for v in views if _in_partition(v, "TUNING")]),
                        "cost": _cost_summary(views, llm_map[run_id]),
                    }
                )

            unique_failures: list[dict[str, Any]] = []
            for ck in sorted(case_meta):
                if present_count.get(ck, 0) < 2:
                    continue
                failing_groups = [
                    item for item in group_items if ck in failed_cases_by_group[item["group_key"]]
                ]
                if len(failing_groups) == 1:
                    fg = failing_groups[0]
                    case_version_id, _ = case_meta[ck]
                    unique_failures.append(
                        {
                            "case_version_id": case_version_id,
                            "case_key": ck,
                            "group_key": fg["group_key"],
                            "run_id": fg["run_id"],
                            "candidate_key": fg["candidate_key"],
                        }
                    )

            return {
                "compatible": True,
                "mismatches": [],
                "groups": group_items,
                "unique_failures": unique_failures,
            }


report_service = ReportService()

__all__ = ["ReportService", "report_service"]
