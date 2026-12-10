"""指标趋势：小时桶聚合写入，趋势接口只读预聚合结果。"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from agent_platform.contexts.execution.application.invocation_service import invocation_service
from agent_platform.contexts.execution.domain.enums import ModelErrorCode
from agent_platform.contexts.execution.domain.ports import (
    ModelPortError,
    ModelRequest,
    ModelResponse,
)
from agent_platform.contexts.insight.application.metrics_aggregation_service import (
    metrics_aggregation_service,
)
from agent_platform.contexts.insight.infrastructure.repositories import RunMetricBucketRepository
from agent_platform.shared.db import session_scope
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
        return ModelResponse(content="done", input_tokens=7, output_tokens=3)


class FailingModel:
    async def chat(self, request: ModelRequest) -> ModelResponse:
        del request
        raise ModelPortError(ModelErrorCode.RATE_LIMITED, "slow down")


def _use_model(monkeypatch: pytest.MonkeyPatch, model) -> None:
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


async def test_trend_reads_preaggregated_buckets(
    api_client,
    tenant_env: TenantEnv,
    admin_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agent = await _published_agent(api_client, admin_headers)
    agent_id = uuid.UUID(agent["id"])

    _use_model(monkeypatch, OkModel())
    ok = await api_client.post(
        f"/api/v1/agents/{agent['id']}/invoke",
        headers=admin_headers,
        json={"env": "DEV", "input": {}},
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["status"] == "SUCCESS"

    _use_model(monkeypatch, FailingModel())
    failed = await api_client.post(
        f"/api/v1/agents/{agent['id']}/invoke",
        headers=admin_headers,
        json={"env": "DEV", "input": {}},
    )
    assert failed.status_code == 200, failed.text
    assert failed.json()["status"] == "FAILED"

    # 在途运行（PENDING，无 Worker 消费）不进桶，也不拉低桶内成功率
    pending = await api_client.post(
        f"/api/v1/agents/{agent['id']}/runs",
        headers=admin_headers,
        json={"env": "DEV", "input": {}},
    )
    assert pending.status_code == 200, pending.text
    assert pending.json()["status"] == "PENDING"

    now = datetime.now(UTC)
    window_start = now - timedelta(hours=2)
    window_end = now + timedelta(hours=1)

    written = await metrics_aggregation_service.aggregate(
        tenant_id=tenant_env.tenant_id, start=window_start, end=window_end
    )
    assert written >= 1

    async with session_scope(tenant_env.tenant_id) as session:
        before = await RunMetricBucketRepository().list_buckets(
            session,
            tenant_id=tenant_env.tenant_id,
            agent_id=agent_id,
            start=window_start,
            end=window_end,
        )

    # 重跑聚合：按桶覆盖，不产生重复行
    await metrics_aggregation_service.aggregate(
        tenant_id=tenant_env.tenant_id, start=window_start, end=window_end
    )
    async with session_scope(tenant_env.tenant_id) as session:
        after = await RunMetricBucketRepository().list_buckets(
            session,
            tenant_id=tenant_env.tenant_id,
            agent_id=agent_id,
            start=window_start,
            end=window_end,
        )

    assert len(before) == len(after) == 1
    bucket = after[0]
    assert (bucket.total, bucket.succeeded, bucket.failed) == (2, 1, 1)
    assert bucket.input_tokens >= 7
    assert bucket.output_tokens >= 3
    assert bucket.p95_latency_ms is not None

    trend = await api_client.get(
        "/api/v1/metrics/runs/trend",
        headers=admin_headers,
        params={
            "agent_id": agent["id"],
            "start": window_start.isoformat(),
            "end": window_end.isoformat(),
        },
    )
    assert trend.status_code == 200, trend.text
    body = trend.json()

    assert body["bucket_minutes"] == 60
    # 连续补齐：窗口内每个小时都有点
    assert len(body["points"]) == 4
    current = next(
        point
        for point in body["points"]
        if point["bucket_start"].startswith(
            bucket.bucket_start.astimezone(UTC).strftime("%Y-%m-%dT%H")
        )
    )
    assert current["total"] == 2
    assert current["succeeded"] == 1
    assert current["failed"] == 1
    assert current["success_rate"] == 0.5
    assert current["input_tokens"] >= 7
    assert current["p95_latency_ms"] is not None


async def test_trend_rejects_empty_window(
    api_client, admin_headers: dict[str, str]
) -> None:
    moment = datetime.now(UTC).isoformat()
    trend = await api_client.get(
        "/api/v1/metrics/runs/trend",
        headers=admin_headers,
        params={"start": moment, "end": moment},
    )
    assert trend.status_code == 422
