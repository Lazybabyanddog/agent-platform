"""评估数据集、评分器、版本不可变性与接口边界。"""

from __future__ import annotations

import uuid

import httpx
import pytest
from fastapi.responses import JSONResponse
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine

from agent_platform.contexts.evaluation.application.dataset_service import DATASET_VERSIONED, dataset_service
from agent_platform.contexts.evaluation.application.scorer_service import SCORER_VERSIONED
from agent_platform.contexts.evaluation.domain.enums import CaseStatus
from agent_platform.contexts.evaluation.domain.hashing import case_digest, dataset_digest
from agent_platform.contexts.evaluation.infrastructure.tables import DatasetVersion, ScorerVersion
from agent_platform.contexts.platform.application.audit_service import audit_service
from agent_platform.contexts.platform.domain.enums import AuditResult
from agent_platform.contexts.platform.infrastructure.repositories import AuthorizationRepository
from agent_platform.contexts.platform.infrastructure.tables import AuditLog, Permission, Role, RolePermission
from agent_platform.settings import get_settings
from agent_platform.shared.context import ActorContext, get_trace_id
from agent_platform.shared.db import session_scope
from agent_platform.shared.errors import AppError
from agent_platform.shared.exception_handlers import error_body
from tests.integration.agent_helpers import create_model
from tests.integration.conftest import OrgEnv
from tests.integration.test_authorization import _member_headers

CASE = {
    "key": "refund-check",
    "input": {"question": "如何退款？", "nested": {"a": 1, "b": 2}},
    "expected_behavior": "说明退款路径",
    "tags": ["support", "费"],
    "scenarios": ["refund", "duplicate"],
    "partitions": ["VALIDATION"],
}


@pytest.mark.parametrize(
    "table, expected_foreign_keys",
    [("case", 1), ("dataset_version", 1), ("case_version", 2), ("scorer", 1), ("scorer_version", 1)],
)
async def test_evaluation_schema_has_physical_foreign_keys(org_env, table, expected_foreign_keys):
    async with session_scope() as session:
        await session.execute(text("select 1 from evaluation.dataset limit 0"))
    engine = create_async_engine(get_settings().migration_database_url)
    try:
        async with engine.connect() as connection:

            def check(sync):
                inspector = inspect(sync)
                assert len(inspector.get_foreign_keys(table, schema="evaluation")) == expected_foreign_keys
                assert len(inspector.get_unique_constraints(table, schema="evaluation")) >= 1

            await connection.run_sync(check)
    finally:
        await engine.dispose()


async def test_dual_partition_rejected_and_invalid_version_partition_blocked_by_database(
    org_env, api_client, admin_headers
):
    created = await api_client.post(
        "/api/v1/evaluation/datasets",
        headers=admin_headers,
        json={"code": f"p-{uuid.uuid4().hex[:8]}", "name": "partition"},
    )
    assert created.status_code == 201, created.text
    dataset = created.json()
    invalid = await api_client.post(
        f"/api/v1/evaluation/datasets/{dataset['id']}/cases",
        headers=admin_headers,
        json={**CASE, "partitions": ["TUNING", "VALIDATION"]},
    )
    assert invalid.status_code == 201, invalid.text
    response = await api_client.post(
        f"/api/v1/evaluation/datasets/{dataset['id']}/versions", headers=admin_headers
    )
    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "DATASET_VERSION_INVALID"
    assert response.json()["error"]["details"][0]["case_id"] == invalid.json()["id"]
    assert (
        response.json()["error"]["details"][0]["reason"] == "case cannot belong to both tuning and validation"
    )
    with pytest.raises(IntegrityError):
        async with session_scope() as session:
            await session.execute(
                text(
                    "insert into evaluation.case_version ("
                    "id, dataset_version_id, case_id, key, content_hash, input, "
                    "expected_behavior, tags, scenarios, partitions"
                    ") values ("
                    "gen_random_uuid(), gen_random_uuid(), gen_random_uuid(), "
                    "'fail', 'x', '{}'::jsonb, 'x', '[]'::jsonb, '[]'::jsonb, '[\"BAD\"]'::jsonb)"
                )
            )


