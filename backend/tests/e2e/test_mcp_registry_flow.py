"""端到端验收：接入点 → 探活 → 批量导入 3 个工具 → 逐个授权 → 绑定 → 发布 → 调用。

与 `test_mcp_agent_flow.py` 的分工：那边验证「单个 MCP 工具的调用轨迹」，
这里验证「一个服务端的一批工具从登记到跑通」的完整治理链路。
"""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest

from agent_platform.contexts.execution.application.invocation_service import invocation_service
from agent_platform.contexts.execution.domain.ports import ModelRequest, ModelResponse, ToolCall
from tests.integration.agent_helpers import (
    create_agent,
    create_agent_version,
    create_model,
    create_prompt_version,
)
from tests.integration.conftest import TenantEnv
from tests.integration.mcp_server import local_multi_tool_server

PROD = "PROD"
REGISTRY_URL = "/api/v1/mcp-servers"


class OrderModel:
    """用导入来的工具作答：先发起 order_list，拿到结果后收尾。"""

    def __init__(self, *, tool_code: str) -> None:
        self.tool_code = tool_code
        self.requests: list[ModelRequest] = []

    async def chat(self, request: ModelRequest) -> ModelResponse:
        self.requests.append(request)
        if not any(message.role == "tool" for message in request.messages):
            return ModelResponse(
                content="",
                tool_calls=(
                    ToolCall(
                        id="call-registry-1",
                        name=self.tool_code,
                        arguments={"status": "open"},
                    ),
                ),
            )
        return ModelResponse(content="已按状态查询订单", input_tokens=9, output_tokens=5)


async def _publish(
    api_client: httpx.AsyncClient, headers: dict[str, str], agent_id: str, version_id: str
) -> None:
    response = await api_client.post(
        f"/api/v1/agents/{agent_id}/releases",
        headers=headers,
        json={"agent_version_id": version_id, "env": PROD},
    )
    assert response.status_code in (200, 201), response.text


async def test_registry_import_then_invoke(
    api_client: httpx.AsyncClient,
    tenant_env: TenantEnv,
    admin_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with local_multi_tool_server() as url:
        created = await api_client.post(
            REGISTRY_URL,
            headers=admin_headers,
            json={
                "code": f"order-{uuid.uuid4().hex[:6]}",
                "name": "订单域接入点",
                "transport": "streamable_http",
                "url": url,
                "auth": {"type": "none"},
                "timeout_s": 15,
            },
        )
        assert created.status_code == 201, created.text
        server_id = created.json()["id"]

        probe = await api_client.post(f"{REGISTRY_URL}/{server_id}/probe", headers=admin_headers)
        assert probe.status_code == 200, probe.text
        assert probe.json()["verdict"] == "OK"
        assert probe.json()["tool_count"] == 3

        imported = await api_client.post(
            f"{REGISTRY_URL}/{server_id}/import-tools",
            headers=admin_headers,
            json={
                "tools": [
                    {"remote_name": "list_orders", "code": "order_list"},
                    {"remote_name": "create_order", "code": "order_create"},
                    {"remote_name": "cancel_order", "code": "order_cancel"},
                ],
                "risk_level": "READ_ONLY",
            },
        )
        assert imported.status_code == 201, imported.text
        items = imported.json()
        assert [item["status"] for item in items] == ["created", "created", "created"]

        tool_version_ids: list[str] = []
        for item in items:
            assert item["tool_id"], item
            versions = await api_client.get(
                f"/api/v1/tools/{item['tool_id']}/versions", headers=admin_headers
            )
            tool_version_ids.append(versions.json()[0]["id"])
            granted = await api_client.post(
                f"/api/v1/tools/{item['tool_id']}/grant", headers=admin_headers
            )
            assert granted.status_code == 204, granted.text

        related = await api_client.get(f"{REGISTRY_URL}/{server_id}/tools", headers=admin_headers)
        assert related.status_code == 200, related.text
        assert len(related.json()) == 3
        assert all(entry["granted"] for entry in related.json())
        assert not any(entry["url_drift"] for entry in related.json())

        detail = await api_client.get(f"{REGISTRY_URL}/{server_id}", headers=admin_headers)
        assert detail.json()["tool_count"] == 3
        assert detail.json()["latest_probe"]["verdict"] == "OK"

        model = OrderModel(tool_code="order_list")

        async def factory(_actor: Any, _snapshot: dict[str, Any], _timeout_s: float) -> Any:
            return model

        monkeypatch.setattr(invocation_service, "_model_factory", factory)

        registered_model = await create_model(api_client, admin_headers)
        prompt = await create_prompt_version(api_client, admin_headers)
        agent = await create_agent(api_client, admin_headers)
        version = await create_agent_version(
            api_client,
            admin_headers,
            agent["id"],
            model_id=registered_model["id"],
            prompt_version_id=prompt["id"],
            tool_version_ids=tool_version_ids,
        )
        await _publish(api_client, admin_headers, agent["id"], version["id"])

        response = await api_client.post(
            f"/api/v1/agents/{agent['id']}/invoke",
            headers={**admin_headers, "X-Trace-Id": "mcp-registry-e2e"},
            json={"env": PROD, "input": {}},
        )
        assert response.status_code == 200, response.text
        run_id = response.json()["run_id"]
        trace = await api_client.get(f"/api/v1/runs/{run_id}/trace", headers=admin_headers)

    assert response.json()["status"] == "SUCCESS", response.text
    assert response.json()["output"] == "已按状态查询订单"

    entries = trace.json()["entries"]
    tool_entries = [entry for entry in entries if entry["type"] == "TOOL_CALL"]
    assert len(tool_entries) == 1, entries
    tool_entry = tool_entries[0]
    assert tool_entry["label"] == "order_list"
    assert tool_entry["status"] == "SUCCESS"
    # 轨迹里同时留下远端工具名与耗时，便于跨平台对账
    assert tool_entry["summary"]["response"]["remote_tool_name"] == "list_orders"
    assert tool_entry["latency_ms"] >= 0
    assert tool_entry["trace_id"] == "mcp-registry-e2e"
    assert len(model.requests) == 2
