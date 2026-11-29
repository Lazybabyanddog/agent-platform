"""MCP 接入点登记、探活与关联：仓库层语义 + HTTP 入口。"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import httpx
from sqlalchemy import func, select, text

from agent_platform.contexts.catalog.infrastructure.repositories import McpServerRepository
from agent_platform.contexts.catalog.infrastructure.tables import Tool, ToolVersion
from agent_platform.main import create_app
from agent_platform.shared.db import session_scope, system_session_scope
from tests.integration.conftest import TenantEnv
from tests.integration.mcp_server import local_mcp_server

REGISTRY_URL = "/api/v1/mcp-servers"


def _payload(*, code: str | None = None, **overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "code": code or f"srv-{uuid.uuid4().hex[:6]}",
        "name": "知识库接入点",
        "transport": "streamable_http",
        "url": "https://knowledge.example.com/mcp",
        "auth": {"type": "none"},
        "timeout_s": 10,
    }
    body.update(overrides)
    return body


async def _counts(tenant_id: uuid.UUID) -> tuple[int, int]:
    async with session_scope(tenant_id) as session:
        tools = await session.scalar(select(func.count()).select_from(Tool))
        versions = await session.scalar(select(func.count()).select_from(ToolVersion))
    return int(tools or 0), int(versions or 0)


async def _member_headers(
    api_client: httpx.AsyncClient, tenant_env: TenantEnv
) -> tuple[dict[str, str], str]:
    """注册一个只有 member 角色的账号：只读权限，不含 TOOL_MANAGE。"""
    email = f"member-{uuid.uuid4().hex[:8]}@example.com"
    password = "MemberPass123!"
    registered = await api_client.post(
        "/api/v1/auth/register",
        json={
            "tenant_code": tenant_env.tenant_code,
            "email": email,
            "password": password,
            "display_name": "Member",
        },
    )
    assert registered.status_code == 201, registered.text
    login = await api_client.post(
        "/api/v1/auth/login",
        json={"tenant_code": tenant_env.tenant_code, "email": email, "password": password},
    )
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['access_token']}"}, registered.json()["user_id"]


async def _purge_user(user_id: str) -> None:
    async with system_session_scope() as session:
        await session.execute(
            text("delete from platform.membership where user_id = :uid"), {"uid": user_id}
        )
        await session.execute(
            text("delete from platform.user_role where user_id = :uid"), {"uid": user_id}
        )
        await session.execute(
            text("delete from platform.user_account where id = :uid"), {"uid": user_id}
        )


# ------------------------------------------------------------------ 仓库层


async def test_code_is_released_after_soft_delete(tenant_env: TenantEnv) -> None:
    repo = McpServerRepository()
    code = f"demo-{uuid.uuid4().hex[:6]}"

    async with session_scope(tenant_env.tenant_id) as session:
        created = await repo.create(
            session,
            tenant_id=tenant_env.tenant_id,
            code=code,
            name="Demo",
            transport="streamable_http",
            url="https://knowledge.example.com/mcp",
            auth={"type": "none"},
            headers={},
            timeout_s=15,
        )
        created_id = created.id

    async with session_scope(tenant_env.tenant_id) as session:
        existing = await repo.by_code(session, tenant_id=tenant_env.tenant_id, code=code)
        assert existing is not None
        await repo.soft_delete(session, server=existing, now=datetime.now(UTC))

    # 墓碑行不再占用编码：同 code 可立即重建
    async with session_scope(tenant_env.tenant_id) as session:
        assert await repo.by_code(session, tenant_id=tenant_env.tenant_id, code=code) is None
        recreated = await repo.create(
            session,
            tenant_id=tenant_env.tenant_id,
            code=code,
            name="Demo again",
            transport="streamable_http",
            url="https://knowledge.example.com/mcp",
            auth={"type": "none"},
            headers={},
            timeout_s=15,
        )

    assert recreated.id != created_id


async def test_by_id_is_tenant_scoped(tenant_env: TenantEnv) -> None:
    repo = McpServerRepository()
    async with session_scope(tenant_env.tenant_id) as session:
        server = await repo.create(
            session,
            tenant_id=tenant_env.tenant_id,
            code=f"scoped-{uuid.uuid4().hex[:6]}",
            name="Scoped",
            transport="streamable_http",
            url="https://knowledge.example.com/mcp",
            auth={"type": "none"},
            headers={},
            timeout_s=15,
        )
        server_id = server.id

    other_tenant = uuid.uuid4()
    async with session_scope(other_tenant) as session:
        assert await repo.by_id(session, tenant_id=other_tenant, server_id=server_id) is None


# ------------------------------------------------------------------ 登记入口


async def test_create_and_read_back_mcp_server(
    api_client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    payload = _payload()
    created = await api_client.post(REGISTRY_URL, headers=admin_headers, json=payload)

    assert created.status_code == 201, created.text
    body = created.json()
    assert body["code"] == payload["code"]
    assert body["status"] == "ACTIVE"
    assert body["transport"] == "streamable_http"
    assert body["timeout_s"] == 10.0
    # 新建时还没有探活记录
    assert body["latest_probe"] is None
    assert body["tool_count"] == 0

    detail = await api_client.get(f"{REGISTRY_URL}/{body['id']}", headers=admin_headers)
    assert detail.status_code == 200
    assert detail.json()["code"] == payload["code"]

    listed = await api_client.get(REGISTRY_URL, headers=admin_headers)
    assert listed.status_code == 200
    assert any(item["id"] == body["id"] for item in listed.json())


async def test_duplicate_code_returns_409_on_code_field(
    api_client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    payload = _payload()
    assert (await api_client.post(REGISTRY_URL, headers=admin_headers, json=payload)).status_code == 201

    conflict = await api_client.post(REGISTRY_URL, headers=admin_headers, json=payload)

    assert conflict.status_code == 409, conflict.text
    error = conflict.json()["error"]
    assert error["code"] == "CONFLICT"
    assert error["details"][0]["field"] == "code"


async def test_code_is_reusable_after_delete(
    api_client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    payload = _payload()
    created = await api_client.post(REGISTRY_URL, headers=admin_headers, json=payload)
    assert created.status_code == 201, created.text
    old_id = created.json()["id"]

    deleted = await api_client.delete(f"{REGISTRY_URL}/{old_id}", headers=admin_headers)
    assert deleted.status_code == 204, deleted.text
    assert (await api_client.get(f"{REGISTRY_URL}/{old_id}", headers=admin_headers)).status_code == 404

    recreated = await api_client.post(REGISTRY_URL, headers=admin_headers, json=payload)
    assert recreated.status_code == 201, recreated.text
    assert recreated.json()["id"] != old_id


async def test_stdio_and_relative_url_are_rejected(
    api_client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    stdio = await api_client.post(
        REGISTRY_URL, headers=admin_headers, json=_payload(transport="stdio")
    )
    assert stdio.status_code == 422, stdio.text
    assert stdio.json()["error"]["details"][0]["field"] == "transport"

    relative = await api_client.post(
        REGISTRY_URL, headers=admin_headers, json=_payload(url="knowledge.example.com/mcp")
    )
    assert relative.status_code == 422, relative.text
    assert relative.json()["error"]["details"][0]["field"] == "url"


async def test_member_cannot_write(
    api_client: httpx.AsyncClient, tenant_env: TenantEnv, admin_headers: dict[str, str]
) -> None:
    created = await api_client.post(REGISTRY_URL, headers=admin_headers, json=_payload())
    assert created.status_code == 201, created.text
    server_id = created.json()["id"]

    member_headers, user_id = await _member_headers(api_client, tenant_env)
    try:
        forbidden_create = await api_client.post(
            REGISTRY_URL, headers=member_headers, json=_payload()
        )
        assert forbidden_create.status_code == 403, forbidden_create.text

        # 只读用户仍可读列表与详情
        assert (await api_client.get(REGISTRY_URL, headers=member_headers)).status_code == 200
        assert (
            await api_client.get(f"{REGISTRY_URL}/{server_id}", headers=member_headers)
        ).status_code == 200

        assert (
            await api_client.patch(
                f"{REGISTRY_URL}/{server_id}", headers=member_headers, json={"name": "x"}
            )
        ).status_code == 403
        assert (
            await api_client.delete(f"{REGISTRY_URL}/{server_id}", headers=member_headers)
        ).status_code == 403
        assert (
            await api_client.post(
                f"{REGISTRY_URL}/{server_id}/probe", headers=member_headers
            )
        ).status_code == 403
    finally:
        await _purge_user(user_id)


# ------------------------------------------------------------------ 探活


async def test_probe_records_conclusion_without_touching_tools(
    api_client: httpx.AsyncClient, tenant_env: TenantEnv, admin_headers: dict[str, str]
) -> None:
    with local_mcp_server() as url:
        created = await api_client.post(
            REGISTRY_URL, headers=admin_headers, json=_payload(url=url, timeout_s=10)
        )
        assert created.status_code == 201, created.text
        server_id = created.json()["id"]

        before = await _counts(tenant_env.tenant_id)
        probe = await api_client.post(f"{REGISTRY_URL}/{server_id}/probe", headers=admin_headers)
        after = await _counts(tenant_env.tenant_id)

    assert probe.status_code == 200, probe.text
    body = probe.json()
    assert body["verdict"] == "OK"
    assert body["tool_count"] == 1
    assert body["error_summary"] is None
    assert body["latency_ms"] >= 0
    # 探活只读：不建工具、不出版本
    assert after == before

    detail = await api_client.get(f"{REGISTRY_URL}/{server_id}", headers=admin_headers)
    assert detail.json()["status"] == "ACTIVE"
    assert detail.json()["latest_probe"]["verdict"] == "OK"
    assert detail.json()["latest_probe"]["tool_count"] == 1


async def test_probe_failure_does_not_change_status(
    api_client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    created = await api_client.post(
        REGISTRY_URL,
        headers=admin_headers,
        json=_payload(url="http://127.0.0.1:1/mcp", timeout_s=3),
    )
    assert created.status_code == 201, created.text
    server_id = created.json()["id"]

    probe = await api_client.post(f"{REGISTRY_URL}/{server_id}/probe", headers=admin_headers)

    assert probe.status_code == 200, probe.text
    body = probe.json()
    assert body["verdict"] == "MCP_PROBE_UNREACHABLE"
    assert body["tool_count"] == 0
    assert body["error_summary"]

    detail = await api_client.get(f"{REGISTRY_URL}/{server_id}", headers=admin_headers)
    assert detail.json()["status"] == "ACTIVE"
    assert detail.json()["latest_probe"]["verdict"] == "MCP_PROBE_UNREACHABLE"


# ------------------------------------------------------------------ 契约导出


def test_openapi_exposes_registry_paths() -> None:
    paths = create_app().openapi()["paths"]

    assert "/api/v1/mcp-servers" in paths
    assert "/api/v1/mcp-servers/{server_id}" in paths
    assert "/api/v1/mcp-servers/{server_id}/probe" in paths
    assert "/api/v1/mcp-servers/{server_id}/import-tools" in paths
    assert "/api/v1/mcp-servers/{server_id}/tools" in paths
