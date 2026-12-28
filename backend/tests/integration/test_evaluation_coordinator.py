"""离线评估协调器：四步状态机、幂等、租约恢复、单样例失败分类与进程 --once。"""

from __future__ import annotations

import sys
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

import agent_platform.workers.evaluation_coordinator as coord_worker
from agent_platform.contexts.evaluation.application.coordinator_service import CoordinatorService
from agent_platform.contexts.evaluation.domain.enums import EvalRunStatus, UnitStatus
from agent_platform.contexts.evaluation.infrastructure.tables import (
    Attempt,
    EvalRun,
    ScoringResult,
    Unit,
)
from agent_platform.contexts.execution.domain.enums import RunStatus
from agent_platform.contexts.execution.infrastructure.repositories import ExecutionEventRepository
from agent_platform.contexts.execution.infrastructure.tables import Run as ExecutionRun
from agent_platform.shared.db import session_scope
from tests.integration.agent_helpers import create_agent, create_agent_version, create_model
from tests.integration.test_evaluation_runs import (
    _make_dataset_version,
    _make_prompt,
    _make_rule_scorer_version,
)

TERMINAL_EXEC_STATUSES = (RunStatus.SUCCESS, RunStatus.FAILED, RunStatus.CANCELLED)


async def _complete_exec_runs_in_db(eval_run_id: uuid.UUID) -> int:
    """在单事务内把本批次未终态的执行 Run 直接写成终态与轨迹事件。

    协调器测试关注状态机而非模型网络调用；直接落终态并递增 attempt_no / 改写 worker_id，
    避免本机常驻外部 Runner 抢占 PENDING 任务后用 fencing 覆盖测试预期。
    """
    completed = 0
    async with session_scope() as session:
        rows = list(
            (
                await session.scalars(
                    select(ExecutionRun)
                    .where(ExecutionRun.evaluation_owner_id == eval_run_id)
                    .with_for_update()
                )
            ).all()
        )
        for row in rows:
            if row.status in TERMINAL_EXEC_STATUSES:
                continue
            now = datetime.now(UTC)
            question = str((row.input or {}).get("question") or "")
            row.worker_id = "coord-test-direct"
            row.attempt_no = (row.attempt_no or 0) + 1
            row.lease_expires_at = None
            row.finished_at = now
            row.started_at = row.started_at or now
            if "RATE_CASE" in question:
                row.status = RunStatus.FAILED
                row.error = {"code": "MODEL_RATE_LIMITED", "message": "429 rate limit exceeded"}
            elif "FAIL_CASE" in question:
                row.status = RunStatus.FAILED
                row.error = {"code": "MODEL_UPSTREAM_ERROR", "message": "upstream boom"}
            else:
                row.status = RunStatus.SUCCESS
                row.error = None
                await ExecutionEventRepository().append(
                    session,
                    run_id=row.id,
                    type="run.completed",
                    payload={
                        "output": "结论 ok",
                        "usage": {"input_tokens": 10, "output_tokens": 5},
                    },
                )
            completed += 1
    return completed


async def _setup_eval_run(api_client, headers, case_inputs: list[dict]) -> uuid.UUID:
    model_a = await create_model(api_client, headers)
    model_b = await create_model(api_client, headers)
    pv = await _make_prompt(api_client, headers)
    agent = await create_agent(api_client, headers)
    av = await create_agent_version(
        api_client,
        headers,
        agent["id"],
        model_id=model_a["id"],
        prompt_version_id=pv,
    )
    ds_vid = await _make_dataset_version(api_client, headers, [{"input": c} for c in case_inputs])
    sv_id = await _make_rule_scorer_version(api_client, headers)
    created = await api_client.post(
        "/api/v1/evaluation/runs",
        headers=headers,
        json={
            "dataset_version_id": ds_vid,
            "scorer_version_id": sv_id,
            "candidates": [
                {
                    "key": "cand-a",
                    "base_agent_version_id": av["id"],
                    "overrides": {"model_id": model_a["id"]},
                },
                {
                    "key": "cand-b",
                    "base_agent_version_id": av["id"],
                    "overrides": {"model_id": model_b["id"]},
                },
            ],
        },
    )
    assert created.status_code == 201, created.text
    return uuid.UUID(created.json()["id"])


async def test_coordinator_pipeline_idempotency_and_once_entry(api_client, admin_headers, monkeypatch):
    run_id = await _setup_eval_run(api_client, admin_headers, [{"question": "NVDA"}, {"question": "TSM"}])
    coord = CoordinatorService(owner_id="coord-main")

    s1 = await coord.dispatch_step()
    assert s1["dispatched"] == 4, s1
    # 重复触发派发不重复创建执行或尝试
    s2 = await coord.dispatch_step()
    assert s2["dispatched"] == 0 and s2["adopted"] == 0

    async with session_scope() as session:
        attempts = list(await session.scalars(select(Attempt)))
        exec_runs = list(await session.scalars(select(ExecutionRun)))
        assert len(attempts) == 4 and len(exec_runs) == 4
        assert len({a.execution_run_id for a in attempts}) == 4
        assert all(r.evaluation_owner_id == run_id and r.evaluation_unit_id is not None for r in exec_runs)

    completed = await _complete_exec_runs_in_db(run_id)
    assert completed == 4
    c1 = await coord.collect_step()
    assert c1["collected_success"] == 4
    sc1 = await coord.score_step()
    assert sc1["scored_valid"] == 4

    # 重复评分幂等：ScoringResult 仍只有 4 条
    await coord.score_step()
    async with session_scope() as session:
        results = list(await session.scalars(select(ScoringResult)))
        assert len(results) == 4
        assert all(r.verdict_status.value == "VALID" and r.passed is True for r in results)

    # 用进程入口 --once 跑一轮（无剩余状态变化）并完成收尾
    async def _noop_dispose():
        return None

    monkeypatch.setattr(coord_worker, "dispose_engines", _noop_dispose)
    monkeypatch.setattr(sys, "argv", ["evaluation_coordinator", "--once"])
    await coord_worker.main()

    detail = await api_client.get(f"/api/v1/evaluation/runs/{run_id}", headers=admin_headers)
    assert detail.status_code == 200
    body = detail.json()
    assert body["status"] == "SUCCESS"
    assert body["progress"]["completed"] == 4 and body["progress"]["processed"] == 4
    assert body["failure_counts"] == {
        "rate_limit": 0,
        "execution_error": 0,
        "scoring_error": 0,
        "trace_missing": 0,
        "budget_exceeded": 0,
        "cancelled": 0,
    }

    units = (await api_client.get(f"/api/v1/evaluation/runs/{run_id}/units", headers=admin_headers)).json()
    assert all(u["status"] == "COMPLETED" and u["score"] == 100 for u in units)
    assert all(u["execution_run_id"] is not None and u["trace_id"] for u in units)


