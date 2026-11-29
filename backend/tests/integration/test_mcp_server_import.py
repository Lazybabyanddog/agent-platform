"""从接入点批量导入工具：契约来源、幂等、上限与关联可见性。"""

from __future__ import annotations

import uuid
from typing import Any

import httpx
from sqlalchemy import func, select

from agent_platform.contexts.catalog.infrastructure.tables import Tool, ToolGrant, ToolVersion
from agent_platform.shared.db import session_scope
from tests.integration.conftest import TenantEnv
from tests.integration.mcp_server import local_multi_tool_server

REGISTRY_URL = "/api/v1/mcp-servers"


async def _create_server(
    api_client: httpx.AsyncClient, headers: dict[str, str], *, url: str
) -> dict[str, Any]:
    response = await api_client.post(
        REGISTRY_URL,
        headers=headers,
        json={
            "code": f"srv-{uuid.uuid4().hex[:6]}",
            "name": "订单域接入点",
            "transport": "streamable_http",
            "url": url,
            "auth": {"type": "none"},
            "timeout_s": 15,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _remote_tools(
    api_client: httpx.AsyncClient, headers: dict[str, str], *, url: str
) -> dict[str, Any]:
    probe = await api_client.post(
        "/api/v1/tools/probe-mcp",
        headers=headers,
        json={"transport": "streamable_http", "url": url, "timeout_s": 15},
    )
    assert probe.status_code == 200, probe.text
    return {tool["name"]: tool for tool in probe.json()["tools"]}


async def _tool_counts(tenant_id: uuid.UUID) -> tuple[int, int]:
    async with session_scope(tenant_id) as session:
        tools = await session.scalar(select(func.count()).select_from(Tool))
        versions = await session.scalar(select(func.count()).select_from(ToolVersion))
    return int(tools or 0), int(versions or 0)


async def test_import_creates_self_sufficient_tool_contracts(
    api_client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    with local_multi_tool_server() as url:
        remote = await _remote_tools(api_client, admin_headers, url=url)
        server = await _create_server(api_client, admin_headers, url=url)

        response = await api_client.post(
            f"{REGISTRY_URL}/{server['id']}/import-tools",
            headers=admin_headers,
            json={
                "tools": [
                    {"remote_name": "list_orders", "code": "order_list"},
                    {"remote_name": "create_order", "code": "order_create"},
                ],
                "risk_level": "WRITE",
            },
        )

    assert response.status_code == 201, response.text
    results = response.json()
    assert [item["status"] for item in results] == ["created", "created"]
    assert [item["remote_name"] for item in results] == ["list_orders", "create_order"]

    for item in results:
        detail = await api_client.get(f"/api/v1/tools/{item['tool_id']}", headers=admin_headers)
        assert detail.status_code == 200, detail.text
        assert detail.json()["type"] == "MCP"
        # 导入即产生首个版本
        assert detail.json()["latest_version_no"] == 1
        assert detail.json()["risk_level"] == "WRITE"

        versions = await api_client.get(
            f"/api/v1/tools/{item['tool_id']}/versions", headers=admin_headers
        )
        spec = versions.json()[0]["spec"]
        assert spec["url"] == url
        assert spec["transport"] == "streamable_http"
        assert spec["timeout_s"] == 15.0
        assert spec["tool_name"] == item["remote_name"]
        # Schema 来自服务端现取的远端清单，不是客户端回传
        assert spec["input_schema"] == remote[item["remote_name"]]["input_schema"]


async def test_conflict_is_skipped_without_touching_existing_tool(
    api_client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    with local_multi_tool_server() as url:
        server = await _create_server(api_client, admin_headers, url=url)
        first = await api_client.post(
            f"{REGISTRY_URL}/{server['id']}/import-tools",
            headers=admin_headers,
            json={"tools": [{"remote_name": "list_orders", "code": "order_list"}]},
        )
        assert first.status_code == 201, first.text
        tool_id = first.json()[0]["tool_id"]

        before = await api_client.get(f"/api/v1/tools/{tool_id}/versions", headers=admin_headers)
        before_versions = before.json()

        second = await api_client.post(
            f"{REGISTRY_URL}/{server['id']}/import-tools",
            headers=admin_headers,
            json={
                "tools": [
                    {"remote_name": "list_orders", "code": "order_list"},
                    {"remote_name": "cancel_order", "code": "order_cancel"},
                ]
            },
        )

    assert second.status_code == 201, second.text
    results = second.json()
    assert results[0]["status"] == "skipped"
    assert results[0]["reason"] and "already exists" in results[0]["reason"]
    assert results[1]["status"] == "created"

    after = await api_client.get(f"/api/v1/tools/{tool_id}/versions", headers=admin_headers)
    # 跳过不覆盖：既有工具与其版本一字未改
    assert after.json() == before_versions


async def test_unknown_remote_tool_fails_with_reason(
    api_client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    with local_multi_tool_server() as url:
        server = await _create_server(api_client, admin_headers, url=url)
        response = await api_client.post(
            f"{REGISTRY_URL}/{server['id']}/import-tools",
            headers=admin_headers,
            json={
                "tools": [
                    {"remote_name": "list_orders", "code": "order_list"},
                    {"remote_name": "delete_everything", "code": "order_delete"},
                ]
            },
        )

    assert response.status_code == 201, response.text
    results = {item["remote_name"]: item for item in response.json()}
    assert set(results) == {"list_orders", "delete_everything"}
    assert results["list_orders"]["status"] == "created"
    assert results["delete_everything"]["status"] == "failed"
    assert "no longer declares" in results["delete_everything"]["reason"]


async def test_batch_over_limit_is_rejected_without_writes(
    api_client: httpx.AsyncClient, tenant_env: TenantEnv, admin_headers: dict[str, str]
) -> None:
    with local_multi_tool_server() as url:
        server = await _create_server(api_client, admin_headers, url=url)
        before = await _tool_counts(tenant_env.tenant_id)

        response = await api_client.post(
            f"{REGISTRY_URL}/{server['id']}/import-tools",
            headers=admin_headers,
            json={
                "tools": [
                    {"remote_name": "list_orders", "code": f"bulk_{index}"} for index in range(51)
                ]
            },
        )

        after = await _tool_counts(tenant_env.tenant_id)

    # design D7 指定 ValidationFailedError，该错误在本仓库映射为 422
    assert response.status_code == 422, response.text
    error = response.json()["error"]
    assert error["details"][0]["field"] == "tools"
    assert "50" in error["details"][0]["reason"]
    assert after == before


async def test_imported_tools_need_grant_before_execution(
    api_client: httpx.AsyncClient, tenant_env: TenantEnv, admin_headers: dict[str, str]
) -> None:
    with local_multi_tool_server() as url:
        server = await _create_server(api_client, admin_headers, url=url)
        imported = await api_client.post(
            f"{REGISTRY_URL}/{server['id']}/import-tools",
            headers=admin_headers,
            json={"tools": [{"remote_name": "list_orders", "code": "order_list"}]},
        )
        assert imported.status_code == 201, imported.text
        tool_id = imported.json()[0]["tool_id"]

        detail = await api_client.get(f"/api/v1/tools/{tool_id}", headers=admin_headers)
        assert detail.json()["status"] == "ACTIVE"
        assert detail.json()["granted"] is False

        async with session_scope(tenant_env.tenant_id) as session:
            grants = await session.scalar(select(func.count()).select_from(ToolGrant))
        assert int(grants or 0) == 0

        versions = await api_client.get(f"/api/v1/tools/{tool_id}/versions", headers=admin_headers)
        version_id = versions.json()[0]["id"]

        blocked = await api_client.post(
            f"/api/v1/tool-versions/{version_id}/execute",
            headers=admin_headers,
            json={"arguments": {"status": "open"}},
        )
        assert blocked.status_code == 409, blocked.text
        assert blocked.json()["error"]["code"] == "RESOURCE_UNAVAILABLE"

        granted = await api_client.post(f"/api/v1/tools/{tool_id}/grant", headers=admin_headers)
        assert granted.status_code == 204, granted.text

        allowed = await api_client.post(
            f"/api/v1/tool-versions/{version_id}/execute",
            headers=admin_headers,
            json={"arguments": {"status": "open"}},
        )

    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["status"] == "SUCCESS"


async def test_url_drift_is_reported_without_rewriting_versions(
    api_client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    with local_multi_tool_server() as url:
        server = await _create_server(api_client, admin_headers, url=url)
        imported = await api_client.post(
            f"{REGISTRY_URL}/{server['id']}/import-tools",
            headers=admin_headers,
            json={"tools": [{"remote_name": "list_orders", "code": "order_list"}]},
        )
        assert imported.status_code == 201, imported.text
        tool_id = imported.json()[0]["tool_id"]

        initial = await api_client.get(f"{REGISTRY_URL}/{server['id']}/tools", headers=admin_headers)
        assert initial.status_code == 200, initial.text
        entry = initial.json()[0]
        assert entry["remote_name"] == "list_orders"
        assert entry["granted"] is False
        assert entry["risk_level"] == "READ_ONLY"
        assert entry["url_drift"] is False

        versions = await api_client.get(f"/api/v1/tools/{tool_id}/versions", headers=admin_headers)
        original_spec = versions.json()[0]["spec"]
        moved = await api_client.post(
            f"/api/v1/tools/{tool_id}/versions",
            headers=admin_headers,
            json={"spec": {**original_spec, "url": "https://other.example.com/mcp"}},
        )
        assert moved.status_code == 201, moved.text

        drifted = await api_client.get(f"{REGISTRY_URL}/{server['id']}/tools", headers=admin_headers)

        versions_after = await api_client.get(
            f"/api/v1/tools/{tool_id}/versions", headers=admin_headers
        )

    assert drifted.json()[0]["url_drift"] is True
    assert drifted.json()[0]["latest_version_no"] == 2
    # 只提示，不改版本：v1 仍是导入时的那份契约
    assert versions_after.json()[1]["spec"] == original_spec