async def test_dataset_versions_persist_exact_content_edit_copy_and_hash_normalization(
    org_env, api_client, admin_headers
):
    created = await api_client.post(
        "/api/v1/evaluation/datasets",
        headers=admin_headers,
        json={"code": f"v-{uuid.uuid4().hex[:8]}", "name": "versions"},
    )
    assert created.status_code == 201, created.text
    dataset = created.json()
    case_payload = await api_client.post(
        f"/api/v1/evaluation/datasets/{dataset['id']}/cases", headers=admin_headers, json=CASE
    )
    assert case_payload.status_code == 201, case_payload.text
    case = case_payload.json()
    assert case["tags"] == ["support", "费"]
    assert case["status"] == "CONFIRMED"
    first = await api_client.post(
        f"/api/v1/evaluation/datasets/{dataset['id']}/versions", headers=admin_headers
    )
    assert first.status_code == 201, first.text
    version = first.json()
    unchanged = await api_client.post(
        f"/api/v1/evaluation/datasets/{dataset['id']}/versions", headers=admin_headers
    )
    assert unchanged.status_code == 409
    assert unchanged.json()["error"]["code"] == "DATASET_UNCHANGED"
    edited = await api_client.put(
        f"/api/v1/evaluation/datasets/{dataset['id']}/cases/{case['id']}",
        headers=admin_headers,
        json={**CASE, "expected_behavior": "更新后"},
    )
    assert edited.status_code == 200, edited.text
    detail = await api_client.get(
        f"/api/v1/evaluation/datasets/{dataset['id']}/versions/{version['id']}", headers=admin_headers
    )
    assert detail.status_code == 200, detail.text
    assert detail.json()["cases"][0]["expected_behavior"] == CASE["expected_behavior"]
    assert detail.json()["cases"][0]["input"]["nested"] == {"a": 1, "b": 2}
    assert detail.json()["cases"][0]["case_id"] == case["id"]
    second = await api_client.post(
        f"/api/v1/evaluation/datasets/{dataset['id']}/versions", headers=admin_headers
    )
    assert second.status_code == 201, second.text
    assert second.json()["version_no"] == 2
    second_detail = await api_client.get(
        f"/api/v1/evaluation/datasets/{dataset['id']}/versions/{second.json()['id']}",
        headers=admin_headers,
    )
    assert second_detail.status_code == 200, second_detail.text
    assert second_detail.json()["cases"][0]["expected_behavior"] == "更新后"
    restored = await api_client.put(
        f"/api/v1/evaluation/datasets/{dataset['id']}/cases/{case['id']}", headers=admin_headers, json=CASE
    )
    assert restored.status_code == 200, restored.text
    again = await api_client.post(
        f"/api/v1/evaluation/datasets/{dataset['id']}/versions", headers=admin_headers
    )
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "DATASET_UNCHANGED"
    copied = await api_client.post(
        f"/api/v1/evaluation/datasets/{dataset['id']}/cases",
        headers=admin_headers,
        json={
            **CASE,
            "key": "copy",
            "tags": ["费", "support", "support"],
            "scenarios": ["duplicate", "refund"],
        },
    )
    assert copied.status_code == 201, copied.text
    assert copied.json()["tags"] == ["support", "费"]
    renamed = await api_client.put(
        f"/api/v1/evaluation/datasets/{dataset['id']}/cases/{case['id']}",
        headers=admin_headers,
        json={**CASE, "key": "renamed"},
    )
    assert renamed.status_code == 422
    assert renamed.json()["error"]["code"] == "CASE_KEY_IMMUTABLE"
    after_rename = await api_client.get(
        f"/api/v1/evaluation/datasets/{dataset['id']}/versions/{version['id']}",
        headers=admin_headers,
    )
    assert after_rename.json()["cases"][0]["key"] == case["key"]
    other = await api_client.post(
        f"/api/v1/evaluation/datasets/{dataset['id']}/versions", headers=admin_headers
    )
    assert other.status_code == 201, other.text


async def test_dataset_order_and_status_are_normalized_and_pending_excluded(
    org_env, api_client, admin_headers
):
    sample = {**CASE, "status": CaseStatus.CONFIRMED}
    assert case_digest(sample) == case_digest({**sample, "tags": ["费", "support", "support"]})
    other = {**sample, "key": "b", "expected_behavior": "另一个期望"}
    assert dataset_digest([sample, other]) == dataset_digest([other, sample])
    assert dataset_digest([sample]) != dataset_digest([other])
    dataset = (
        await api_client.post(
            "/api/v1/evaluation/datasets",
            headers=admin_headers,
            json={"code": f"norm-{uuid.uuid4().hex[:8]}", "name": "norm"},
        )
    ).json()
    for position in ("TUNING", "VALIDATION"):
        added = await api_client.post(
            f"/api/v1/evaluation/datasets/{dataset['id']}/cases",
            headers=admin_headers,
            json={**CASE, "key": f"case-{position}", "partitions": [position]},
        )
        assert added.status_code == 201, added.text
    pending = await dataset_service.add_case(
        dataset_id=uuid.UUID(dataset["id"]), **{**CASE, "key": "pending", "status": CaseStatus.PENDING}
    )
    first = await api_client.post(
        f"/api/v1/evaluation/datasets/{dataset['id']}/versions", headers=admin_headers
    )
    assert first.status_code == 201, first.text
    version = first.json()
    assert (
        version["case_count"],
        version["tuning_count"],
        version["validation_count"],
        version["pending_count"],
    ) == (2, 1, 1, 1)
    detail = await api_client.get(
        f"/api/v1/evaluation/datasets/{dataset['id']}/versions/{version['id']}", headers=admin_headers
    )
    assert detail.status_code == 200, detail.text
    assert {case["key"] for case in detail.json()["cases"]} == {"case-TUNING", "case-VALIDATION"}
    assert pending.key not in {case["key"] for case in detail.json()["cases"]}


