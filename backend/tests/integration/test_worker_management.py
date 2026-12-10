"""Worker 池查询与运行列表增强。

覆盖：平台管理员访问边界、池级汇总口径、运行列表的 Worker 归属与 Token 汇总、
按运行标识搜索与时间范围过滤。
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text

from agent_platform.contexts.execution.application.invocation_service import invocation_service
from agent_platform.contexts.execution.domain.enums import WorkerStatus
from agent_platform.contexts.execution.domain.ports import ModelRequest, ModelResponse
from agent_platform.shared.db import system_session_scope
from tests.integration.agent_helpers import (
    create_agent,
    create_agent_version,
    create_model,
    create_prompt_version,
)
from tests.integration.conftest import TenantEnv


class OkModel:
    async def chat(self, request: ModelRequest) -> ModelResponse:
        del request
        return ModelResponse(content="ok", input_tokens=7, output_tokens=5)


def use_model(monkeypatch: pytest.MonkeyPatch, model) -> None:
    async def factory(actor, snapshot, timeout_s):
        return model

    monkeypatch.setattr(invocation_service, "_model_factory", factory)


async def _published_agent(api_client, headers: dict[str, str]) -> dict:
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
    released = await api_client.post(
        f"/api/v1/agents/{agent['id']}/releases",
        headers=headers,
        json={"agent_version_id": version["id"], "env": "DEV"},
    )
    assert released.status_code == 201, released.text
    return agent


async def _insert_worker(
    *, worker_id: str, status: WorkerStatus, running_count: int, cpu: float | None
) -> None:
    now = datetime.now(UTC)
    async with system_session_scope() as session:
        await session.execute(
            text(
                "insert into execution.worker_instance "
                "(id, worker_id, hostname, status, max_concurrency, running_count, "
                " cpu_usage, memory_usage, last_heartbeat, created_at) "
                "values (:id, :wid, :host, :status, 4, :running, :cpu, NULL, :hb, :hb)"
            ),
            {
                "id": uuid.uuid4(),
                "wid": worker_id,
                "host": f"{worker_id}.local",
                "status": status.value,
                "running": running_count,
                "cpu": cpu,
                "hb": now,
            },
        )


async def _delete_workers(worker_ids: list[str]) -> None:
    async with system_session_scope() as session:
        await session.execute(
            text("delete from execution.worker_instance where worker_id = any(:ids)"),
            {"ids": worker_ids},
        )


async def test_login_returns_roles(api_client, tenant_env: TenantEnv) -> None:
    response = await api_client.post(
        "/api/v1/auth/login",
        json={
            "tenant_code": tenant_env.tenant_code,
            "email": tenant_env.email,
            "password": tenant_env.password,
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["roles"] == ["tenant_admin"]
    me = await api_client.get(
        "/api/v1/auth/me", headers={"Authorization": f"Bearer {body['access_token']}"}
    )
    assert me.status_code == 200, me.text
    assert me.json()["roles"] == body["roles"]


async def test_worker_list_requires_platform_admin(
    api_client, admin_headers: dict[str, str], platform_admin_headers: dict[str, str]
) -> None:
    denied = await api_client.get("/api/v1/workers", headers=admin_headers)
    assert denied.status_code == 403, denied.text
    assert "worker" not in denied.text.lower() or denied.json()["error"]["code"] == "FORBIDDEN"

    allowed = await api_client.get("/api/v1/workers", headers=platform_admin_headers)
    assert allowed.status_code == 200, allowed.text


async def test_worker_summary_matches_instances(
    api_client, platform_admin_headers: dict[str, str]
) -> None:
    suffix = uuid.uuid4().hex[:6]
    busy_id = f"test-busy-{suffix}"
    idle_id = f"test-offline-{suffix}"
    await _insert_worker(worker_id=busy_id, status=WorkerStatus.ONLINE, running_count=2, cpu=12.5)
    await _insert_worker(
        worker_id=idle_id, status=WorkerStatus.OFFLINE, running_count=0, cpu=None
    )
    try:
        response = await api_client.get("/api/v1/workers", headers=platform_admin_headers)
        assert response.status_code == 200, response.text
        body = response.json()
        instances = {item["worker_id"]: item for item in body["instances"]}

        assert instances[busy_id]["status"] == "ONLINE"
        assert instances[busy_id]["running_count"] == 2
        assert instances[busy_id]["cpu_usage"] == pytest.approx(12.5)
        assert instances[busy_id]["cpu_usage"] is not None
        # 采样缺失保持 null，不能变成 0
        assert instances[idle_id]["cpu_usage"] is None
        assert instances[idle_id]["status"] == "OFFLINE"

        summary = body["summary"]
        assert summary["total"] == len(body["instances"])
        assert summary["online"] + summary["offline"] == summary["total"]
        assert summary["running"] == sum(item["running_count"] for item in body["instances"])
        assert summary["offline"] == sum(
            1 for item in body["instances"] if item["status"] == "OFFLINE"
        )
        assert body["stale_after_s"] >= 1
    finally:
        await _delete_workers([busy_id, idle_id])


async def test_run_list_includes_tokens_and_supports_search(
    api_client, admin_headers: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    agent = await _published_agent(api_client, admin_headers)
    use_model(monkeypatch, OkModel())
    invoked = await api_client.post(
        f"/api/v1/agents/{agent['id']}/invoke",
        headers=admin_headers,
        json={"env": "DEV", "input": {}},
    )
    assert invoked.status_code == 200, invoked.text
    run_id = invoked.json()["run_id"]

    page = await api_client.get(
        "/api/v1/runs", headers=admin_headers, params={"agent_id": agent["id"]}
    )
    assert page.status_code == 200, page.text
    items = page.json()["items"]
    assert len(items) == 1
    item = items[0]
    assert item["input_tokens"] == 7
    assert item["output_tokens"] == 5
    # 同步调用没有 Worker 归属，保持 null 由前端显示占位符
    assert item["worker_id"] is None

    hit = await api_client.get("/api/v1/runs", headers=admin_headers, params={"q": run_id[:8]})
    assert hit.status_code == 200, hit.text
    assert [row["run_id"] for row in hit.json()["items"]] == [run_id]

    hyphenless = await api_client.get(
        "/api/v1/runs", headers=admin_headers, params={"q": run_id.replace("-", "")[8:16]}
    )
    assert hyphenless.json()["total"] == 1

    miss = await api_client.get("/api/v1/runs", headers=admin_headers, params={"q": "ffffffff"})
    assert miss.json()["total"] == 0


async def test_run_list_time_range_filters(
    api_client, admin_headers: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    agent = await _published_agent(api_client, admin_headers)
    use_model(monkeypatch, OkModel())
    invoked = await api_client.post(
        f"/api/v1/agents/{agent['id']}/invoke",
        headers=admin_headers,
        json={"env": "DEV", "input": {}},
    )
    assert invoked.status_code == 200, invoked.text

    now = datetime.now(UTC)
    excluded = await api_client.get(
        "/api/v1/runs",
        headers=admin_headers,
        params={
            "agent_id": agent["id"],
            "start": (now - timedelta(days=2)).isoformat(),
            "end": (now - timedelta(days=1)).isoformat(),
        },
    )
    assert excluded.status_code == 200, excluded.text
    assert excluded.json()["total"] == 0

    included = await api_client.get(
        "/api/v1/runs",
        headers=admin_headers,
        params={
            "agent_id": agent["id"],
            "start": (now - timedelta(hours=1)).isoformat(),
            "end": (now + timedelta(hours=1)).isoformat(),
        },
    )
    assert included.json()["total"] == 1
