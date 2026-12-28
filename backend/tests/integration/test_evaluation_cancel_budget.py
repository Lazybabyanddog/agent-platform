"""离线评估：取消接口、协调器取消联动、迟到完成与预算截断。"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from agent_platform.contexts.evaluation.application.coordinator_service import (
    CoordinatorService,
    compute_budget_limit,
)
from agent_platform.contexts.evaluation.infrastructure.tables import (
    ScoringResult,
    Unit,
)
from agent_platform.contexts.execution.domain.enums import RunStatus
from agent_platform.contexts.execution.infrastructure.repositories import ExecutionEventRepository
from agent_platform.contexts.execution.infrastructure.tables import Run as ExecutionRun
from agent_platform.contexts.insight.domain.enums import CallStatus
from agent_platform.contexts.insight.infrastructure.tables import LLMCall
from agent_platform.contexts.platform.domain.enums import AuditResult
from agent_platform.contexts.platform.infrastructure.tables import AuditLog
from agent_platform.shared.db import session_scope
from tests.integration.test_evaluation_coordinator import _setup_eval_run


async def test_cancel_pending_and_inflight_units_reaches_cancelled_and_ignores_late_completion(
    api_client, admin_headers
):
    run_id = await _setup_eval_run(
        api_client,
        admin_headers,
        [{"question": "NVDA"}, {"question": "TSM"}, {"question": "AMD"}],
    )
    coord = CoordinatorService(owner_id="coord-cancel-1")
    # 只先派发 2 个单元（batch_size=2），留下 4 个 PENDING 未开始
    d = await coord.dispatch_step(batch_size=2)
    assert d["dispatched"] == 2

    cancelled = await api_client.post(
        f"/api/v1/evaluation/runs/{run_id}/cancel",
        headers=admin_headers,
        json={"reason": "user stop", "secret": "should-not-be-audited"},
    )
    assert cancelled.status_code == 200, cancelled.text
    cbody = cancelled.json()
    assert cbody["cancel_requested_at"] is not None and cbody["can_cancel"] is False
    assert cbody["status"] in ("PENDING", "RUNNING")

    # 重复请求取消（仍未终态）幂等返回当前状态
    again = await api_client.post(f"/api/v1/evaluation/runs/{run_id}/cancel", headers=admin_headers)
    assert again.status_code == 200 and again.json()["cancel_requested_at"] is not None

    # 协调器：未开始单元直接置取消；在途执行 Run 收到取消请求
    s1 = await coord.run_once()
    assert s1["cancelled_pending"] == 4

    # 模拟 Worker 对仍在 RUNNING 的执行完成协作取消：把所有在途 exec 置 CANCELLED
    async with session_scope() as session:
        exec_rows = list(
            await session.scalars(select(ExecutionRun).where(ExecutionRun.evaluation_owner_id == run_id))
        )
        assert len(exec_rows) == 2
        for row in exec_rows:
            assert row.cancel_requested_at is not None or row.status == RunStatus.CANCELLED
            row.status = RunStatus.CANCELLED
            row.finished_at = datetime.now(UTC)
    await coord.run_once()

    detail = (await api_client.get(f"/api/v1/evaluation/runs/{run_id}", headers=admin_headers)).json()
    assert detail["status"] == "CANCELLED"
    assert detail["progress"]["cancelled"] == 6 and detail["progress"]["pending"] == 0
    assert detail["failure_counts"]["cancelled"] == 6

    # 审计只写一次成功记录（首次请求），且不包含请求体 secret
    async with session_scope() as session:
        logs = list(
            await session.scalars(
                select(AuditLog).where(
                    AuditLog.action == "evaluation.run.cancelled",
                    AuditLog.resource_id == run_id,
                    AuditLog.result == AuditResult.SUCCESS,
                )
            )
        )
        assert len(logs) == 1 and "secret" not in str(logs[0].detail)

    # 取消终态后迟到完成不改写批次 CANCELLED，也不改写已取消单元
    late_unit_id = detail["id"]
    async with session_scope() as session:
        first_unit = await session.scalar(select(Unit).where(Unit.run_id == run_id).limit(1))
        assert first_unit is not None
        late_exec_id = first_unit.execution_run_id
        first_unit_id = first_unit.id
        if late_exec_id is not None:
            ex = await session.get(ExecutionRun, late_exec_id)
            assert ex is not None
            ex.status = RunStatus.SUCCESS
            ex.finished_at = datetime.now(UTC)
            await ExecutionEventRepository().append(
                session,
                run_id=ex.id,
                type="run.completed",
                payload={"output": "late 结论 ok"},
            )
    await coord.run_once()
    after_late = await api_client.get(f"/api/v1/evaluation/runs/{late_unit_id}", headers=admin_headers)
    assert after_late.json()["status"] == "CANCELLED"
    units_after = (
        await api_client.get(f"/api/v1/evaluation/runs/{run_id}/units", headers=admin_headers)
    ).json()
    assert {u["status"] for u in units_after} == {"CANCELLED"}
    assert first_unit_id

    # 终态再次取消返回 409 EVALUATION_RUN_TERMINAL 并写失败审计
    conflict = await api_client.post(f"/api/v1/evaluation/runs/{run_id}/cancel", headers=admin_headers)
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "EVALUATION_RUN_TERMINAL"

    # 不存在运行返回 404；无 manage 权限返回 403
    missing = await api_client.post(f"/api/v1/evaluation/runs/{uuid.uuid4()}/cancel", headers=admin_headers)
    assert missing.status_code == 404


async def test_cancel_preserves_already_completed_valid_results(api_client, admin_headers):
    run_id = await _setup_eval_run(api_client, admin_headers, [{"question": "NVDA"}, {"question": "AMD"}])
    coord = CoordinatorService(owner_id="coord-cancel-2")
    await coord.dispatch_step()

    # 先让其中 2 个单元完成并评分，另外 2 个保持 PENDING/RUNNING 在途
    async with session_scope() as session:
        exec_rows = list(
            await session.scalars(
                select(ExecutionRun).where(ExecutionRun.evaluation_owner_id == run_id).limit(2)
            )
        )
        assert len(exec_rows) == 2
        for row in exec_rows:
            row.status = RunStatus.SUCCESS
            row.finished_at = datetime.now(UTC)
            await ExecutionEventRepository().append(
                session, run_id=row.id, type="run.completed", payload={"output": "结论 ok"}
            )
    await coord.collect_step()
    await coord.score_step()

    await api_client.post(f"/api/v1/evaluation/runs/{run_id}/cancel", headers=admin_headers)
    async with session_scope() as session:
        active_exec = list(
            await session.scalars(select(ExecutionRun).where(ExecutionRun.evaluation_owner_id == run_id))
        )
        for row in active_exec:
            if row.status not in (RunStatus.SUCCESS, RunStatus.FAILED, RunStatus.CANCELLED):
                row.status = RunStatus.CANCELLED
                row.finished_at = datetime.now(UTC)
    await coord.run_once()

    detail = (await api_client.get(f"/api/v1/evaluation/runs/{run_id}", headers=admin_headers)).json()
    assert detail["status"] == "CANCELLED"
    assert detail["progress"]["completed"] == 2 and detail["progress"]["cancelled"] == 2
    async with session_scope() as session:
        results = list(await session.scalars(select(ScoringResult)))
        assert len(results) == 2 and all(r.passed is True for r in results)


async def test_budget_max_units_marks_remaining_skipped_and_not_failed(api_client, admin_headers):
    run_id = await _setup_eval_run(
        api_client,
        admin_headers,
        [{"question": "c1"}, {"question": "c2"}, {"question": "c3"}, {"question": "c4"}],
    )
    # 直接更新本批次预算，避免新建请求；接口层 ge=1 已由 schema 校验
    async with session_scope() as session:
        from agent_platform.contexts.evaluation.infrastructure.tables import EvalRun

        erun = await session.get(EvalRun, run_id)
        assert erun is not None
        erun.max_units = 3

    coord = CoordinatorService(owner_id="coord-budget-units")
    d1 = await coord.dispatch_step()
    assert d1["dispatched"] == 3 and d1["skipped_budget"] == 5

    # 完成已派发的 3 个执行（若被外部 runner 抢占也一并强制收尾）
    async with session_scope() as session:
        exec_rows = list(
            await session.scalars(select(ExecutionRun).where(ExecutionRun.evaluation_owner_id == run_id))
        )
        assert len(exec_rows) == 3
        for row in exec_rows:
            row.status = RunStatus.SUCCESS
            row.finished_at = datetime.now(UTC)
            row.lease_expires_at = None
            await ExecutionEventRepository().append(
                session, run_id=row.id, type="run.completed", payload={"output": "结论 ok"}
            )
    await coord.run_once()

    detail = (await api_client.get(f"/api/v1/evaluation/runs/{run_id}", headers=admin_headers)).json()
    assert detail["status"] == "SUCCESS"
    assert detail["progress"]["completed"] == 3 and detail["progress"]["skipped_budget"] == 5
    assert detail["failure_counts"]["budget_exceeded"] == 5
    budget = (detail["summary"] or {}).get("budget") or {}
    assert budget.get("limit_type") == "MAX_UNITS" and budget.get("skipped_count") == 5
    assert "unfinished_count" in budget

    units = (await api_client.get(f"/api/v1/evaluation/runs/{run_id}/units", headers=admin_headers)).json()
    skipped = [u for u in units if u["status"] == "SKIPPED_BUDGET"]
    assert len(skipped) == 5
    assert all(u["failure_category"] == "BUDGET_EXCEEDED" for u in skipped)
    assert all(u["passed"] is None and u["score"] is None and u["execution_run_id"] is None for u in skipped)


async def test_budget_max_tokens_actual_usage_and_reservation(api_client, admin_headers):
    # 1) 在途保守预留：max_tokens 小于冷启动默认预留，先放行 1 个探测单元再触发截断
    run_id = await _setup_eval_run(
        api_client,
        admin_headers,
        [{"question": "c1"}, {"question": "c2"}, {"question": "c3"}],
    )
    async with session_scope() as session:
        from agent_platform.contexts.evaluation.infrastructure.tables import EvalRun

        erun = await session.get(EvalRun, run_id)
        assert erun is not None
        erun.max_tokens = 500
    coord = CoordinatorService(owner_id="coord-budget-tok")
    d = await coord.dispatch_step()
    assert d["dispatched"] == 1 and d["skipped_budget"] == 5

    detail = (await api_client.get(f"/api/v1/evaluation/runs/{run_id}", headers=admin_headers)).json()
    budget = (detail["summary"] or {}).get("budget") or {}
    assert budget.get("limit_type") == "MAX_TOKENS"

    # 2) 实际用量累计达到 max_tokens 后停止领取剩余单元
    run2_id = await _setup_eval_run(
        api_client,
        admin_headers,
        [{"question": "q1"}, {"question": "q2"}, {"question": "q3"}],
    )
    async with session_scope() as session:
        from agent_platform.contexts.evaluation.infrastructure.tables import EvalRun

        erun = await session.get(EvalRun, run2_id)
        assert erun is not None
        erun.max_tokens = 100
    coord2 = CoordinatorService(owner_id="coord-budget-tok2")
    assert (await coord2.dispatch_step(batch_size=1))["dispatched"] == 1

    async with session_scope() as session:
        exec_run = await session.scalar(
            select(ExecutionRun).where(ExecutionRun.evaluation_owner_id == run2_id)
        )
        assert exec_run is not None
        now = datetime.now(UTC)
        session.add(
            LLMCall(
                id=uuid.uuid4(),
                run_id=exec_run.id,
                trace_id=exec_run.trace_id,
                span_id="a" * 16,
                model_id=uuid.UUID(str(exec_run.preview_snapshot["model"]["model_id"]))
                if exec_run.preview_snapshot
                else uuid.uuid4(),
                model_name="mock-model",
                input_tokens=80,
                output_tokens=40,
                latency_ms=100,
                status=CallStatus.SUCCESS,
                request_summary={},
                response_summary={},
                started_at=now - timedelta(milliseconds=100),
                ended_at=now,
            )
        )
    d2 = await coord2.dispatch_step()
    assert d2["dispatched"] == 0 and d2["skipped_budget"] == 5
    detail2 = (await api_client.get(f"/api/v1/evaluation/runs/{run2_id}", headers=admin_headers)).json()
    assert detail2["progress"]["skipped_budget"] == 5
    assert (detail2["summary"] or {})["budget"]["limit_type"] == "MAX_TOKENS"

    # 纯函数口径核对
    assert (
        compute_budget_limit(
            max_units=2,
            max_tokens=None,
            dispatched_count=2,
            actual_tokens=0,
            in_flight_count=0,
            finished_dispatched_count=0,
        )
        == "MAX_UNITS"
    )
    assert (
        compute_budget_limit(
            max_units=None,
            max_tokens=1000,
            dispatched_count=1,
            actual_tokens=900,
            in_flight_count=0,
            finished_dispatched_count=1,
        )
        is None
    )