async def test_scorer_versions_pin_judge_model_and_reject_unchanged_or_invalid(
    org_env, api_client, admin_headers
):
    model = await create_model(api_client, admin_headers)
    payload = {
        "code": "judge-test",
        "name": "Judge",
        "type": "LLM_JUDGE",
        "rules": {},
        "prompt_template": "grade exactly",
        "check_scope": ["trajectory"],
        "model_id": model["id"],
        "min_score": 60,
        "max_score": 100,
    }
    created = await api_client.post("/api/v1/evaluation/scorers", headers=admin_headers, json=payload)
    assert created.status_code == 201, created.text
    scorer = created.json()
    first = await api_client.post(
        f"/api/v1/evaluation/scorers/{scorer['id']}/versions", headers=admin_headers
    )
    assert first.status_code == 201, first.text
    unchanged = await api_client.post(
        f"/api/v1/evaluation/scorers/{scorer['id']}/versions", headers=admin_headers
    )
    assert unchanged.status_code == 409
    assert unchanged.json()["error"]["code"] == "SCORER_UNCHANGED"
    null_model = await api_client.patch(
        f"/api/v1/evaluation/scorers/{scorer['id']}", headers=admin_headers, json={"model_id": None}
    )
    assert null_model.status_code == 422, null_model.text
    changed = await api_client.patch(
        f"/api/v1/evaluation/scorers/{scorer['id']}",
        headers=admin_headers,
        json={"prompt_template": "new rubric", "check_scope": ["quality", "quality"]},
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["check_scope"] == ["quality"]
    second = await api_client.post(
        f"/api/v1/evaluation/scorers/{scorer['id']}/versions", headers=admin_headers
    )
    assert second.status_code == 201, second.text
    old = await api_client.get(
        f"/api/v1/evaluation/scorers/{scorer['id']}/versions/{first.json()['id']}", headers=admin_headers
    )
    assert old.status_code == 200 and old.json()["prompt_template"] == "grade exactly"
    assert old.json()["model_id"] == model["id"]
    assert second.json()["version_no"] == 2 and second.json()["check_scope"] == ["quality"]
    restored = await api_client.patch(
        f"/api/v1/evaluation/scorers/{scorer['id']}",
        headers=admin_headers,
        json={"prompt_template": "grade exactly", "check_scope": ["trajectory"]},
    )
    assert restored.status_code == 200, restored.text
    same_again = await api_client.post(
        f"/api/v1/evaluation/scorers/{scorer['id']}/versions", headers=admin_headers
    )
    assert same_again.status_code == 409
    assert same_again.json()["error"]["code"] == "SCORER_UNCHANGED"
    rejected = await api_client.post(
        "/api/v1/evaluation/scorers",
        headers=admin_headers,
        json={**payload, "code": "missing-judge", "model_id": None},
    )
    assert rejected.status_code == 422
    invalid_model = await api_client.post(
        "/api/v1/evaluation/scorers",
        headers=admin_headers,
        json={**payload, "code": "bad-judge", "model_id": str(uuid.uuid4())},
    )
    assert invalid_model.status_code == 422
    with pytest.raises(DBAPIError, match="permission denied"):
        async with session_scope() as session:
            await session.execute(
                text("update evaluation.scorer_version set prompt_template = 'changed' where id = :id"),
                {"id": old.json()["id"]},
            )


async def test_modification_of_version_tables_by_app_role_is_denied(org_env):
    actor = ActorContext(
        actor_type="USER", actor_id=org_env.user_id, permissions=frozenset(), roles=frozenset()
    )
    dataset = await dataset_service.create_dataset(
        actor=actor, code=f"app-{uuid.uuid4().hex[:8]}", name="app", description=None
    )
    await dataset_service.add_case(dataset_id=dataset.id, **CASE)
    version = await dataset_service.create_version(actor=actor, dataset_id=dataset.id)
    with pytest.raises(DBAPIError, match="permission denied"):
        async with session_scope() as session:
            await session.execute(
                text("update evaluation.dataset_version set case_count = 0 where id = :id"),
                {"id": version.id},
            )


async def test_read_permission_does_not_authorize_changes_and_every_management_permission_is_distinct(
    org_env, api_client, admin_headers
):
    created = await api_client.post(
        "/api/v1/evaluation/datasets",
        headers=admin_headers,
        json={"code": f"r-{uuid.uuid4().hex[:8]}", "name": "readonly"},
    )
    assert created.status_code == 201
    dataset = created.json()
    member_headers = await _member_headers(api_client, admin_headers)
    assert (
        await api_client.get(f"/api/v1/evaluation/datasets/{dataset['id']}", headers=member_headers)
    ).status_code == 403
    payload = {
        "code": "rule-test",
        "name": "Rule",
        "type": "RULE",
        "rules": {"score": 1},
        "prompt_template": "unused",
        "check_scope": ["output"],
    }
    assert (
        await api_client.post("/api/v1/evaluation/scorers", headers=admin_headers, json=payload)
    ).status_code == 201
    async with session_scope() as session:
        role = Role(code="eval-reader", name="reader", builtin=False)
        session.add(role)
        await session.flush()
        p = await session.scalar(select(Permission).where(Permission.code == "evaluation:read"))
        session.add(RolePermission(role_id=role.id, permission_id=p.id))
        user = (
            await api_client.post(
                "/api/v1/users",
                headers=admin_headers,
                json={
                    "email": f"read{uuid.uuid4().hex[:8]}@example.com",
                    "password": "TestPass123!",
                    "display_name": "reader",
                },
            )
        ).json()
        await AuthorizationRepository().assign_role(session, user_id=uuid.UUID(user["id"]), role_id=role.id)
        email = user["email"]
    login = await api_client.post("/api/v1/auth/login", json={"email": email, "password": "TestPass123!"})
    reader_headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    assert (
        await api_client.get(f"/api/v1/evaluation/datasets/{dataset['id']}", headers=reader_headers)
    ).status_code == 200
    assert (
        await api_client.post(
            "/api/v1/evaluation/datasets", headers=reader_headers, json={"code": "reject", "name": "no"}
        )
    ).status_code == 403
    assert (
        await api_client.post(f"/api/v1/evaluation/datasets/{dataset['id']}/versions", headers=reader_headers)
    ).status_code == 403
    assert (
        await api_client.post(
            "/api/v1/evaluation/scorers", headers=reader_headers, json={**payload, "code": "reject"}
        )
    ).status_code == 403


async def _create_evaluation_dataset(api_client, admin_headers):
    created = await api_client.post(
        "/api/v1/evaluation/datasets",
        headers=admin_headers,
        json={"code": f"a-{uuid.uuid4().hex[:8]}", "name": "audit"},
    )
    assert created.status_code == 201, created.text
    return created.json()


async def _audit_items(api_client, admin_headers, **params):
    response = await api_client.get("/api/v1/audit-logs", headers=admin_headers, params=params)
    assert response.status_code == 200, response.text
    return response.json()["items"]


async def _create_scorer(api_client, admin_headers, *, code=None, prompt="unused"):
    payload = {
        "code": code or f"s-{uuid.uuid4().hex[:8]}",
        "name": "Rule",
        "type": "RULE",
        "rules": {"checks": [{"type": "contains", "value": "ok"}]},
        "prompt_template": prompt,
        "check_scope": ["output"],
    }
    response = await api_client.post("/api/v1/evaluation/scorers", headers=admin_headers, json=payload)
    assert response.status_code == 201, response.text
    return response.json()


async def _version_row_count(model):
    async with session_scope() as session:
        return len((await session.scalars(select(model))).all())


async def _evaluation_audit_rows(action):
    async with session_scope() as session:
        return list((await session.scalars(select(AuditLog).where(AuditLog.action == action))).all())


class _ServerErrorMappingMiddleware:
    """把测试客户端的未处理异常映射为生产一致的统一错误响应。"""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = False

        async def _send(message):
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, receive, _send)
        except AppError as exc:
            if not started:
                await self._respond(send, exc.http_status, exc.code, exc.message, exc.details)
        except Exception:
            if not started:
                await self._respond(send, 500, "INTERNAL_ERROR", "internal error", [])

    @staticmethod
    async def _respond(send, status_code, code, message, details):
        body = JSONResponse(
            status_code=status_code,
            content=error_body(code, message, details=details, trace_id=get_trace_id()),
        ).body
        await send(
            {
                "type": "http.response.start",
                "status": status_code,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode()),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})