async def test_coordinator_expired_lease_recovers_without_new_exec_runs(api_client, admin_headers):
    run_id = await _setup_eval_run(api_client, admin_headers, [{"question": "NVDA"}, {"question": "AMD"}])
    coord_a = CoordinatorService(owner_id="coord-crashed")
    await coord_a.dispatch_step()

    # 模拟协调器 A 崩溃：所有执行中单元租约已过期且属于死进程
    async with session_scope() as session:
        await session.execute(
            Unit.__table__.update()
            .where(Unit.run_id == run_id)
            .values(lease_owner="coord-crashed", lease_expires_at=datetime.now(UTC) - timedelta(minutes=5))
        )

    coord_b = CoordinatorService(owner_id="coord-recovered")
    # 即使直接触发 recover/派发与回收，也只接管已有执行，绝不新建 execution.run
    adopted = await coord_b.dispatch_step()
    assert adopted["adopted"] == 0 and adopted["dispatched"] == 0
    collected = await coord_b.collect_step()
    assert collected["in_flight"] == 4

    async with session_scope() as session:
        exec_runs = list(
            await session.scalars(select(ExecutionRun).where(ExecutionRun.evaluation_owner_id == run_id))
        )
        attempts = list(
            await session.scalars(
                select(Attempt).join(Unit, Unit.id == Attempt.unit_id).where(Unit.run_id == run_id)
            )
        )
        assert len(exec_runs) == 4 and len(attempts) == 4

    # 模拟 SCORING 阶段崩溃租约过期：回收后人为将租约置为过期，评分步骤仍能恢复
    await _complete_exec_runs_in_db(run_id)
    await coord_b.collect_step()
    async with session_scope() as session:
        units = list(await session.scalars(select(Unit).where(Unit.run_id == run_id)))
        assert all(u.status == UnitStatus.SCORING for u in units)
        for u in units:
            u.lease_owner = "coord-other-live"
            u.lease_expires_at = datetime.now(UTC) + timedelta(minutes=5)

    # 他人持有未过期 SCORING 租约时不抢评分；租约过期后可恢复评分
    assert (await coord_b.score_step())["scored_valid"] == 0
    async with session_scope() as session:
        await session.execute(
            Unit.__table__.update()
            .where(Unit.run_id == run_id)
            .values(lease_expires_at=datetime.now(UTC) - timedelta(minutes=5))
        )
    assert (await coord_b.score_step())["scored_valid"] == 4
    await coord_b.finalize_step()
    async with session_scope() as session:
        erun = await session.get(EvalRun, run_id)
        assert erun is not None and erun.status == EvalRunStatus.SUCCESS
        results = list(await session.scalars(select(ScoringResult)))
        assert len(results) == 4


async def test_coordinator_single_case_rate_limit_and_exec_error_isolated(api_client, admin_headers):
    run_id = await _setup_eval_run(
        api_client,
        admin_headers,
        [{"question": "normal"}, {"question": "RATE_CASE trigger"}, {"question": "FAIL_CASE trigger"}],
    )
    coord = CoordinatorService(owner_id="coord-fail")
    d = await coord.dispatch_step()
    assert d["dispatched"] == 6
    assert await _complete_exec_runs_in_db(run_id) == 6
    c = await coord.collect_step()
    assert c["collected_success"] == 2
    assert c["collected_failed"] == 4

    await coord.score_step()
    await coord.finalize_step()

    detail = (await api_client.get(f"/api/v1/evaluation/runs/{run_id}", headers=admin_headers)).json()
    assert detail["status"] == "SUCCESS"
    assert detail["failure_counts"]["rate_limit"] == 2
    assert detail["failure_counts"]["execution_error"] == 2
    assert detail["progress"]["failed"] == 4 and detail["progress"]["completed"] == 2

    units = (await api_client.get(f"/api/v1/evaluation/runs/{run_id}/units", headers=admin_headers)).json()
    rate_units = [u for u in units if u["failure_category"] == "RATE_LIMIT"]
    exec_err_units = [u for u in units if u["failure_category"] == "EXECUTION_ERROR"]
    assert len(rate_units) == 2 and len(exec_err_units) == 2
    assert all(u["execution_outcome"] == "RATE_LIMITED" for u in rate_units)
    assert all(u["execution_outcome"] == "EXEC_FAILED" for u in exec_err_units)
    assert all(u["verdict_status"] is None and u["score"] is None for u in rate_units + exec_err_units)
    # 执行失败记录仍保留 execution_run_id 供追溯
    assert all(u["execution_run_id"] is not None for u in rate_units + exec_err_units)
