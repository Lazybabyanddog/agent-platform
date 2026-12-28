"""离线评估复跑：终态约束、沿用原冻结绑定、唯一入参重生成、来源标识与审计。"""

from __future__ import annotations

import uuid

from sqlalchemy import select

from agent_platform.contexts.evaluation.application.coordinator_service import CoordinatorService
from agent_platform.contexts.evaluation.infrastructure.tables import DatasetVersion, ScorerVersion
from agent_platform.contexts.platform.domain.enums import AuditResult
from agent_platform.contexts.platform.infrastructure.tables import AuditLog
from agent_platform.shared.db import session_scope
from tests.integration.test_authorization import _member_headers
from tests.integration.test_evaluation_coordinator import (
    _complete_exec_runs_in_db,
    _setup_eval_run,
)


async def test_rerun_reuses_original_bindings_after_new_versions_and_records_source(
    api_client, admin_headers
):
    run_id = await _setup_eval_run(api_client, admin_headers, [{"question": "NVDA"}, {"question": "TSM"}])
    detail0 = (await api_client.get(f"/api/v1/evaluation/runs/{run_id}", headers=admin_headers)).json()
    ds_vid = detail0["dataset_version_id"]
    sv_id = detail0["scorer_version_id"]

    coord = CoordinatorService(owner_id="coord-rerun-src")
    await coord.run_once()  # 执行仍 PENDING（外部无执行）保持未终态，用于先测非终态拒绝
    not_term = await api_client.post(f"/api/v1/evaluation/runs/{run_id}/rerun", headers=admin_headers)
    assert not_term.status_code == 409
    assert not_term.json()["error"]["code"] == "EVALUATION_RUN_NOT_TERMINAL"

    await _complete_exec_runs_in_db(run_id)
    await coord.run_once()
    done = (await api_client.get(f"/api/v1/evaluation/runs/{run_id}", headers=admin_headers)).json()
    assert done["status"] == "SUCCESS" and done["can_rerun"] is True and done["can_cancel"] is False
    src_finished_at = done["finished_at"]

    # 运行结束后生成新的数据集版本与新的评分器版本
    async with session_scope() as session:
        ds_row = await session.get(DatasetVersion, uuid.UUID(ds_vid))
        sv_row = await session.get(ScorerVersion, uuid.UUID(sv_id))
        assert ds_row is not None and sv_row is not None
        ds_id, scorer_id = ds_row.dataset_id, sv_row.scorer_id

    add_case = await api_client.post(
        f"/api/v1/evaluation/datasets/{ds_id}/cases",
        headers=admin_headers,
        json={
            "key": "case-extra",
            "input": {"question": "BABA"},
            "expected_behavior": "给出研究结论",
            "tags": ["research"],
            "scenarios": ["baseline"],
            "partitions": ["VALIDATION"],
        },
    )
    assert add_case.status_code == 201, add_case.text
    ds_v2 = await api_client.post(f"/api/v1/evaluation/datasets/{ds_id}/versions", headers=admin_headers)
    assert ds_v2.status_code == 201 and ds_v2.json()["id"] != ds_vid

    edit_scorer = await api_client.patch(
        f"/api/v1/evaluation/scorers/{scorer_id}",
        headers=admin_headers,
        json={"rules": {"checks": [{"type": "contains", "value": "新规则词"}]}},
    )
    assert edit_scorer.status_code == 200, edit_scorer.text
    sv_v2 = await api_client.post(f"/api/v1/evaluation/scorers/{scorer_id}/versions", headers=admin_headers)
    assert sv_v2.status_code == 201 and sv_v2.json()["id"] != sv_id

    rerun = await api_client.post(f"/api/v1/evaluation/runs/{run_id}/rerun", headers=admin_headers)
    assert rerun.status_code == 201, rerun.text
    rbody = rerun.json()
    new_run_id = rbody["id"]
    assert new_run_id != str(run_id)
    assert rbody["source_run_id"] == str(run_id)
    assert rbody["dataset_version_id"] == ds_vid and rbody["scorer_version_id"] == sv_id
    assert rbody["status"] == "PENDING" and rbody["can_cancel"] is True and rbody["can_rerun"] is False
    assert rbody["diff_dimensions"] == done["diff_dimensions"]
    assert [c["config_hash"] for c in rbody["candidates"]] == [c["config_hash"] for c in done["candidates"]]

    # 列表接口同样返回来源标识
    listed = (await api_client.get("/api/v1/evaluation/runs", headers=admin_headers)).json()
    listed_item = next(item for item in listed if item["id"] == new_run_id)
    assert listed_item["source_run_id"] == str(run_id)

    # 复跑为每个新单元重新生成唯一 report_key，与来源运行的注入值不重复
    src_units = (
        await api_client.get(f"/api/v1/evaluation/runs/{run_id}/units", headers=admin_headers)
    ).json()
    new_units = (
        await api_client.get(f"/api/v1/evaluation/runs/{new_run_id}/units", headers=admin_headers)
    ).json()
    src_keys = {u["input_values"].get("report_key") for u in src_units}
    new_keys = {u["input_values"].get("report_key") for u in new_units}
    assert len(src_keys) == 4 and len(new_keys) == 4 and src_keys.isdisjoint(new_keys)

    # 复跑批次也可独立跑至终态，且不修改来源运行
    assert (await coord.dispatch_step())["dispatched"] == 4
    await _complete_exec_runs_in_db(uuid.UUID(new_run_id))
    await coord.run_once()
    rerun_done = (await api_client.get(f"/api/v1/evaluation/runs/{new_run_id}", headers=admin_headers)).json()
    assert rerun_done["status"] == "SUCCESS" and rerun_done["source_run_id"] == str(run_id)
    src_after = (await api_client.get(f"/api/v1/evaluation/runs/{run_id}", headers=admin_headers)).json()
    assert src_after["status"] == "SUCCESS" and src_after["finished_at"] == src_finished_at

    # 审计包含复跑成功（带 source_run_id）与早期非终态失败
    async with session_scope() as session:
        logs = list(await session.scalars(select(AuditLog).where(AuditLog.action == "evaluation.run.rerun")))
    success_logs = [
        log for log in logs if log.resource_id == uuid.UUID(new_run_id) and log.result == AuditResult.SUCCESS
    ]
    failure_logs = [log for log in logs if log.resource_id == run_id and log.result == AuditResult.FAILURE]
    assert len(success_logs) == 1 and success_logs[0].detail["source_run_id"] == str(run_id)
    assert any(log.detail.get("error") == "EVALUATION_RUN_NOT_TERMINAL" for log in failure_logs)


async def test_rerun_permission_denied_for_non_manager_and_unknown_404(api_client, admin_headers):
    run_id = await _setup_eval_run(api_client, admin_headers, [{"question": "NVDA"}])
    # 强制置为终态使权限校验而非终态校验成为拦截点
    async with session_scope() as session:
        from agent_platform.contexts.evaluation.domain.enums import EvalRunStatus
        from agent_platform.contexts.evaluation.infrastructure.tables import EvalRun

        row = await session.get(EvalRun, run_id)
        assert row is not None
        row.status = EvalRunStatus.SUCCESS

    member_headers = await _member_headers(api_client, admin_headers)
    refused = await api_client.post(f"/api/v1/evaluation/runs/{run_id}/rerun", headers=member_headers)
    assert refused.status_code == 403

    missing = await api_client.post(f"/api/v1/evaluation/runs/{uuid.uuid4()}/rerun", headers=admin_headers)
    assert missing.status_code == 404