def _app_client_with_error_mapping() -> httpx.AsyncClient:
    """ASGITransport 默认把未处理异常抛回测试；这里套一层与生产一致的错误映射。"""
    from agent_platform.main import create_app

    app = create_app()
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=_ServerErrorMappingMiddleware(app)),
        base_url="http://testserver",
    )


async def test_dataset_version_success_is_audited_without_content_leak(
    org_env: OrgEnv, api_client, admin_headers
):
    dataset = await _create_evaluation_dataset(api_client, admin_headers)
    secret_input = "secret-content"
    secret_expected = "secret-expected"
    added = await api_client.post(
        f"/api/v1/evaluation/datasets/{dataset['id']}/cases",
        headers=admin_headers,
        json={**CASE, "input": {"question": secret_input}, "expected_behavior": secret_expected},
    )
    assert added.status_code == 201, added.text
    issued = await api_client.post(
        f"/api/v1/evaluation/datasets/{dataset['id']}/versions", headers=admin_headers
    )
    assert issued.status_code == 201, issued.text
    version = issued.json()
    entries = await _audit_items(
        api_client,
        admin_headers,
        resource_id=dataset["id"],
        action=DATASET_VERSIONED,
        actor_id=str(org_env.user_id),
    )
    success = [item for item in entries if item["result"] == "SUCCESS"]
    assert success
    entry = success[0]
    assert entry["actor_type"] == "USER"
    assert entry["actor_id"] == str(org_env.user_id)
    assert entry["action"] == DATASET_VERSIONED
    assert entry["resource_type"] == "evaluation.dataset"
    assert entry["resource_id"] == dataset["id"]
    assert entry["created_at"]
    assert entry["detail"]["version_id"] == version["id"]
    assert entry["detail"]["version_no"] == 1
    assert entry["detail"]["case_count"] == 1
    assert entry["detail"]["pending_count"] == 0
    leaked = str(entry).lower()
    for sensitive in (secret_input, secret_expected, "expected_behavior", "input", "question"):
        assert sensitive.lower() not in leaked


