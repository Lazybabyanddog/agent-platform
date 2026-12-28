"""离线评估报告聚合、成本耗时去重、缺失轨迹下钻、跨报告对比与权限。"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select

from agent_platform.contexts.evaluation.application.coordinator_service import CoordinatorService
from agent_platform.contexts.evaluation.domain.enums import UnitStatus
from agent_platform.contexts.evaluation.infrastructure.tables import (
    Candidate,
    Unit,
)
from agent_platform.contexts.execution.domain.enums import RunStatus
from agent_platform.contexts.execution.infrastructure.repositories import ExecutionEventRepository
from agent_platform.contexts.execution.infrastructure.tables import Run as ExecutionRun
from agent_platform.contexts.insight.domain.enums import CallStatus
from agent_platform.contexts.insight.infrastructure.tables import LLMCall, ToolCall
from agent_platform.shared.db import session_scope
from tests.integration.agent_helpers import create_agent, create_agent_version, create_model
from tests.integration.test_authorization import _member_headers
from tests.integration.test_evaluation_coordinator import _complete_exec_runs_in_db
from tests.integration.test_evaluation_runs import (
    _make_prompt,
)


async def _make_report_scorer(api_client, headers) -> tuple[str, str]:
    scorer = await api_client.post(
        "/api/v1/evaluation/scorers",
        headers=headers,
        json={
            "code": f"rule-rep-{uuid.uuid4().hex[:8]}",
            "name": "Report Rule Scorer",
            "type": "RULE",
            "rules": {
                "output_source": {
                    "type": "tool_input",
                    "tool_code": "submit_report",
                    "field": "conclusion",
                },
                "checks": [{"id": "k1", "type": "contains", "value": "结论"}],
            },
            "prompt_template": "按规则评分",
            "check_scope": ["output"],
            "min_score": 60,
            "max_score": 100,
        },
    )
    assert scorer.status_code == 201, scorer.text
    sv = await api_client.post(f"/api/v1/evaluation/scorers/{scorer.json()['id']}/versions", headers=headers)
    assert sv.status_code == 201, sv.text
    return scorer.json()["id"], sv.json()["id"]


async def _make_report_dataset(api_client, headers) -> tuple[str, str]:
    ds = await api_client.post(
        "/api/v1/evaluation/datasets",
        headers=headers,
        json={"code": f"ds-rep-{uuid.uuid4().hex[:8]}", "name": "Report DS"},
    )
    assert ds.status_code == 201, ds.text
    ds_id = ds.json()["id"]
    cases = [
        ("v-pass", "VPASS", ["VALIDATION"], ["core", "ops"]),
        ("v-fail", "VFAIL", ["VALIDATION"], ["core"]),
        ("v-rate", "VRATE", ["VALIDATION"], ["ops"]),
        ("v-exec", "VEXEC", ["VALIDATION"], ["tech"]),
        ("v-trace", "VTRACE", ["VALIDATION"], ["tech"]),
        ("v-budget", "VBUDGET", ["VALIDATION"], ["ops"]),
        ("v-cancel", "VCANCEL", ["VALIDATION"], ["ops"]),
        ("t-pass", "TPASS", ["TUNING"], ["tune"]),
    ]
    for key, q, parts, tags in cases:
        added = await api_client.post(
            f"/api/v1/evaluation/datasets/{ds_id}/cases",
            headers=headers,
            json={
                "key": key,
                "input": {"question": q},
                "expected_behavior": "给出研究结论",
                "tags": tags,
                "scenarios": ["baseline"],
                "partitions": parts,
            },
        )
        assert added.status_code == 201, added.text
    v1 = await api_client.post(f"/api/v1/evaluation/datasets/{ds_id}/versions", headers=headers)
    assert v1.status_code == 201, v1.text
    return ds_id, v1.json()["id"]


async def _base_assets(api_client, admin_headers) -> dict:
    model_a = await create_model(api_client, admin_headers)
    model_b = await create_model(api_client, admin_headers)
    pv = await _make_prompt(api_client, admin_headers)
    agent = await create_agent(api_client, admin_headers)
    av = await create_agent_version(
        api_client, admin_headers, agent["id"], model_id=model_a["id"], prompt_version_id=pv
    )
    return {"model_a": model_a["id"], "model_b": model_b["id"], "av_id": av["id"]}


async def _create_bound_run(api_client, headers, base: dict, ds_vid: str, sv_id: str) -> uuid.UUID:
    created = await api_client.post(
        "/api/v1/evaluation/runs",
        headers=headers,
        json={
            "dataset_version_id": ds_vid,
            "scorer_version_id": sv_id,
            "candidates": [
                {
                    "key": "cand-a",
                    "label": "模型 A",
                    "base_agent_version_id": base["av_id"],
                    "overrides": {"model_id": base["model_a"]},
                },
                {
                    "key": "cand-b",
                    "label": "模型 B",
                    "base_agent_version_id": base["av_id"],
                    "overrides": {"model_id": base["model_b"]},
                },
            ],
        },
    )
    assert created.status_code == 201, created.text
    return uuid.UUID(created.json()["id"])


async def _drive_with_outcomes(
    api_client,
    admin_headers,
    run_id: uuid.UUID,
    outcomes: dict[tuple[str, str], str],
    trace_missing_key: tuple[str, str] | None = None,
) -> None:
    coord = CoordinatorService(owner_id=f"coord-rep-{str(run_id)[-4:]}")
    await coord.dispatch_step()
    now = datetime.now(UTC)
    async with session_scope() as session:
        cands = {
            c.id: c for c in (await session.scalars(select(Candidate).where(Candidate.run_id == run_id)))
        }
        units = list(await session.scalars(select(Unit).where(Unit.run_id == run_id)))
        trace_unit_id = next(
            (
                u.id
                for u in units
                if trace_missing_key is not None
                and (cands[u.candidate_id].key, u.case_key) == trace_missing_key
            ),
            None,
        )
        for u in units:
            if u.status != UnitStatus.EXECUTING or u.execution_run_id is None:
                continue
            cand = cands[u.candidate_id]
            action = outcomes.get((cand.key, u.case_key), "pass")
            ex = await session.get(ExecutionRun, u.execution_run_id)
            assert ex is not None
            model_id = uuid.UUID(
                str(
                    (ex.preview_snapshot or {}).get("model", {}).get("model_id")
                    or cand.snapshot["model"]["model_id"]
                )
            )
            ex.finished_at = now
            ex.started_at = ex.started_at or now
            # 默认每个执行写 1 条 LLM 调用（20+10 Token，120ms），限流再加 1 条限流拒绝
            session.add(
                LLMCall(
                    id=uuid.uuid4(),
                    run_id=ex.id,
                    trace_id=ex.trace_id,
                    span_id=uuid.uuid4().hex[:16],
                    model_id=model_id,
                    model_name="mock-model",
                    input_tokens=20,
                    output_tokens=10,
                    latency_ms=120,
                    status=CallStatus.SUCCESS,
                    request_summary={},
                    response_summary={},
                    started_at=now,
                    ended_at=now,
                )
            )
            if action in ("pass", "fail"):
                ex.status = RunStatus.SUCCESS
                ex.error = None
                await ExecutionEventRepository().append(
                    session,
                    run_id=ex.id,
                    type="run.completed",
                    payload={"output": "结论明确" if action == "pass" else "无关键词"},
                )
                # 除指定轨迹缺失单元外，补齐工具入参轨迹供 tool_input 评分提取
                if u.id != trace_unit_id:
                    session.add(
                        ToolCall(
                            id=uuid.uuid4(),
                            run_id=ex.id,
                            trace_id=ex.trace_id,
                            span_id=uuid.uuid4().hex[:16],
                            tool_code="submit_report",
                            tool_version_id=uuid.uuid4(),
                            request_digest="a" * 64,
                            response_digest="b" * 64,
                            request_summary={},
                            response_summary={},
                            request_body={"conclusion": "结论明确" if action == "pass" else "无关键词"},
                            response_body={"ok": True},
                            latency_ms=10,
                            status=CallStatus.SUCCESS,
                            started_at=now,
                            ended_at=now,
                        )
                    )
            elif action == "rate_limited":
                ex.status = RunStatus.FAILED
                ex.error = {"code": "MODEL_RATE_LIMITED", "message": "429 too many requests"}
                session.add(
                    LLMCall(
                        id=uuid.uuid4(),
                        run_id=ex.id,
                        trace_id=ex.trace_id,
                        span_id=uuid.uuid4().hex[:16],
                        model_id=model_id,
                        model_name="mock-model",
                        input_tokens=5,
                        output_tokens=0,
                        latency_ms=20,
                        status=CallStatus.FAILED,
                        error_code="MODEL_RATE_LIMITED",
                        request_summary={},
                        response_summary={},
                        started_at=now,
                        ended_at=now,
                    )
                )
            elif action == "exec_error":
                ex.status = RunStatus.FAILED
                ex.error = {"code": "UPSTREAM_DOWN", "message": "upstream unavailable"}
    await coord.run_once()


async def test_report_metrics_denominator_groups_and_non_terminal_snapshot(api_client, admin_headers):
    base = await _base_assets(api_client, admin_headers)
    _, sv_id = await _make_report_scorer(api_client, admin_headers)
    _, ds_vid = await _make_report_dataset(api_client, admin_headers)

    # 非终态报告默认 ready=false 并返回实时进度
    pending_run = await _create_bound_run(api_client, admin_headers, base, ds_vid, sv_id)
    pre = await api_client.get(f"/api/v1/evaluation/runs/{pending_run}/report", headers=admin_headers)
    assert pre.status_code == 200 and pre.json()["ready"] is False
    assert pre.json()["snapshot"] is True and pre.json()["progress"]["pending"] == 16
    pre_snap = (
        await api_client.get(
            f"/api/v1/evaluation/runs/{pending_run}/report", headers=admin_headers, params={"snapshot": 1}
        )
    ).json()
    assert pre_snap["snapshot"] is True

    run_id = await _create_bound_run(api_client, admin_headers, base, ds_vid, sv_id)
    outcomes = {
        ("cand-a", "v-fail"): "fail",
        ("cand-b", "v-rate"): "rate_limited",
        ("cand-a", "v-exec"): "exec_error",
        ("cand-a", "t-pass"): "fail",
    }
    # 预算跳过与取消单元在派发前预置状态，协调器不会为其派发执行或生成评分
    async with session_scope() as session:
        units = list(await session.scalars(select(Unit).where(Unit.run_id == run_id)))
        cands = {
            c.id: c.key for c in (await session.scalars(select(Candidate).where(Candidate.run_id == run_id)))
        }
        for u in units:
            ck = (cands[u.candidate_id], u.case_key)
            if ck == ("cand-a", "v-budget"):
                u.status = UnitStatus.SKIPPED_BUDGET
                u.failure_category = "BUDGET_EXCEEDED"
                u.execution_outcome = None
            elif ck == ("cand-a", "v-cancel"):
                u.status = UnitStatus.CANCELLED
                u.failure_category = "CANCELLED"
                u.execution_outcome = "CANCELLED"

    # cand-a 的 v-trace 不写工具入参轨迹，评分流程自然产出 TRACE_MISSING（不 UPDATE/DELETE 评分事实表）
    await _drive_with_outcomes(
        api_client,
        admin_headers,
        run_id,
        outcomes,
        trace_missing_key=("cand-a", "v-trace"),
    )

    report = (await api_client.get(f"/api/v1/evaluation/runs/{run_id}/report", headers=admin_headers)).json()
    assert report["ready"] is True and report["snapshot"] is False
    assert report["dataset_version_id"] == ds_vid and report["scorer_version_id"] == sv_id
    assert report["source_run_id"] is None and report["reuse_source"] == "original"
    assert report["scorer_type"] == "RULE"

    va = report["validation"]
    assert va["passed"] + va["failed_verdict"] == va["valid_count"]
    # A: v-pass pass, v-fail fail, v-rate pass, v-exec error, v-trace missing, v-budget skip, v-cancel cancel
    # B: v-pass/v-fail/v-exec/v-trace/v-budget/v-cancel 6 个通过, v-rate limited
    assert va["passed"] == 8 and va["failed_verdict"] == 1 and va["valid_count"] == 9
    assert va["pass_rate"] == round(8 / 9, 6)
    assert va["rate_limited"] == 1 and va["execution_error"] == 1 and va["trace_missing"] == 1
    assert va["budget_exceeded"] == 1 and va["cancelled"] == 1
    assert va["in_progress"] == 0
    # 均分只算 VALID：A 有效分 100,60,100；B 有效分 6 个 100
    expected_avg = round((260 + 600) / 9, 4)
    assert abs(va["avg_score"] - expected_avg) < 1e-6

    # 调参集单列且不计入验收集
    tune = report["tuning"]
    assert tune["total_units"] == 2 and tune["passed"] == 1 and tune["failed_verdict"] == 1
    assert tune["pass_rate"] == 0.5 and tune["avg_score"] == 80.0
    assert report["overall"]["total_units"] == 16

    by_cand = {g["candidate_key"]: g for g in report["by_candidate"]}
    ca, cb = by_cand["cand-a"]["validation"], by_cand["cand-b"]["validation"]
    assert ca["valid_count"] == 3 and ca["pass_rate"] == round(2 / 3, 6)
    assert cb["valid_count"] == 6 and cb["pass_rate"] == 1.0 and cb["rate_limited"] == 1

    by_tag = {g["tag"]: g for g in report["by_tag"]}
    assert "分母" in report["tag_note"] and "分母" in by_tag["core"]["note"]
    # core 标签：v-pass×2 + v-fail×2 = 4 单元，与 tech 标签分母重叠
    assert by_tag["core"]["validation"]["total_units"] == 4
    assert by_tag["core"]["validation"]["valid_count"] == 4
    assert by_tag["ops"]["validation"]["total_units"] == 8
    assert sum(g["overall"]["total_units"] for g in report["by_tag"]) > report["overall"]["total_units"]

    # 失败下钻含未通过与缺失/预算样例，TRACE_MISSING 保留执行 ID 与原因
    fkeys = {(f["candidate_key"], f["case_key"]): f for f in report["failures"]}
    assert ("cand-a", "v-fail") in fkeys and ("cand-a", "v-budget") not in {
        (k, c) for (k, c) in fkeys if k != "cand-a" and c == "v-budget"
    }
    trace_item = fkeys[("cand-a", "v-trace")]
    assert trace_item["verdict_status"] == "TRACE_MISSING"
    assert trace_item["execution_run_id"] is not None and trace_item["trace_id"]
    assert "submit_report" in trace_item["reason"]
    assert trace_item["output_source"]["type"] == "tool_input" and trace_item["evidence"] == []
    assert fkeys[("cand-a", "v-budget")]["failure_category"] == "BUDGET_EXCEEDED"
    assert fkeys[("cand-a", "v-budget")]["reason"]

    # 无 evaluation:read 用户读取报告 403
    member_headers = await _member_headers(api_client, admin_headers)
    denied = await api_client.get(f"/api/v1/evaluation/runs/{run_id}/report", headers=member_headers)
    assert denied.status_code == 403


async def test_report_cost_tokens_latency_and_rerun_traceability(api_client, admin_headers):
    base = await _base_assets(api_client, admin_headers)
    _, sv_id = await _make_report_scorer(api_client, admin_headers)
    _, ds_vid = await _make_report_dataset(api_client, admin_headers)
    run_id = await _create_bound_run(api_client, admin_headers, base, ds_vid, sv_id)
    await _drive_with_outcomes(api_client, admin_headers, run_id, {("cand-b", "v-rate"): "rate_limited"})

    r1 = await api_client.get(f"/api/v1/evaluation/runs/{run_id}/report", headers=admin_headers)
    r2 = await api_client.get(f"/api/v1/evaluation/runs/{run_id}/report", headers=admin_headers)
    assert r1.status_code == 200 and r1.json() == r2.json()

    # 与数据库去重汇总核对：每个执行 Run 只计一次关联调用
    by_cand = {g["candidate_key"]: g for g in r1.json()["by_candidate"]}
    async with session_scope() as session:
        for key in ("cand-a", "cand-b"):
            expected = await session.execute(
                select(
                    func.count(LLMCall.id),
                    func.coalesce(func.sum(LLMCall.input_tokens), 0),
                    func.coalesce(func.sum(LLMCall.output_tokens), 0),
                )
                .select_from(LLMCall)
                .where(
                    LLMCall.run_id.in_(
                        select(Unit.execution_run_id)
                        .join(Candidate, Candidate.id == Unit.candidate_id)
                        .where(Unit.run_id == run_id, Candidate.key == key)
                    )
                )
            )
            cnt, in_tok, out_tok = expected.one()
            c = by_cand[key]["cost"]
            assert c["llm_call_count"] == int(cnt)
            assert c["input_tokens"] == int(in_tok) and c["output_tokens"] == int(out_tok)
            assert c["total_tokens"] == int(in_tok) + int(out_tok)
    assert by_cand["cand-b"]["cost"]["rate_limited_calls"] == 1
    assert by_cand["cand-a"]["cost"]["avg_latency_ms"] == 120.0
    assert by_cand["cand-a"]["cost"]["p50_latency_ms"] == 120.0

    # 复跑报告注明来源运行且沿用版本绑定
    coord = CoordinatorService(owner_id="coord-rep-rerun")
    rerun_resp = await api_client.post(f"/api/v1/evaluation/runs/{run_id}/rerun", headers=admin_headers)
    assert rerun_resp.status_code == 201
    rerun_id = uuid.UUID(rerun_resp.json()["id"])
    await coord.dispatch_step()
    await _complete_exec_runs_in_db(rerun_id)
    await coord.run_once()
    rr = (await api_client.get(f"/api/v1/evaluation/runs/{rerun_id}/report", headers=admin_headers)).json()
    assert rr["source_run_id"] == str(run_id) and rr["reuse_source"] == "rerun"
    assert rr["dataset_version_id"] == ds_vid and rr["scorer_version_id"] == sv_id


async def test_report_compare_same_run_cross_run_mismatch_and_permissions(api_client, admin_headers):
    base = await _base_assets(api_client, admin_headers)
    scorer_id, sv_id = await _make_report_scorer(api_client, admin_headers)
    ds_id, ds_vid = await _make_report_dataset(api_client, admin_headers)
    run1 = await _create_bound_run(api_client, admin_headers, base, ds_vid, sv_id)
    await _drive_with_outcomes(api_client, admin_headers, run1, {("cand-a", "v-fail"): "fail"})

    # 同运行内候选对比
    same = await api_client.post(
        "/api/v1/evaluation/reports/compare",
        headers=admin_headers,
        json={"run_ids": [str(run1)]},
    )
    assert same.status_code == 200 and same.json()["compatible"] is True
    groups = {g["group_key"]: g for g in same.json()["groups"]}
    assert set(groups) == {"cand-a", "cand-b"}
    uf_map = {u["case_key"]: u["group_key"] for u in same.json()["unique_failures"]}
    assert uf_map.get("v-fail") == "cand-a"

    # 跨运行对比（同绑定）
    run2 = await _create_bound_run(api_client, admin_headers, base, ds_vid, sv_id)
    await _drive_with_outcomes(api_client, admin_headers, run2, {("cand-b", "v-pass"): "fail"})
    cross = await api_client.post(
        "/api/v1/evaluation/reports/compare",
        headers=admin_headers,
        json={"run_ids": [str(run1), str(run2)]},
    )
    assert cross.status_code == 200 and cross.json()["compatible"] is True
    assert len(cross.json()["groups"]) == 2
    assert all("cost" in g and "validation" in g for g in cross.json()["groups"])
    assert cross.json()["unique_failures"]

    # 生成新数据集版本与新评分器版本
    added = await api_client.post(
        f"/api/v1/evaluation/datasets/{ds_id}/cases",
        headers=admin_headers,
        json={
            "key": "case-new",
            "input": {"question": "NEW"},
            "expected_behavior": "结论",
            "tags": ["new"],
            "scenarios": ["baseline"],
            "partitions": ["VALIDATION"],
        },
    )
    assert added.status_code == 201
    ds_v2 = await api_client.post(f"/api/v1/evaluation/datasets/{ds_id}/versions", headers=admin_headers)
    assert ds_v2.status_code == 201
    ds_vid2 = ds_v2.json()["id"]

    edit = await api_client.patch(
        f"/api/v1/evaluation/scorers/{scorer_id}",
        headers=admin_headers,
        json={"rules": {"checks": [{"type": "contains", "value": "完全不同的词"}]}},
    )
    assert edit.status_code == 200
    sv_v2_resp = await api_client.post(
        f"/api/v1/evaluation/scorers/{scorer_id}/versions", headers=admin_headers
    )
    sv_id2 = sv_v2_resp.json()["id"]

    run_ds_mismatch = await _create_bound_run(api_client, admin_headers, base, ds_vid2, sv_id)
    r_ds = await api_client.post(
        "/api/v1/evaluation/reports/compare",
        headers=admin_headers,
        json={"run_ids": [str(run1), str(run_ds_mismatch)]},
    )
    assert r_ds.status_code == 200 and r_ds.json()["compatible"] is False
    body_ds = r_ds.json()
    assert any(m["field"] == "dataset_version_id" for m in body_ds["mismatches"])
    assert body_ds["groups"] == [] and body_ds["unique_failures"] == []
    assert str(ds_vid) in str(body_ds["mismatches"]) and str(ds_vid2) in str(body_ds["mismatches"])
    assert "pass_rate" not in str(body_ds) and "diff" not in body_ds

    run_sv_mismatch = await _create_bound_run(api_client, admin_headers, base, ds_vid, sv_id2)
    r_sv = await api_client.post(
        "/api/v1/evaluation/reports/compare",
        headers=admin_headers,
        json={"run_ids": [str(run1), str(run_sv_mismatch)]},
    )
    assert r_sv.status_code == 200 and r_sv.json()["compatible"] is False
    assert any(m["field"] == "scorer_version_id" for m in r_sv.json()["mismatches"])
    assert r_sv.json()["groups"] == [] and "pass_rate" not in str(r_sv.json())

    # 权限守门：无 evaluation:read 对 compare 返回 403
    member_headers = await _member_headers(api_client, admin_headers)
    denied = await api_client.post(
        "/api/v1/evaluation/reports/compare",
        headers=member_headers,
        json={"run_ids": [str(run1), str(run2)]},
    )
    assert denied.status_code == 403
