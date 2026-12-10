"""异步执行：受理、投递、Worker 领取执行、取消与恢复。"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, text

from agent_platform.contexts.execution.application.invocation_service import invocation_service
from agent_platform.contexts.execution.domain.enums import RunStatus
from agent_platform.contexts.execution.domain.ports import ModelRequest, ModelResponse
from agent_platform.contexts.execution.infrastructure.repositories import RunRepository
from agent_platform.contexts.execution.infrastructure.tables import Run
from agent_platform.shared.db import session_scope
from tests.integration.agent_helpers import (
    create_agent,
    create_agent_version,
    create_model,
    create_prompt_version,
)
from tests.integration.conftest import TenantEnv


class StaticModel:
    def __init__(self, *, content: str = "async hello") -> None:
        self.content = content

    async def chat(self, request: ModelRequest) -> ModelResponse:
        return ModelResponse(content=self.content, input_tokens=10, output_tokens=5)


async def _published_agent(api_client, headers: dict[str, str]) -> tuple[dict, dict]:
    model = await create_model(api_client, headers)
    prompt = await create_prompt_version(api_client, headers)
    agent = await create_agent(api_client, headers)
    version = await create_agent_version(
        api_client,
        headers,
        agent["id"],
        model_id=model["id"],
        prompt_version_id=prompt["id"],
    )
    response = await api_client.post(
        f"/api/v1/agents/{agent['id']}/releases",
        headers=headers,
        json={"agent_version_id": version["id"], "env": "DEV"},
    )
    assert response.status_code == 201, response.text
    return agent, version


def _use_static_model(monkeypatch: pytest.MonkeyPatch) -> None:
    async def factory(actor, snapshot, timeout_s):
        return StaticModel()

    monkeypatch.setattr(invocation_service, "_model_factory", factory)


async def test_submit_creates_pending_run_and_outbox(
    api_client, admin_headers, tenant_env: TenantEnv, monkeypatch
):
    _use_static_model(monkeypatch)
    agent, _version = await _published_agent(api_client, admin_headers)

    response = await api_client.post(
        f"/api/v1/agents/{agent['id']}/runs",
        headers=admin_headers,
        json={"env": "DEV", "input": {}},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "PENDING"
    run_id = uuid.UUID(body["run_id"])

    async with session_scope(tenant_env.tenant_id) as session:
        run = await session.scalar(
            select(Run).where(Run.tenant_id == tenant_env.tenant_id, Run.id == run_id)
        )
        assert run is not None
        assert run.status == RunStatus.PENDING
        # Transactional Outbox：同事务写 run.dispatch
        outbox = await session.scalar(
            select(text("count(*)")).select_from(text("platform.outbox_event")).where(
                text("tenant_id = :tid and event_type = 'run.dispatch'")
            ),
            {"tid": tenant_env.tenant_id},
        )
        assert outbox >= 1


async def test_worker_claim_and_execute_reaches_success(
    api_client, admin_headers, tenant_env: TenantEnv, monkeypatch
):
    _use_static_model(monkeypatch)
    agent, _version = await _published_agent(api_client, admin_headers)

    response = await api_client.post(
        f"/api/v1/agents/{agent['id']}/runs",
        headers=admin_headers,
        json={"env": "DEV", "input": {}},
    )
    run_id = uuid.UUID(response.json()["run_id"])

    # 模拟 Worker：claim → 执行
    now = datetime.now(UTC)
    async with session_scope(tenant_env.tenant_id) as session:
        claimed = await RunRepository().claim(
            session,
            tenant_id=tenant_env.tenant_id,
            run_id=run_id,
            worker_id="test-worker-01",
            now=now,
            lease_expires_at=now + timedelta(seconds=60),
        )
    assert claimed is True

    await invocation_service.execute_pending_run(
        tenant_id=tenant_env.tenant_id, run_id=run_id
    )

    async with session_scope(tenant_env.tenant_id) as session:
        run = await session.scalar(
            select(Run).where(Run.tenant_id == tenant_env.tenant_id, Run.id == run_id)
        )
        assert run.status == RunStatus.SUCCESS
        assert run.finished_at is not None
        assert run.attempt_no == 1


async def test_cancel_pending_run(api_client, admin_headers, tenant_env: TenantEnv, monkeypatch):
    _use_static_model(monkeypatch)
    agent, _version = await _published_agent(api_client, admin_headers)

    response = await api_client.post(
        f"/api/v1/agents/{agent['id']}/runs",
        headers=admin_headers,
        json={"env": "DEV", "input": {}},
    )
    run_id = response.json()["run_id"]

    cancel = await api_client.post(
        f"/api/v1/runs/{run_id}/cancel", headers=admin_headers
    )
    assert cancel.status_code == 200, cancel.text
    assert cancel.json()["status"] == "CANCELLED"

    async with session_scope(tenant_env.tenant_id) as session:
        run = await session.scalar(
            select(Run).where(Run.tenant_id == tenant_env.tenant_id, Run.id == uuid.UUID(run_id))
        )
        assert run.status == RunStatus.CANCELLED
        assert run.finished_at is not None


async def test_resume_non_waiting_run_is_rejected(
    api_client, admin_headers, tenant_env: TenantEnv, monkeypatch
):
    _use_static_model(monkeypatch)
    agent, _version = await _published_agent(api_client, admin_headers)

    response = await api_client.post(
        f"/api/v1/agents/{agent['id']}/runs",
        headers=admin_headers,
        json={"env": "DEV", "input": {}},
    )
    run_id = response.json()["run_id"]

    resume = await api_client.post(
        f"/api/v1/runs/{run_id}/resume",
        headers=admin_headers,
        json={"resume_value": {"action": "approve"}},
    )
    assert resume.status_code == 409, resume.text


async def test_list_runs_filters_by_status_and_agent(
    api_client, admin_headers, tenant_env: TenantEnv, monkeypatch
):
    """运行列表支持状态筛选：筛选在服务端生效，分页总数与筛选条件一致。"""
    _use_static_model(monkeypatch)
    agent, _version = await _published_agent(api_client, admin_headers)

    kept = (
        await api_client.post(
            f"/api/v1/agents/{agent['id']}/runs",
            headers=admin_headers,
            json={"env": "DEV", "input": {}},
        )
    ).json()
    dropped = (
        await api_client.post(
            f"/api/v1/agents/{agent['id']}/runs",
            headers=admin_headers,
            json={"env": "DEV", "input": {}},
        )
    ).json()
    cancel = await api_client.post(f"/api/v1/runs/{dropped['run_id']}/cancel", headers=admin_headers)
    assert cancel.status_code == 200, cancel.text

    detail = await api_client.get(f"/api/v1/runs/{kept['run_id']}", headers=admin_headers)
    assert detail.status_code == 200, detail.text
    detail_body = detail.json()
    # 详情页据 kind 区分正式/预览，并用 agent_version_id 展示落库版本
    assert detail_body["kind"] == "INVOKE"
    assert detail_body["agent_version_id"] is not None

    pending = await api_client.get(
        "/api/v1/runs",
        headers=admin_headers,
        params={"status": "PENDING", "agent_id": agent["id"]},
    )
    assert pending.status_code == 200, pending.text
    pending_body = pending.json()
    assert pending_body["total"] == 1
    assert [item["run_id"] for item in pending_body["items"]] == [kept["run_id"]]

    cancelled = await api_client.get(
        "/api/v1/runs", headers=admin_headers, params={"status": "CANCELLED"}
    )
    assert cancelled.status_code == 200, cancelled.text
    cancelled_body = cancelled.json()
    assert cancelled_body["total"] == 1
    assert cancelled_body["items"][0]["status"] == "CANCELLED"