async def test_dataset_version_failure_is_audited_and_leaves_no_version(
    org_env: OrgEnv, api_client, admin_headers
):
    dataset = await _create_evaluation_dataset(api_client, admin_headers)
    added = await api_client.post(
        f"/api/v1/evaluation/datasets/{dataset['id']}/cases",
        headers=admin_headers,
        json={**CASE, "expected_behavior": "secret-expected"},
    )
    assert added.status_code == 201, added.text
    issued = await api_client.post(
        f"/api/v1/evaluation/datasets/{dataset['id']}/versions", headers=admin_headers
    )
    assert issued.status_code == 201, issued.text
    rejected = await api_client.post(
        f"/api/v1/evaluation/datasets/{dataset['id']}/versions", headers=admin_headers
    )
    assert rejected.status_code == 409, rejected.text
    assert rejected.json()["error"]["code"] == "DATASET_UNCHANGED"
    entries = await _audit_items(
        api_client,
        admin_headers,
        resource_id=dataset["id"],
        action=DATASET_VERSIONED,
        actor_id=str(org_env.user_id),
    )
    failures = [item for item in entries if item["result"] == "FAILURE"]
    assert failures and failures[0]["detail"] == {"error": "DATASET_UNCHANGED"}
    assert failures[0]["actor_id"] == str(org_env.user_id)
    assert failures[0]["created_at"]
    versions = await api_client.get(
        f"/api/v1/evaluation/datasets/{dataset['id']}/versions", headers=admin_headers
    )
    assert versions.status_code == 200
    assert len(versions.json()) == 1
    assert await _version_row_count(DatasetVersion) == 1
    assert "secret-expected" not in str(failures)


