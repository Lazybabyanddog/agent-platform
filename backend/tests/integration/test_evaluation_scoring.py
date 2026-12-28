"""规则校验门禁、评分正文来源与轨迹核对、评分器列表接口。"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import select

from agent_platform.contexts.evaluation.application.scoring_service import (
    build_scoring_result,
    ensure_supported_scorer_type,
    insert_scoring_result,
    resolve_scoring_input,
)
from agent_platform.contexts.evaluation.domain.enums import ScorerType, VerdictStatus
from agent_platform.contexts.evaluation.infrastructure.tables import (
    Attempt,
    Candidate,
    EvalRun,
    ScorerVersion,
    ScoringResult,
    Unit,
)
from agent_platform.contexts.execution.domain.enums import RunKind, RunStatus
from agent_platform.contexts.execution.infrastructure.repositories import (
    ExecutionEventRepository,
    RunRepository,
)
from agent_platform.contexts.insight.domain.enums import CallStatus
from agent_platform.contexts.insight.infrastructure.repositories import ToolCallRepository
from agent_platform.shared.db import session_scope
from agent_platform.shared.errors import ValidationFailedError
from tests.integration.test_authorization import _member_headers


def _scorer_payload(
    code: str, rules: dict, *, scorer_type: str = "RULE", model_id: str | None = None
) -> dict:
    return {
        "code": code,
        "name": "Scorer",
        "type": scorer_type,
        "rules": rules,
        "prompt_template": "按声明规则评分",
        "check_scope": ["output"],
        "model_id": model_id,
        "min_score": 60,
        "max_score": 100,
    }


async def test_rule_validation_gate_on_version_creation(org_env, api_client, admin_headers):
    # 草稿可保存含未知算子的配置（保留用户输入），生成不可变版本时被门禁拒绝
    created = await api_client.post(
        "/api/v1/evaluation/scorers",
        headers=admin_headers,
        json=_scorer_payload(
            f"bad-op-{uuid.uuid4().hex[:8]}", {"checks": [{"type": "eval_python", "value": "1"}]}
        ),
    )
    assert created.status_code == 201, created.text
    scorer_id = created.json()["id"]
    version = await api_client.post(f"/api/v1/evaluation/scorers/{scorer_id}/versions", headers=admin_headers)
    assert version.status_code == 422, version.text
    assert version.json()["error"]["code"] == "SCORER_INVALID"
    assert any(d.get("field") == "rules.checks[0].type" for d in version.json()["error"]["details"])
    versions = await api_client.get(f"/api/v1/evaluation/scorers/{scorer_id}/versions", headers=admin_headers)
    assert versions.json() == []

    # 编辑为未知顶层键同样不能生成版本
    edited = await api_client.patch(
        f"/api/v1/evaluation/scorers/{scorer_id}",
        headers=admin_headers,
        json={"rules": {"requried_sections": ["结论"]}},
    )
    assert edited.status_code == 200, edited.text
    v2 = await api_client.post(f"/api/v1/evaluation/scorers/{scorer_id}/versions", headers=admin_headers)
    assert v2.status_code == 422
    assert any(d.get("field") == "rules.requried_sections" for d in v2.json()["error"]["details"])

    # 改为合法通用 checks 后生成版本成功，无差异再次生成被拒
    ok_edit = await api_client.patch(
        f"/api/v1/evaluation/scorers/{scorer_id}",
        headers=admin_headers,
        json={"rules": {"checks": [{"type": "contains", "value": "ok"}]}},
    )
    assert ok_edit.status_code == 200
    v3 = await api_client.post(f"/api/v1/evaluation/scorers/{scorer_id}/versions", headers=admin_headers)
    assert v3.status_code == 201, v3.text
    unchanged = await api_client.post(
        f"/api/v1/evaluation/scorers/{scorer_id}/versions", headers=admin_headers
    )
    assert unchanged.status_code == 409
    assert unchanged.json()["error"]["code"] == "SCORER_UNCHANGED"

    # 星财富命名规则同样可通过版本生成门禁
    named = await api_client.post(
        "/api/v1/evaluation/scorers",
        headers=admin_headers,
        json=_scorer_payload(
            f"named-{uuid.uuid4().hex[:8]}",
            {
                "output_source": {
                    "type": "tool_input",
                    "tool_code": "research.save_report",
                    "field": "content",
                },
                "required_sections": ["行情表现"],
                "key_metrics": [{"ref_id": "MK-Q-001", "expected_value": "178.40"}],
                "min_tool_calls": 5,
                "pass_score": 80,
            },
        ),
    )
    assert named.status_code == 201, named.text
    nv = await api_client.post(
        f"/api/v1/evaluation/scorers/{named.json()['id']}/versions", headers=admin_headers
    )
    assert nv.status_code == 201, nv.text


async def _insert_fake_execution_with_tools(
    *,
    agent_id: uuid.UUID,
    caller_id: uuid.UUID,
    final_output: str,
    tools: list[dict],
    applied_skills: list[dict],
) -> uuid.UUID:
    async with session_scope() as session:
        run = await RunRepository().create(
            session,
            agent_id=agent_id,
            agent_release_id=None,
            agent_version_id=None,
            env="DEV",
            kind=RunKind.PREVIEW,
            config_hash="a" * 64,
            preview_snapshot={
                "prompt": {"messages": [], "variables": []},
                "model": {},
                "policy": {},
                "tools": [],
                "skills": [],
            },
            applied_skills=applied_skills or None,
            caller_type="USER",
            caller_id=caller_id,
            input={},
            status=RunStatus.SUCCESS,
            trace_id=str(uuid.uuid4()),
            started_at=datetime.now(UTC),
            finished_at=datetime.now(UTC),
        )
        await ExecutionEventRepository().append(
            session,
            run_id=run.id,
            type="run.completed",
            payload={"output": final_output, "usage": {"steps": 1, "tokens": 10}},
        )
        for i, spec in enumerate(tools):
            await ToolCallRepository().create(
                session,
                run_id=run.id,
                trace_id=run.trace_id,
                span_id=f"span-{i:02d}",
                parent_span_id=None,
                tool_id=None,
                tool_code=spec["tool_code"],
                tool_version_id=uuid.uuid4(),
                request_digest="x" * 64,
                response_digest="y" * 64,
                request_summary={},
                response_summary={},
                request_body=spec.get("request_body"),
                response_body=spec.get("response_body"),
                latency_ms=10,
                status=CallStatus.SUCCESS
                if spec.get("status", "SUCCESS") == "SUCCESS"
                else CallStatus.FAILED,
                error_code=None if spec.get("status", "SUCCESS") == "SUCCESS" else "TOOL_ERROR",
                error_message=None,
                started_at=datetime.now(UTC),
                ended_at=datetime.now(UTC),
            )
        return run.id


async def _make_scoring_context(session, *, run_id, rules):
    # 创建最小可关联的 DatasetVersion/ScorerVersion/EvalRun/Candidate/Unit/Attempt 链
    from agent_platform.contexts.evaluation.infrastructure.tables import (
        Case,
        CaseVersion,
        Dataset,
        DatasetVersion,
        Scorer,
    )

    dataset = Dataset(code=f"ds-{uuid.uuid4().hex[:8]}", name="ds", created_by=None)
    scorer = Scorer(
        code=f"sc-{uuid.uuid4().hex[:8]}",
        name="sc",
        type=ScorerType.RULE,
        rules=rules,
        prompt_template="p",
        check_scope=["output"],
        min_score=60,
        max_score=100,
    )
    session.add_all([dataset, scorer])
    await session.flush()
    dver = DatasetVersion(
        dataset_id=dataset.id,
        version_no=1,
        content_hash="h" * 64,
        case_count=1,
        tuning_count=0,
        validation_count=1,
        pending_count=0,
    )
    session.add(dver)
    await session.flush()
    case_row = Case(
        dataset_id=dataset.id,
        key="case-1",
        input={"q": "x"},
        expected_behavior="expect",
        tags=["t1"],
        scenarios=["s"],
        partitions=["VALIDATION"],
    )
    session.add(case_row)
    await session.flush()
    cver = CaseVersion(
        dataset_version_id=dver.id,
        case_id=case_row.id,
        key="case-1",
        content_hash="c" * 64,
        input={"q": "x"},
        expected_behavior="expect",
        tags=["t1"],
        scenarios=["s"],
        partitions=["VALIDATION"],
    )
    session.add(cver)
    sver = ScorerVersion(
        scorer_id=scorer.id,
        version_no=1,
        content_hash="s" * 64,
        type=ScorerType.RULE,
        rules=rules,
        prompt_template="p",
        check_scope=["output"],
        min_score=60,
        max_score=100,
    )
    session.add(sver)
    await session.flush()
    erun = EvalRun(dataset_version_id=dver.id, scorer_version_id=sver.id)
    session.add(erun)
    await session.flush()
    cand = Candidate(run_id=erun.id, key="c1", label="C1", snapshot={}, config_hash=run_id.hex[:64])
    session.add(cand)
    await session.flush()
    unit = Unit(
        run_id=erun.id,
        candidate_id=cand.id,
        case_version_id=cver.id,
        case_key="case-1",
        partitions=["VALIDATION"],
        tags=["t1"],
        input_values={},
    )
    session.add(unit)
    await session.flush()
    att = Attempt(unit_id=unit.id, attempt_no=1, execution_run_id=run_id, status="SUCCESS")
    session.add(att)
    await session.flush()
    return unit, att, sver


async def test_output_source_extraction_trace_checks_and_idempotent_write(org_env, api_client, admin_headers):
    agent_id = uuid.uuid4()
    full_report = "### 结论\n估值合理，详见附录。"
    exec_run_id = await _insert_fake_execution_with_tools(
        agent_id=agent_id,
        caller_id=org_env.user_id,
        final_output="已完成分析，报告已保存（仅为摘要）。",
        tools=[
            {
                "tool_code": "research.save_report",
                "status": "SUCCESS",
                "request_body": {"content": full_report},
                "response_body": {"content": {"ok": True}},
            },
            {"tool_code": "research.quote", "status": "FAILED", "request_body": {}, "response_body": {}},
        ],
        applied_skills=[{"skill_code": "research.risk", "version_no": 1}],
    )

    rules = {
        "output_source": {"type": "tool_input", "tool_code": "research.save_report", "field": "content"},
        "checks": [{"type": "contains", "value": "估值合理"}],
        "min_tool_calls": 2,
        "required_skill_codes": ["research.risk"],
    }
    async with session_scope() as session:
        unit, att, sver = await _make_scoring_context(session, run_id=exec_run_id, rules=rules)
        inp = await resolve_scoring_input(session, execution_run_id=exec_run_id, rules=rules)
        assert inp.text == full_report
        assert inp.missing_reason is None
        assert inp.trace is not None
        assert inp.trace["success_tool_call_count"] == 1  # 失败工具不计入成功调用数
        result = build_scoring_result(unit=unit, attempt_id=att.id, scorer_version=sver, scoring_input=inp)
        assert result.verdict_status == VerdictStatus.VALID
        assert result.passed is False  # min_tool_calls=2 未满足
        assert result.score is not None
        await insert_scoring_result(session, result)
        unit_id, attempt_id = unit.id, att.id

    # 重复写入同一 attempt 被幂等忽略，不重复产生行
    async with session_scope() as session:
        existing_result = await session.scalar(
            select(ScoringResult).where(ScoringResult.attempt_id == attempt_id)
        )
        assert existing_result is not None
        await insert_scoring_result(session, existing_result)
        assert (
            len(
                (
                    await session.scalars(select(ScoringResult).where(ScoringResult.attempt_id == attempt_id))
                ).all()
            )
            == 1
        )

    # 正文来源字段不存在 -> TRACE_MISSING，不给零分也不回落误报
    missing_rules = {
        "output_source": {
            "type": "tool_input",
            "tool_code": "research.save_report",
            "field": "not_exist_field",
        },
        "checks": [{"type": "contains", "value": "估值合理"}],
    }
    async with session_scope() as session:
        unit2 = await session.get(Unit, unit_id)
        real_sv = ScorerVersion(
            id=uuid.uuid4(),
            scorer_id=uuid.uuid4(),
            version_no=1,
            content_hash="m" * 64,
            type=ScorerType.RULE,
            rules=missing_rules,
            prompt_template="p",
            check_scope=["output"],
            min_score=60,
            max_score=100,
        )
        inp2 = await resolve_scoring_input(session, execution_run_id=exec_run_id, rules=missing_rules)
        assert inp2.text is None and inp2.missing_reason is not None
        missing_res = build_scoring_result(
            unit=unit2, attempt_id=attempt_id, scorer_version=real_sv, scoring_input=inp2
        )
        assert missing_res.verdict_status == VerdictStatus.TRACE_MISSING
        assert missing_res.score is None and missing_res.passed is None


async def test_scorer_list_and_non_rule_type_guard(org_env, api_client, admin_headers):
    # 建一个 LLM_JUDGE 评分器版本用于类型守卫测试
    from tests.integration.agent_helpers import create_model

    model = await create_model(api_client, admin_headers)
    judge = await api_client.post(
        "/api/v1/evaluation/scorers",
        headers=admin_headers,
        json=_scorer_payload(
            f"judge-{uuid.uuid4().hex[:8]}",
            {},
            scorer_type="LLM_JUDGE",
            model_id=model["id"],
        ),
    )
    assert judge.status_code == 201, judge.text
    jv = await api_client.post(
        f"/api/v1/evaluation/scorers/{judge.json()['id']}/versions", headers=admin_headers
    )
    assert jv.status_code == 201, jv.text

    listed = await api_client.get("/api/v1/evaluation/scorers", headers=admin_headers)
    assert listed.status_code == 200
    found = [item for item in listed.json() if item["id"] == judge.json()["id"]]
    assert found and found[0]["latest_version_no"] == 1

    # 无权限用户列表被拒
    member_headers = await _member_headers(api_client, admin_headers)
    assert (await api_client.get("/api/v1/evaluation/scorers", headers=member_headers)).status_code == 403

    # 非 RULE 类型检查辅助明确抛错
    async with session_scope() as session:
        sv = await session.scalar(
            select(ScorerVersion).where(ScorerVersion.scorer_id == uuid.UUID(judge.json()["id"]))
        )
        with pytest.raises(ValidationFailedError) as exc_info:
            ensure_supported_scorer_type(sv)
        assert exc_info.value.code == "EVALUATION_SCORER_TYPE_UNSUPPORTED"
