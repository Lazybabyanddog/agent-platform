"""离线评估运行受理：候选快照冻结、差异维度、入参合并校验、权限与非 RULE 拒绝。"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import func, select

from agent_platform.contexts.agent.infrastructure.tables import AgentVersion
from agent_platform.contexts.evaluation.infrastructure.tables import EvalRun
from agent_platform.contexts.platform.domain.enums import AuditResult
from agent_platform.contexts.platform.infrastructure.repositories import AuthorizationRepository
from agent_platform.contexts.platform.infrastructure.tables import (
    AuditLog,
    Permission,
    Role,
    RolePermission,
)
from agent_platform.shared.db import session_scope
from tests.integration.agent_helpers import create_agent, create_agent_version, create_model
from tests.integration.test_authorization import _member_headers


async def _make_prompt(
    api_client,
    headers: dict[str, str],
    *,
    content: str = "研究 {{ question }}，报告键 {{ report_key }}",
    variables: list[dict[str, Any]] | None = None,
) -> str:
    payload = {
        "code": f"eval-run-prompt-{uuid.uuid4().hex[:8]}",
        "name": "Eval Run Prompt",
        "messages": [{"role": "user", "content": content}],
        "variables": (
            variables
            if variables is not None
            else [
                {"name": "question", "type": "string", "required": True},
                {"name": "report_key", "type": "string", "required": False, "default": "demo-key"},
            ]
        ),
    }
    created = await api_client.post("/api/v1/prompts", headers=headers, json=payload)
    assert created.status_code == 201, created.text
    prompt_id = created.json()["id"]
    versions = await api_client.get(f"/api/v1/prompts/{prompt_id}/versions", headers=headers)
    assert versions.status_code == 200, versions.text
    return versions.json()[0]["id"]


async def _make_dataset_version(api_client, headers: dict[str, str], cases: list[dict]) -> str:
    ds = await api_client.post(
        "/api/v1/evaluation/datasets",
        headers=headers,
        json={"code": f"ds-{uuid.uuid4().hex[:8]}", "name": "Eval DS"},
    )
    assert ds.status_code == 201, ds.text
    for index, case in enumerate(cases, start=1):
        added = await api_client.post(
            f"/api/v1/evaluation/datasets/{ds.json()['id']}/cases",
            headers=headers,
            json={
                "key": case.get("key", f"case-{index}"),
                "input": case.get("input", {"question": "NVDA"}),
                "expected_behavior": "给出研究结论",
                "tags": ["research"],
                "scenarios": ["baseline"],
                "partitions": ["VALIDATION"],
            },
        )
        assert added.status_code == 201, added.text
    version = await api_client.post(
        f"/api/v1/evaluation/datasets/{ds.json()['id']}/versions", headers=headers
    )
    assert version.status_code == 201, version.text
    return version.json()["id"]


async def _make_rule_scorer_version(api_client, headers: dict[str, str]) -> str:
    scorer = await api_client.post(
        "/api/v1/evaluation/scorers",
        headers=headers,
        json={
            "code": f"rule-{uuid.uuid4().hex[:8]}",
            "name": "Rule Scorer",
            "type": "RULE",
            "rules": {"checks": [{"type": "contains", "value": "结论"}]},
            "prompt_template": "按规则评分",
            "check_scope": ["output"],
            "min_score": 60,
            "max_score": 100,
        },
    )
    assert scorer.status_code == 201, scorer.text
    version = await api_client.post(
        f"/api/v1/evaluation/scorers/{scorer.json()['id']}/versions", headers=headers
    )
    assert version.status_code == 201, version.text
    return version.json()["id"]


async def _base_setup(api_client, headers: dict[str, str]) -> dict[str, Any]:
    model_a = await create_model(api_client, headers)
    model_b = await create_model(api_client, headers)
    pv1 = await _make_prompt(api_client, headers)
    agent = await create_agent(api_client, headers)
    av1 = await create_agent_version(
        api_client,
        headers,
        agent["id"],
        model_id=model_a["id"],
        prompt_version_id=pv1,
    )
    dataset_version_id = await _make_dataset_version(
        api_client, headers, [{"input": {"question": "NVDA"}}, {"input": {"question": "TSM"}}]
    )
    scorer_version_id = await _make_rule_scorer_version(api_client, headers)
    return {
        "model_a": model_a,
        "model_b": model_b,
        "pv1": pv1,
        "agent": agent,
        "av1": av1,
        "dataset_version_id": dataset_version_id,
        "scorer_version_id": scorer_version_id,
    }


async def _start_audit_rows(run_id: uuid.UUID | None = None, result: AuditResult | None = None):
    async with session_scope() as session:
        stmt = select(AuditLog).where(AuditLog.action == "evaluation.run.started")
        if run_id is not None:
            stmt = stmt.where(AuditLog.resource_id == run_id)
        if result is not None:
            stmt = stmt.where(AuditLog.result == result)
        return list((await session.scalars(stmt)).all())


async def _eval_run_count() -> int:
    async with session_scope() as session:
        return int(await session.scalar(select(func.count()).select_from(EvalRun)) or 0)


async def test_model_ab_diff_merge_unique_and_queries(api_client, admin_headers) -> None:
    ctx = await _base_setup(api_client, admin_headers)
    base_av_id = ctx["av1"]["id"]
    before_av_count = await _eval_run_count()
    async with session_scope() as session:
        agent_versions_before = int(await session.scalar(select(func.count()).select_from(AgentVersion)) or 0)

    payload = {
        "dataset_version_id": ctx["dataset_version_id"],
        "scorer_version_id": ctx["scorer_version_id"],
        "allow_multi_diff": False,
        "input_overrides": {"question": "run-default"},
        "candidates": [
            {
                "key": "model-a",
                "base_agent_version_id": base_av_id,
                "overrides": {"model_id": ctx["model_a"]["id"]},
            },
            {
                "key": "model-b",
                "base_agent_version_id": base_av_id,
                "overrides": {
                    "model_id": ctx["model_b"]["id"],
                    "input": {"question": "cand-b-q"},
                },
            },
        ],
    }
    created = await api_client.post("/api/v1/evaluation/runs", headers=admin_headers, json=payload)
    assert created.status_code == 201, created.text
    run = created.json()
    run_id = run["id"]
    assert run["status"] == "PENDING"
    assert run["diff_dimensions"] == ["model"]
    assert run["diff_detail"] == ["model"]
    assert run["progress"]["total"] == 4 and run["progress"]["pending"] == 4
    assert len(run["candidates"]) == 2
    cand_by_key = {c["key"]: c for c in run["candidates"]}
    assert cand_by_key["model-a"]["model_id"] == ctx["model_a"]["id"]
    assert cand_by_key["model-b"]["model_id"] == ctx["model_b"]["id"]
    assert cand_by_key["model-a"]["config_hash"] != cand_by_key["model-b"]["config_hash"]

    # 基准覆盖组装不得新建 AgentVersion 行
    async with session_scope() as session:
        agent_versions_after = int(await session.scalar(select(func.count()).select_from(AgentVersion)) or 0)
    assert agent_versions_after == agent_versions_before

    units_resp = await api_client.get(f"/api/v1/evaluation/runs/{run_id}/units", headers=admin_headers)
    assert units_resp.status_code == 200, units_resp.text
    units = units_resp.json()
    assert len(units) == 4
    report_keys = [u["input_values"]["report_key"] for u in units]
    assert all(isinstance(k, str) and k.startswith("eval-") for k in report_keys)
    assert len(set(report_keys)) == 4  # 各单元 report_key 互不相同
    for unit in units:
        if unit["candidate_key"] == "model-a":
            assert unit["input_values"]["question"] == "run-default"
        else:
            # 候选公共入参覆盖优先级高于运行级覆盖与用例输入
            assert unit["input_values"]["question"] == "cand-b-q"
        assert unit["expected_behavior"] == "给出研究结论"

    # 按候选过滤 + 详情/列表读取
    filtered = await api_client.get(
        f"/api/v1/evaluation/runs/{run_id}/units",
        headers=admin_headers,
        params={"candidate_id": cand_by_key["model-b"]["id"], "case_key": "case-1"},
    )
    assert filtered.status_code == 200 and len(filtered.json()) == 1
    detail = await api_client.get(f"/api/v1/evaluation/runs/{run_id}", headers=admin_headers)
    assert detail.status_code == 200 and detail.json()["progress"]["total"] == 4
    listed = await api_client.get("/api/v1/evaluation/runs", headers=admin_headers)
    assert listed.status_code == 200 and any(item["id"] == run_id for item in listed.json())

    started_success = await _start_audit_rows(run_id=uuid.UUID(run_id), result=AuditResult.SUCCESS)
    assert len(started_success) == 1
    assert "cand-b-q" not in str(started_success[0].detail)
    assert before_av_count == 0  # 起始库内无其它离线运行残留


async def test_agent_version_diff_and_multi_diff_rules(api_client, admin_headers) -> None:
    ctx = await _base_setup(api_client, admin_headers)
    model_b = ctx["model_b"]
    pv2 = await _make_prompt(
        api_client, admin_headers, content="请用另一套口径研究 {{ question }}（{{ report_key }}）"
    )
    av2 = await create_agent_version(
        api_client,
        admin_headers,
        ctx["agent"]["id"],
        model_id=model_b["id"],
        prompt_version_id=pv2,
    )

    # 两个显式不同 AgentVersion 快照 -> agent_version
    vdiff = await api_client.post(
        "/api/v1/evaluation/runs",
        headers=admin_headers,
        json={
            "dataset_version_id": ctx["dataset_version_id"],
            "scorer_version_id": ctx["scorer_version_id"],
            "candidates": [
                {"key": "v1", "agent_version_id": ctx["av1"]["id"]},
                {"key": "v2", "agent_version_id": av2["id"]},
            ],
        },
    )
    assert vdiff.status_code == 201, vdiff.text
    assert vdiff.json()["diff_dimensions"] == ["agent_version"]
    assert set(vdiff.json()["diff_detail"]) >= {"model", "prompt"}

    # 同一基准同时覆盖模型 + Prompt：未声明多维拒绝（422 带维度清单），声明后放行
    multi_body = {
        "dataset_version_id": ctx["dataset_version_id"],
        "scorer_version_id": ctx["scorer_version_id"],
        "allow_multi_diff": False,
        "candidates": [
            {
                "key": "m1",
                "base_agent_version_id": ctx["av1"]["id"],
                "overrides": {"model_id": ctx["model_a"]["id"], "prompt_version_id": pv2},
            },
            {
                "key": "m2",
                "base_agent_version_id": ctx["av1"]["id"],
                "overrides": {"model_id": model_b["id"], "prompt_version_id": ctx["pv1"]},
            },
        ],
    }
    rejected = await api_client.post("/api/v1/evaluation/runs", headers=admin_headers, json=multi_body)
    assert rejected.status_code == 422, rejected.text
    err = rejected.json()["error"]
    assert err["code"] == "EVALUATION_DIFF_INVALID"
    assert err["details"][0]["diff_dimensions"] == ["model", "prompt"]

    multi_body["allow_multi_diff"] = True
    allowed = await api_client.post("/api/v1/evaluation/runs", headers=admin_headers, json=multi_body)
    assert allowed.status_code == 201, allowed.text
    assert allowed.json()["diff_dimensions"] == ["model", "prompt"]
    assert allowed.json()["allow_multi_diff"] is True

    failed_audits = await _start_audit_rows(result=AuditResult.FAILURE)
    assert any(r.detail.get("error") == "EVALUATION_DIFF_INVALID" for r in failed_audits)


async def test_variable_duplicate_and_no_diff_rejections(api_client, admin_headers) -> None:
    ctx = await _base_setup(api_client, admin_headers)
    count_before = await _eval_run_count()

    # 未知变量：定位候选、用例与变量名，不落任何评估 Run
    bad_ds_version = await _make_dataset_version(
        api_client, admin_headers, [{"key": "bad-case", "input": {"question": "NVDA", "rogue_var": "x"}}]
    )
    bad_var = await api_client.post(
        "/api/v1/evaluation/runs",
        headers=admin_headers,
        json={
            "dataset_version_id": bad_ds_version,
            "scorer_version_id": ctx["scorer_version_id"],
            "candidates": [
                {"key": "alpha", "agent_version_id": ctx["av1"]["id"]},
                {
                    "key": "beta",
                    "base_agent_version_id": ctx["av1"]["id"],
                    "overrides": {"model_id": ctx["model_b"]["id"]},
                },
            ],
        },
    )
    assert bad_var.status_code == 422, bad_var.text
    assert bad_var.json()["error"]["code"] == "EVALUATION_INPUT_INVALID"
    detail = bad_var.json()["error"]["details"][0]
    assert detail["candidate_key"] == "alpha" and detail["case_key"] == "bad-case"
    assert detail["variable"] == "rogue_var"
    assert await _eval_run_count() == count_before

    # 缺失无默认值必填变量
    strict_pv = await _make_prompt(
        api_client,
        admin_headers,
        content="{{ question }} - {{ horizon }}",
        variables=[
            {"name": "question", "type": "string", "required": True},
            {"name": "horizon", "type": "string", "required": True},
        ],
    )
    missing_req = await api_client.post(
        "/api/v1/evaluation/runs",
        headers=admin_headers,
        json={
            "dataset_version_id": ctx["dataset_version_id"],
            "scorer_version_id": ctx["scorer_version_id"],
            "allow_multi_diff": True,
            "candidates": [
                {
                    "key": "m1",
                    "base_agent_version_id": ctx["av1"]["id"],
                    "overrides": {"model_id": ctx["model_a"]["id"], "prompt_version_id": strict_pv},
                },
                {
                    "key": "m2",
                    "base_agent_version_id": ctx["av1"]["id"],
                    "overrides": {"model_id": ctx["model_b"]["id"]},
                },
            ],
        },
    )
    # m2 使用原 Prompt（无需 horizon），m1 缺 horizon 被拒
    assert missing_req.status_code == 422
    details = missing_req.json()["error"]["details"]
    assert any(d["candidate_key"] == "m1" and d["variable"] == "horizon" for d in details)

    # 重复 config_hash / 无差异候选拒绝
    dup = await api_client.post(
        "/api/v1/evaluation/runs",
        headers=admin_headers,
        json={
            "dataset_version_id": ctx["dataset_version_id"],
            "scorer_version_id": ctx["scorer_version_id"],
            "candidates": [
                {"key": "s1", "agent_version_id": ctx["av1"]["id"]},
                {"key": "s2", "agent_version_id": ctx["av1"]["id"]},
            ],
        },
    )
    assert dup.status_code == 422
    assert dup.json()["error"]["code"] == "EVALUATION_CANDIDATE_DUPLICATE"
    assert await _eval_run_count() == count_before

    failed_audits = await _start_audit_rows(result=AuditResult.FAILURE)
    codes = {r.detail.get("error") for r in failed_audits}
    assert {"EVALUATION_INPUT_INVALID", "EVALUATION_CANDIDATE_DUPLICATE"} <= codes


async def test_non_rule_scorer_types_rejected_at_run_api(api_client, admin_headers) -> None:
    ctx = await _base_setup(api_client, admin_headers)
    count_before = await _eval_run_count()
    for scorer_type in ("LLM_JUDGE", "TRAJECTORY"):
        scorer = await api_client.post(
            "/api/v1/evaluation/scorers",
            headers=admin_headers,
            json={
                "code": f"{scorer_type.lower()}-{uuid.uuid4().hex[:8]}",
                "name": f"{scorer_type} Scorer",
                "type": scorer_type,
                "rules": {},
                "prompt_template": "后续切片实现",
                "check_scope": ["output"],
                "model_id": ctx["model_a"]["id"] if scorer_type == "LLM_JUDGE" else None,
            },
        )
        assert scorer.status_code == 201, scorer.text
        sv = await api_client.post(
            f"/api/v1/evaluation/scorers/{scorer.json()['id']}/versions", headers=admin_headers
        )
        assert sv.status_code == 201, sv.text

        run_resp = await api_client.post(
            "/api/v1/evaluation/runs",
            headers=admin_headers,
            json={
                "dataset_version_id": ctx["dataset_version_id"],
                "scorer_version_id": sv.json()["id"],
                "candidates": [
                    {
                        "key": "c1",
                        "base_agent_version_id": ctx["av1"]["id"],
                        "overrides": {"model_id": ctx["model_a"]["id"]},
                    },
                    {
                        "key": "c2",
                        "base_agent_version_id": ctx["av1"]["id"],
                        "overrides": {"model_id": ctx["model_b"]["id"]},
                    },
                ],
            },
        )
        assert run_resp.status_code == 422, run_resp.text
        err = run_resp.json()["error"]
        assert err["code"] == "EVALUATION_SCORER_TYPE_UNSUPPORTED"
        assert err["details"][0]["scorer_type"] == scorer_type
    assert await _eval_run_count() == count_before


async def test_run_permissions_isolation(api_client, admin_headers) -> None:
    ctx = await _base_setup(api_client, admin_headers)
    created = await api_client.post(
        "/api/v1/evaluation/runs",
        headers=admin_headers,
        json={
            "dataset_version_id": ctx["dataset_version_id"],
            "scorer_version_id": ctx["scorer_version_id"],
            "candidates": [
                {
                    "key": "a",
                    "base_agent_version_id": ctx["av1"]["id"],
                    "overrides": {"model_id": ctx["model_a"]["id"]},
                },
                {
                    "key": "b",
                    "base_agent_version_id": ctx["av1"]["id"],
                    "overrides": {"model_id": ctx["model_b"]["id"]},
                },
            ],
        },
    )
    assert created.status_code == 201
    run_id = created.json()["id"]

    no_perm = await _member_headers(api_client, admin_headers)
    assert (await api_client.get("/api/v1/evaluation/runs", headers=no_perm)).status_code == 403
    assert (await api_client.get(f"/api/v1/evaluation/runs/{run_id}", headers=no_perm)).status_code == 403
    assert (
        await api_client.get(f"/api/v1/evaluation/runs/{run_id}/units", headers=no_perm)
    ).status_code == 403

    # 仅具备 evaluation:read 的用户可读详情与单元，不可发起或取消
    async with session_scope() as session:
        role = Role(code=f"eval-ro-{uuid.uuid4().hex[:8]}", name="eval-reader", builtin=False)
        session.add(role)
        await session.flush()
        perm = await session.scalar(select(Permission).where(Permission.code == "evaluation:read"))
        session.add(RolePermission(role_id=role.id, permission_id=perm.id))
        user = (
            await api_client.post(
                "/api/v1/users",
                headers=admin_headers,
                json={
                    "email": f"ro-{uuid.uuid4().hex[:8]}@example.com",
                    "password": "TestPass123!",
                    "display_name": "ro",
                },
            )
        ).json()
        await AuthorizationRepository().assign_role(session, user_id=uuid.UUID(user["id"]), role_id=role.id)
        email = user["email"]
    login = await api_client.post("/api/v1/auth/login", json={"email": email, "password": "TestPass123!"})
    ro_headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    assert (await api_client.get("/api/v1/evaluation/runs", headers=ro_headers)).status_code == 200
    assert (await api_client.get(f"/api/v1/evaluation/runs/{run_id}", headers=ro_headers)).status_code == 200
    assert (
        await api_client.get(f"/api/v1/evaluation/runs/{run_id}/units", headers=ro_headers)
    ).status_code == 200
    assert (await api_client.post("/api/v1/evaluation/runs", headers=ro_headers, json={})).status_code == 403