async def test_case_key_change_failure_is_audited_without_content(org_env: OrgEnv, api_client, admin_headers):
    dataset = await _create_evaluation_dataset(api_client, admin_headers)
    created = await api_client.post(
        f"/api/v1/evaluation/datasets/{dataset['id']}/cases",
        headers=admin_headers,
        json={**CASE, "input": {"question": "secret-content"}, "expected_behavior": "secret-expected"},
    )
    assert created.status_code == 201, created.text
    case_id = created.json()["id"]
    changed = await api_client.put(
        f"/api/v1/evaluation/datasets/{dataset['id']}/cases/{case_id}",
        headers=admin_headers,
        json={**CASE, "key": "changed-secret-key"},
    )
    assert changed.status_code == 422, changed.text
    entries = await _audit_items(
        api_client,
        admin_headers,
        resource_id=case_id,
        action=DATASET_VERSIONED,
    )
    failure = [item for item in entries if item["result"] == "FAILURE"]
    assert failure and failure[0]["detail"] == {"error": "CASE_KEY_IMMUTABLE"}
    assert failure[0]["actor_id"] == str(org_env.user_id)
    assert failure[0]["created_at"]
    for sensitive in ("secret-content", "secret-expected", "changed-secret-key"):
        assert sensitive not in str(entries)
    versions = await api_client.get(
        f"/api/v1/evaluation/datasets/{dataset['id']}/versions", headers=admin_headers
    )
    assert versions.status_code == 200 and versions.json() == []
    assert await _version_row_count(DatasetVersion) == 0


async def test_dataset_version_success_audit_failure_rolls_back_version(
    org_env: OrgEnv, api_client, admin_headers, monkeypatch
):
    dataset = await _create_evaluation_dataset(api_client, admin_headers)
    added = await api_client.post(
        f"/api/v1/evaluation/datasets/{dataset['id']}/cases", headers=admin_headers, json=CASE
    )
    assert added.status_code == 201, added.text
    original_record = audit_service.record
    fail_success = False

    async def maybe_broken_record(session, **kwargs):
        if fail_success and kwargs.get("result", AuditResult.SUCCESS) == AuditResult.SUCCESS:
            raise RuntimeError("audit sink unavailable")
        return await original_record(session, **kwargs)

    monkeypatch.setattr(audit_service, "record", maybe_broken_record)
    fail_success = True
    async with _app_client_with_error_mapping() as client:
        response = await client.post(
            f"/api/v1/evaluation/datasets/{dataset['id']}/versions", headers=admin_headers
        )
        assert response.status_code == 500, response.text
        assert response.json()["error"]["code"] == "INTERNAL_ERROR"
        assert await _version_row_count(DatasetVersion) == 0
        versions = await client.get(
            f"/api/v1/evaluation/datasets/{dataset['id']}/versions", headers=admin_headers
        )
        assert versions.status_code == 200 and versions.json() == []
        fail_success = False
        recovered = await client.post(
            f"/api/v1/evaluation/datasets/{dataset['id']}/versions", headers=admin_headers
        )
        assert recovered.status_code == 201, recovered.text
    assert (await api_client.get("/api/v1/audit-logs", headers=admin_headers)).status_code == 200


async def test_dataset_version_failure_audit_failure_keeps_original_error_and_state(
    org_env: OrgEnv, api_client, admin_headers, monkeypatch
):
    dataset = await _create_evaluation_dataset(api_client, admin_headers)
    added = await api_client.post(
        f"/api/v1/evaluation/datasets/{dataset['id']}/cases",
        headers=admin_headers,
        json={**CASE, "partitions": ["TUNING", "VALIDATION"]},
    )
    assert added.status_code == 201, added.text

    calls = 0

    async def broken_detached(**kwargs):
        nonlocal calls
        calls += 1
        raise RuntimeError("audit sink unavailable")

    monkeypatch.setattr(audit_service, "record_detached", broken_detached)
    response = await api_client.post(
        f"/api/v1/evaluation/datasets/{dataset['id']}/versions", headers=admin_headers
    )
    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "DATASET_VERSION_INVALID"
    assert calls >= 1
    assert await _version_row_count(DatasetVersion) == 0
    assert await _evaluation_audit_rows(DATASET_VERSIONED) == []
    assert (await api_client.get("/api/v1/evaluation/datasets", headers=admin_headers)).status_code == 200


async def test_scorer_version_success_and_failure_are_audited_without_content(
    org_env: OrgEnv, api_client, admin_headers
):
    secret_prompt = "grade-exactly-secret"
    scorer = await _create_scorer(api_client, admin_headers, prompt=secret_prompt)
    issued = await api_client.post(
        f"/api/v1/evaluation/scorers/{scorer['id']}/versions", headers=admin_headers
    )
    assert issued.status_code == 201, issued.text
    version = issued.json()
    entries = await _audit_items(
        api_client,
        admin_headers,
        resource_id=scorer["id"],
        action=SCORER_VERSIONED,
        actor_id=str(org_env.user_id),
    )
    success = [item for item in entries if item["result"] == "SUCCESS"]
    assert success
    assert success[0]["resource_type"] == "evaluation.scorer"
    assert success[0]["actor_id"] == str(org_env.user_id)
    assert success[0]["created_at"]
    assert success[0]["detail"] == {"version_id": version["id"], "version_no": 1}
    assert secret_prompt not in str(success)
    unchanged = await api_client.post(
        f"/api/v1/evaluation/scorers/{scorer['id']}/versions", headers=admin_headers
    )
    assert unchanged.status_code == 409, unchanged.text
    entries = await _audit_items(
        api_client,
        admin_headers,
        resource_id=scorer["id"],
        action=SCORER_VERSIONED,
    )
    failures = [item for item in entries if item["result"] == "FAILURE"]
    assert failures and failures[0]["detail"] == {"error": "SCORER_UNCHANGED"}
    assert secret_prompt not in str(failures)
    assert await _version_row_count(ScorerVersion) == 1


