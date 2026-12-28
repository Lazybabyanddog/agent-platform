"""自动评分输入解析与规则评分落库。"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any, cast

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.contexts.evaluation.application.rule_engine import evaluate_rules
from agent_platform.contexts.evaluation.domain.enums import ScorerType, VerdictStatus
from agent_platform.contexts.evaluation.infrastructure.tables import (
    ScorerVersion,
    ScoringResult,
    Unit,
)
from agent_platform.contexts.execution.domain.enums import RunStatus
from agent_platform.contexts.execution.infrastructure.repositories import (
    ExecutionEventRepository,
    RunRepository,
)
from agent_platform.contexts.execution.infrastructure.tables import Run
from agent_platform.contexts.insight.domain.enums import CallStatus
from agent_platform.contexts.insight.infrastructure.repositories import ToolCallRepository
from agent_platform.contexts.insight.infrastructure.tables import ToolCall
from agent_platform.shared.errors import ValidationFailedError
from agent_platform.shared.ids import new_id


def ensure_supported_scorer_type(scorer_version: ScorerVersion) -> None:
    """离线运行只支持已实现的 RULE 评分器类型，其余显式拒绝而不伪造分数。"""
    if scorer_version.type != ScorerType.RULE:
        raise ValidationFailedError(
            f"scorer type {scorer_version.type.value} is not supported yet",
            details=[
                {
                    "field": "scorer_version_id",
                    "scorer_type": scorer_version.type.value,
                    "reason": f"scorer type {scorer_version.type.value} execution is not implemented",
                }
            ],
            code="EVALUATION_SCORER_TYPE_UNSUPPORTED",
        )


@dataclass(frozen=True, slots=True)
class ScoringInput:
    text: str | None
    trace: dict[str, Any] | None
    output_source: dict[str, Any]
    missing_reason: str | None = None


def _dig(data: Any, path: str) -> Any:
    current = data
    for part in path.split("."):
        if not isinstance(current, dict) or part not in current:
            return None
        current = current[part]
    return current


def _facts_from_body(response_body: Any) -> list[dict[str, Any]]:
    cur = response_body
    for _ in range(3):
        if not isinstance(cur, dict):
            return []
        facts = cur.get("facts")
        if isinstance(facts, list):
            return [f for f in facts if isinstance(f, dict) and f.get("ref_id")]
        nxt = cur.get("content")
        if not isinstance(nxt, dict):
            return []
        cur = nxt
    return []


def _select_occurrence(rows: list[Any], occurrence: Any) -> Any | None:
    if not rows:
        return None
    if occurrence == "first_success":
        return rows[0]
    if occurrence == "last_success":
        return rows[-1]
    if isinstance(occurrence, int) and not isinstance(occurrence, bool):
        return rows[occurrence - 1] if 1 <= occurrence <= len(rows) else None
    return rows[-1]


async def resolve_scoring_input(
    session: AsyncSession,
    *,
    execution_run_id: uuid.UUID,
    rules: dict[str, Any],
) -> ScoringInput:
    """读取执行最终回复与工具轨迹，按 output_source 解析被评正文。"""
    src = rules.get("output_source") or {"type": "final_output"}
    run: Run | None = await RunRepository().by_id(session, run_id=execution_run_id)
    if run is None:
        return ScoringInput(
            text=None, trace=None, output_source=src, missing_reason="execution run not found"
        )

    tool_rows: list[ToolCall] = await ToolCallRepository().list_for_run(session, run_id=execution_run_id)
    facts_by_ref: dict[str, Any] = {}
    tool_items: list[dict[str, Any]] = []
    for row in tool_rows:
        if row.status == CallStatus.SUCCESS:
            for fact in _facts_from_body(row.response_body):
                facts_by_ref[str(fact["ref_id"])] = fact
        tool_items.append({"tool_code": row.tool_code, "status": str(row.status.value)})

    applied_skills = [
        str(item["skill_code"])
        for item in (run.applied_skills or [])
        if isinstance(item, dict) and item.get("skill_code")
    ]
    trace: dict[str, Any] = {
        "available": run.status == RunStatus.SUCCESS,
        "run_status": str(run.status.value),
        "tool_calls": tool_items,
        "success_tool_call_count": sum(1 for t in tool_items if t["status"] == CallStatus.SUCCESS.value),
        "applied_skill_codes": applied_skills,
        "facts_by_ref": facts_by_ref,
    }

    src_type = src.get("type", "final_output")
    final_output = await ExecutionEventRepository().completed_output(session, run_id=execution_run_id)
    if src_type == "final_output":
        return ScoringInput(text=final_output or "", trace=trace, output_source=src)

    tool_code = str(src.get("tool_code") or "")
    field_path = str(src.get("field") or "")
    occurrence = src.get("occurrence", "last_success")
    candidates = [row for row in tool_rows if row.tool_code == tool_code and row.status == CallStatus.SUCCESS]
    selected = _select_occurrence(candidates, occurrence)
    body = (
        selected.request_body
        if src_type == "tool_input" and selected is not None
        else (selected.response_body if selected is not None else None)
    )
    extracted = _dig(body, field_path) if field_path else None
    if isinstance(extracted, str) and extracted.strip():
        return ScoringInput(text=extracted, trace=trace, output_source=src)

    if src.get("fallback_to_final_output") and final_output:
        resolved_src = {**src, "fallback_used": True}
        return ScoringInput(text=final_output, trace=trace, output_source=resolved_src)

    return ScoringInput(
        text=None,
        trace=trace,
        output_source=src,
        missing_reason=(f"field '{field_path}' not found in successful tool call '{tool_code}'"),
    )


def build_scoring_result(
    *,
    unit: Unit,
    attempt_id: uuid.UUID,
    scorer_version: ScorerVersion,
    scoring_input: ScoringInput,
) -> ScoringResult:
    """纯构造评分结果 ORM 对象（不落库），供协调器以幂等方式写入。"""
    if scoring_input.missing_reason is not None or scoring_input.text is None:
        return ScoringResult(
            id=new_id(),
            unit_id=unit.id,
            attempt_id=attempt_id,
            scorer_version_id=scorer_version.id,
            verdict_status=VerdictStatus.TRACE_MISSING,
            score=None,
            passed=None,
            actual_output=None,
            output_source=scoring_input.output_source,
            evidence=[],
            error={"reason": scoring_input.missing_reason or "scoring text unavailable"},
        )

    outcome = evaluate_rules(
        scorer_version.rules,
        text=scoring_input.text,
        trace=scoring_input.trace,
        min_score=scorer_version.min_score,
        max_score=scorer_version.max_score,
    )
    return ScoringResult(
        id=new_id(),
        unit_id=unit.id,
        attempt_id=attempt_id,
        scorer_version_id=scorer_version.id,
        verdict_status=outcome["verdict_status"],
        score=outcome["score"],
        passed=outcome["passed"],
        actual_output=scoring_input.text,
        output_source=scoring_input.output_source,
        evidence=outcome["evidence"],
        error=outcome["error"],
    )


async def insert_scoring_result(session: AsyncSession, result: ScoringResult) -> None:
    """以 attempt_id 唯一约束幂等写入评分结果。"""
    stmt = (
        insert(cast(Any, ScoringResult.__table__))
        .values(
            id=result.id,
            unit_id=result.unit_id,
            attempt_id=result.attempt_id,
            scorer_version_id=result.scorer_version_id,
            verdict_status=result.verdict_status,
            score=result.score,
            passed=result.passed,
            actual_output=result.actual_output,
            output_source=result.output_source,
            evidence=result.evidence,
            error=result.error,
        )
        .on_conflict_do_nothing(index_elements=["attempt_id"])
    )
    await session.execute(stmt)