async def test_scorer_version_success_audit_failure_rolls_back_version(
    org_env: OrgEnv, api_client, admin_headers, monkeypatch
):
    scorer = await _create_scorer(api_client, admin_headers)
    original_record = audit_service.record
    fail_success = False

    async def maybe_broken_record(session, **kwargs):
        if fail_success and kwargs.get("result", AuditResult.SUCCESS) == AuditResult.SUCCESS:
            raise RuntimeError("audit sink unavailable")
        return await original_record(session, **kwargs)

    monkeypatch.setattr(audit_service, "record", maybe_broken_record)
    fail_success = True
    async with _app_client_with_error_mapping() as client:
        response = await client.post(
            f"/api/v1/evaluation/scorers/{scorer['id']}/versions", headers=admin_headers
        )
        assert response.status_code == 500, response.text
        assert response.json()["error"]["code"] == "INTERNAL_ERROR"
        assert await _version_row_count(ScorerVersion) == 0
        fail_success = False
        recovered = await client.post(
            f"/api/v1/evaluation/scorers/{scorer['id']}/versions", headers=admin_headers
        )
        assert recovered.status_code == 201, recovered.text
    assert (await api_client.get("/api/v1/audit-logs", headers=admin_headers)).status_code == 200


async def test_scorer_version_failure_audit_failure_keeps_original_error_and_state(
    org_env: OrgEnv, api_client, admin_headers, monkeypatch
):
    missing_scorer_id = str(uuid.uuid4())
    calls = 0

    async def broken_detached(**kwargs):
        nonlocal calls
        calls += 1
        raise RuntimeError("audit sink unavailable")

    monkeypatch.setattr(audit_service, "record_detached", broken_detached)
    response = await api_client.post(
        f"/api/v1/evaluation/scorers/{missing_scorer_id}/versions", headers=admin_headers
    )
    assert response.status_code == 404, response.text
    assert response.json()["error"]["code"] == "NOT_FOUND"
    assert calls >= 1
    assert await _version_row_count(ScorerVersion) == 0
    assert await _evaluation_audit_rows(SCORER_VERSIONED) == []
    assert (
        await api_client.get(f"/api/v1/evaluation/scorers/{missing_scorer_id}", headers=admin_headers)
    ).status_code == 404


async def test_five_evaluation_actions_reject_without_permission_and_audit_failure(
    org_env: OrgEnv, api_client, admin_headers
):
    dataset = await _create_evaluation_dataset(api_client, admin_headers)
    scorer = await _create_scorer(api_client, admin_headers)
    run_id = str(uuid.uuid4())
    unpermissioned = await _member_headers(api_client, admin_headers)
    member = await api_client.get("/api/v1/auth/me", headers=unpermissioned)
    assert member.status_code == 200, member.text
    actor_id = member.json()["actor_id"]
    missing_dataset = str(uuid.uuid4())
    missing_scorer = str(uuid.uuid4())
    cases = [
        (
            f"/api/v1/evaluation/datasets/{dataset['id']}/versions",
            "evaluation:dataset:manage",
            DATASET_VERSIONED,
            "evaluation.dataset",
            dataset["id"],
            None,
        ),
        (
            f"/api/v1/evaluation/datasets/{missing_dataset}/versions",
            "evaluation:dataset:manage",
            DATASET_VERSIONED,
            "evaluation.dataset",
            missing_dataset,
            None,
        ),
        (
            f"/api/v1/evaluation/scorers/{scorer['id']}/versions",
            "evaluation:scorer:manage",
            SCORER_VERSIONED,
            "evaluation.scorer",
            scorer["id"],
            None,
        ),
        (
            f"/api/v1/evaluation/scorers/{missing_scorer}/versions",
            "evaluation:scorer:manage",
            SCORER_VERSIONED,
            "evaluation.scorer",
            missing_scorer,
            None,
        ),
        (
            "/api/v1/evaluation/runs",
            "evaluation:run:manage",
            "evaluation.run.started",
            "evaluation.resource",
            None,
            {"dataset_version_ids": [dataset["id"]], "secret": "secret-request-body"},
        ),
        (
            f"/api/v1/evaluation/runs/{run_id}/cancel",
            "evaluation:run:manage",
            "evaluation.run.cancelled",
            "evaluation.resource",
            run_id,
            None,
        ),
        (
            f"/api/v1/evaluation/runs/{run_id}/reviews",
            "evaluation:review",
            "evaluation.review.submitted",
            "evaluation.resource",
            run_id,
            None,
        ),
    ]
    for path, permission, action, resource_type, resource_id, body in cases:
        refused = await api_client.post(path, headers=unpermissioned, json=body)
        assert refused.status_code == 403, (path, refused.text)
        assert refused.json()["error"]["code"] == "FORBIDDEN"
        query = {"action": action, "actor_id": actor_id}
        entries = await _audit_items(api_client, admin_headers, **query)
        matching = [
            item
            for item in entries
            if item["result"] == "FAILURE"
            and item["resource_type"] == resource_type
            and item["resource_id"] == resource_id
            and item["detail"]
            == {
                "error": "FORBIDDEN",
                "permission": permission,
            }
        ]
        assert len(matching) == 1, (path, entries)
        assert "secret-request-body" not in str(matching)


async def test_evaluation_permission_denial_audit_failure_keeps_403_and_no_success_row(
    org_env: OrgEnv, api_client, admin_headers, monkeypatch
):
    dataset = await _create_evaluation_dataset(api_client, admin_headers)
    unpermissioned = await _member_headers(api_client, admin_headers)
    member = await api_client.get("/api/v1/auth/me", headers=unpermissioned)
    assert member.status_code == 200, member.text
    actor_id = uuid.UUID(member.json()["actor_id"])
    run_id = str(uuid.uuid4())
    cases = (
        (
            f"/api/v1/evaluation/datasets/{dataset['id']}/versions",
            DATASET_VERSIONED,
            None,
        ),
        (
            f"/api/v1/evaluation/scorers/{uuid.uuid4()}/versions",
            SCORER_VERSIONED,
            None,
        ),
        (
            "/api/v1/evaluation/runs",
            "evaluation.run.started",
            {"dataset_version_id": dataset["id"], "secret": "secret-review-content"},
        ),
        (
            f"/api/v1/evaluation/runs/{run_id}/cancel",
            "evaluation.run.cancelled",
            {"secret": "secret-review-content"},
        ),
        (
            f"/api/v1/evaluation/runs/{run_id}/reviews",
            "evaluation.review.submitted",
            {"conclusion_id": "secret-review-content"},
        ),
    )
    for path, action, body in cases:
        original = audit_service.record_detached

        async def broken_detached(**kwargs):
            raise RuntimeError("audit sink unavailable")

        monkeypatch.setattr(audit_service, "record_detached", broken_detached)
        response = await api_client.post(path, headers=unpermissioned, json=body)
        assert response.status_code == 403, (path, response.text)
        assert response.json()["error"]["code"] == "FORBIDDEN"
        assert "secret" not in response.text
        rows = [item for item in await _evaluation_audit_rows(action) if item.actor_id == actor_id]
        assert all(item.result != AuditResult.SUCCESS for item in rows), (path, rows)
        monkeypatch.setattr(audit_service, "record_detached", original)
        recovered = await api_client.post(path, headers=unpermissioned, json=body)
        assert recovered.status_code == 403, (path, recovered.text)
        rows = [item for item in await _evaluation_audit_rows(action) if item.actor_id == actor_id]
        assert rows and all(item.result == AuditResult.FAILURE for item in rows), (path, rows)
        assert all("secret" not in str(item.detail) for item in rows)
    assert (await api_client.get("/api/v1/evaluation/datasets", headers=admin_headers)).status_code == 200


async def test_placeholder_review_action_rejects_503_for_admin_without_success_audit(
    org_env: OrgEnv, api_client, admin_headers
):
    dataset = await _create_evaluation_dataset(api_client, admin_headers)
    run_id = str(uuid.uuid4())
    path = f"/api/v1/evaluation/runs/{run_id}/reviews"
    response = await api_client.post(
        path,
        headers=admin_headers,
        json={"dataset_version_id": dataset["id"], "conclusion_id": "secret-review-content"},
    )
    assert response.status_code == 503, response.text
    assert response.json()["error"]["code"] == "EVALUATION_REVIEW_UNAVAILABLE"
    assert "secret-review-content" not in response.text
    assert await _evaluation_audit_rows("evaluation.review.submitted") == []
