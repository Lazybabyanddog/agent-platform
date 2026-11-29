"""platform 上下文接口的集成测试：认证、API Key、凭据、审计。"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta

import jwt
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from agent_platform.settings import get_settings
from agent_platform.shared.db import session_scope, system_session_scope
from agent_platform.shared.security import decrypt_secret
from tests.integration.conftest import TenantEnv

pytestmark = pytest.mark.usefixtures("tenant_env")


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def test_login_returns_token_and_identity(
    api_client, tenant_env: TenantEnv, admin_headers: dict[str, str]
) -> None:
    me = await api_client.get("/api/v1/auth/me", headers=admin_headers)
    assert me.status_code == 200, me.text
    body = me.json()
    assert body["tenant_id"] == str(tenant_env.tenant_id)
    assert body["actor_id"] == str(tenant_env.user_id)
    assert "tenant_admin" in body["roles"]
    assert "agent:publish" in body["permissions"]


async def test_wrong_password_is_rejected_and_audited(
    api_client, tenant_env: TenantEnv
) -> None:
    response = await api_client.post(
        "/api/v1/auth/login",
        json={
            "tenant_code": tenant_env.tenant_code,
            "email": tenant_env.email,
            "password": "definitely-wrong",
        },
    )
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "UNAUTHORIZED"

    async with system_session_scope() as session:
        count = await session.scalar(
            text(
                "select count(*) from platform.audit_log "
                "where tenant_id = :tid and action = 'auth.login_failed' and result = 'FAILURE'"
            ),
            {"tid": tenant_env.tenant_id},
        )
    assert count >= 1


async def test_expired_token_is_rejected(api_client, tenant_env: TenantEnv) -> None:
    settings = get_settings()
    now = datetime.now(UTC) - timedelta(hours=2)
    token = jwt.encode(
        {
            "sub": str(tenant_env.user_id),
            "tid": str(tenant_env.tenant_id),
            "typ": "USER",
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(minutes=1)).timestamp()),
        },
        settings.jwt_secret,
        algorithm=settings.jwt_algorithm,
    )
    response = await api_client.get("/api/v1/auth/me", headers=_bearer(token))
    assert response.status_code == 401


async def test_disabled_user_is_rejected(
    api_client, tenant_env: TenantEnv
) -> None:
    async with system_session_scope() as session:
        await session.execute(
            text("update platform.user_account set status = 'DISABLED' where id = :uid"),
            {"uid": tenant_env.user_id},
        )
    response = await api_client.post(
        "/api/v1/auth/login",
        json={
            "tenant_code": tenant_env.tenant_code,
            "email": tenant_env.email,
            "password": tenant_env.password,
        },
    )
    assert response.status_code == 401


async def test_api_key_plaintext_appears_once_and_disable_takes_effect(
    api_client, tenant_env: TenantEnv, admin_headers: dict[str, str]
) -> None:
    created = await api_client.post(
        "/api/v1/api-keys",
        headers=admin_headers,
        json={"name": "ci", "scopes": ["run:read"]},
    )
    assert created.status_code == 201, created.text
    payload = created.json()
    plaintext = payload["secret"]
    assert plaintext.startswith("ap_")
    key_id = payload["id"]

    listed = await api_client.get("/api/v1/api-keys", headers=admin_headers)
    assert listed.status_code == 200
    assert "secret" not in json.dumps(listed.json())

    working = await api_client.get("/api/v1/auth/me", headers={"Authorization": f"ApiKey {plaintext}"})
    assert working.status_code == 200
    assert working.json()["actor_type"] == "API_KEY"

    disabled = await api_client.delete(f"/api/v1/api-keys/{key_id}", headers=admin_headers)
    assert disabled.status_code == 204

    rejected = await api_client.get("/api/v1/auth/me", headers={"Authorization": f"ApiKey {plaintext}"})
    assert rejected.status_code == 401


async def test_api_key_scope_outside_is_forbidden(
    api_client, admin_headers: dict[str, str]
) -> None:
    created = await api_client.post(
        "/api/v1/api-keys",
        headers=admin_headers,
        json={"name": "reader", "scopes": ["run:read"]},
    )
    plaintext = created.json()["secret"]

    response = await api_client.get(
        "/api/v1/audit-logs", headers={"X-API-Key": plaintext}
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "FORBIDDEN"


async def test_secret_is_masked_everywhere(
    api_client, tenant_env: TenantEnv, admin_headers: dict[str, str]
) -> None:
    value = "sk-live-very-secret-value-0001"
    created = await api_client.post(
        "/api/v1/secrets",
        headers=admin_headers,
        json={"code": "openai", "name": "openai", "category": "llm", "value": value},
    )
    assert created.status_code == 201, created.text
    assert value not in created.text
    assert created.json()["masked"] == "********"
    assert created.json()["code"] == "openai"
    assert created.json()["category"] == "llm"

    listed = await api_client.get("/api/v1/secrets", headers=admin_headers)
    assert value not in listed.text

    rotated = await api_client.post(
        f"/api/v1/secrets/{created.json()['id']}/rotate",
        headers=admin_headers,
        json={"value": "sk-live-rotated-0002"},
    )
    assert rotated.status_code == 200
    assert rotated.json()["key_version"] == 2
    assert "sk-live-rotated-0002" not in rotated.text

    async with session_scope(tenant_env.tenant_id) as session:
        ciphertext = await session.scalar(
            text("select ciphertext from platform.secret_ref where name = 'openai'")
        )
    assert value not in ciphertext
    assert decrypt_secret(ciphertext) == "sk-live-rotated-0002"

    async with system_session_scope() as session:
        detail = await session.scalar(
            text(
                "select coalesce(string_agg(detail::text, ' '), '') from platform.audit_log "
                "where tenant_id = :tid and resource_type = 'secret'"
            ),
            {"tid": tenant_env.tenant_id},
        )
    assert value not in (detail or "")


async def _create_secret(
    api_client,
    headers: dict[str, str],
    *,
    code: str,
    category: str = "llm",
) -> dict:
    response = await api_client.post(
        "/api/v1/secrets",
        headers=headers,
        json={
            "code": code,
            "name": f"{code}-display",
            "category": category,
            "value": f"sk-{uuid.uuid4().hex[:12]}",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


async def test_secret_code_and_name_are_unique_and_rotate_accepts_code(
    api_client, tenant_env: TenantEnv, admin_headers: dict[str, str]
) -> None:
    code = f"dup-{uuid.uuid4().hex[:6]}"
    await _create_secret(api_client, admin_headers, code=code)

    duplicate_code = await api_client.post(
        "/api/v1/secrets",
        headers=admin_headers,
        json={"code": code, "name": "another", "category": "llm", "value": "sk-x"},
    )
    assert duplicate_code.status_code == 409, duplicate_code.text
    assert duplicate_code.json()["error"]["details"][0]["field"] == "code"

    duplicate_name = await api_client.post(
        "/api/v1/secrets",
        headers=admin_headers,
        json={
            "code": f"other-{uuid.uuid4().hex[:6]}",
            "name": f"{code}-display",
            "category": "llm",
            "value": "sk-x",
        },
    )
    assert duplicate_name.status_code == 409, duplicate_name.text
    assert duplicate_name.json()["error"]["details"][0]["field"] == "name"

    # 引用入口统一用 code：轮换与停用都按编码解析
    rotated = await api_client.post(
        f"/api/v1/secrets/{code}/rotate", headers=admin_headers, json={"value": "sk-rotated"}
    )
    assert rotated.status_code == 200, rotated.text
    assert rotated.json()["key_version"] == 2
    assert rotated.json()["code"] == code

    disabled = await api_client.delete(f"/api/v1/secrets/{code}", headers=admin_headers)
    assert disabled.status_code == 204


async def test_secret_list_filters_by_category(
    api_client, tenant_env: TenantEnv, admin_headers: dict[str, str]
) -> None:
    llm_code = f"llm-{uuid.uuid4().hex[:6]}"
    mcp_code = f"mcp-{uuid.uuid4().hex[:6]}"
    await _create_secret(api_client, admin_headers, code=llm_code, category="llm")
    await _create_secret(api_client, admin_headers, code=mcp_code, category="mcp")

    only_mcp = await api_client.get("/api/v1/secrets?category=mcp", headers=admin_headers)
    assert only_mcp.status_code == 200, only_mcp.text
    codes = {item["code"] for item in only_mcp.json()["items"]}
    assert mcp_code in codes
    assert llm_code not in codes


async def test_secret_usages_lists_provider_and_tool_references(
    api_client, tenant_env: TenantEnv, admin_headers: dict[str, str]
) -> None:
    llm_code = f"used-{uuid.uuid4().hex[:6]}"
    llm_secret = await _create_secret(api_client, admin_headers, code=llm_code, category="llm")

    provider = await api_client.post(
        "/api/v1/model-providers",
        headers=admin_headers,
        json={
            "name": "with-secret",
            "base_url": "https://upstream.example/v1",
            "secret_code": llm_code,
        },
    )
    assert provider.status_code == 201, provider.text

    llm_usages = await api_client.get(
        f"/api/v1/secrets/{llm_code}/usages", headers=admin_headers
    )
    assert llm_usages.status_code == 200, llm_usages.text
    llm_body = llm_usages.json()
    assert llm_body["id"] == llm_secret["id"]
    assert [item["name"] for item in llm_body["providers"]] == ["with-secret"]
    assert llm_body["tool_versions"] == []
    assert llm_body["total"] == 1

    mcp_code = f"used-{uuid.uuid4().hex[:6]}"
    await _create_secret(api_client, admin_headers, code=mcp_code, category="mcp")
    tool = await api_client.post(
        "/api/v1/tools",
        headers=admin_headers,
        json={
            "code": f"tool-{uuid.uuid4().hex[:6]}",
            "name": "Referenced",
            "spec": {
                "method": "POST",
                "url": "https://tools.local/echo",
                "auth": {"type": "bearer", "secret_code": mcp_code},
            },
        },
    )
    assert tool.status_code == 201, tool.text

    tool_usages = await api_client.get(
        f"/api/v1/secrets/{mcp_code}/usages", headers=admin_headers
    )
    assert tool_usages.status_code == 200, tool_usages.text
    tool_body = tool_usages.json()
    assert tool_body["providers"] == []
    assert len(tool_body["tool_versions"]) == 1
    assert tool_body["tool_versions"][0]["tool_code"] == tool.json()["code"]
    assert tool_body["tool_versions"][0]["is_latest"] is True
    assert tool_body["total"] == 1

    missing = await api_client.get("/api/v1/secrets/nope/usages", headers=admin_headers)
    assert missing.status_code == 404


async def test_secret_category_change_is_blocked_by_references(
    api_client, tenant_env: TenantEnv, admin_headers: dict[str, str]
) -> None:
    code = f"switch-{uuid.uuid4().hex[:6]}"
    await _create_secret(api_client, admin_headers, code=code, category="llm")
    provider = await api_client.post(
        "/api/v1/model-providers",
        headers=admin_headers,
        json={
            "name": "pinned-llm",
            "base_url": "https://upstream.example/v1",
            "secret_code": code,
        },
    )
    assert provider.status_code == 201, provider.text

    blocked = await api_client.patch(
        f"/api/v1/secrets/{code}", headers=admin_headers, json={"category": "mcp"}
    )
    assert blocked.status_code == 409, blocked.text
    details = blocked.json()["error"]["details"][0]
    assert details["field"] == "category"
    assert details["references"][0]["type"] == "model_provider"

    renamed = await api_client.patch(
        f"/api/v1/secrets/{code}", headers=admin_headers, json={"name": "renamed-display"}
    )
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["name"] == "renamed-display"
    assert renamed.json()["code"] == code


async def test_tool_requires_matching_secret_category(
    api_client, tenant_env: TenantEnv, admin_headers: dict[str, str]
) -> None:
    llm_code = f"llm-{uuid.uuid4().hex[:6]}"
    await _create_secret(api_client, admin_headers, code=llm_code, category="llm")

    rejected = await api_client.post(
        "/api/v1/tools",
        headers=admin_headers,
        json={
            "code": f"tool-{uuid.uuid4().hex[:6]}",
            "name": "Bad Auth",
            "spec": {
                "method": "POST",
                "url": "https://tools.local/echo",
                "auth": {"type": "bearer", "secret_code": llm_code},
            },
        },
    )
    assert rejected.status_code == 422, rejected.text
    assert rejected.json()["error"]["details"][0]["field"] == "spec.auth.secret_code"

    mcp_code = f"mcp-{uuid.uuid4().hex[:6]}"
    await _create_secret(api_client, admin_headers, code=mcp_code, category="mcp")
    accepted = await api_client.post(
        "/api/v1/tools",
        headers=admin_headers,
        json={
            "code": f"tool-{uuid.uuid4().hex[:6]}",
            "name": "Good Auth",
            "spec": {
                "method": "POST",
                "url": "https://tools.local/echo",
                "auth": {"type": "bearer", "secret_code": mcp_code},
            },
        },
    )
    assert accepted.status_code == 201, accepted.text
    versions = await api_client.get(
        f"/api/v1/tools/{accepted.json()['id']}/versions", headers=admin_headers
    )
    auth = versions.json()[0]["spec"]["auth"]
    assert auth["secret_code"] == mcp_code
    assert auth["secret_ref_id"]


async def test_audit_log_is_append_only_and_tenant_scoped(
    api_client, tenant_env: TenantEnv, admin_headers: dict[str, str]
) -> None:
    await api_client.post(
        "/api/v1/api-keys", headers=admin_headers, json={"name": "audited", "scopes": []}
    )

    logs = await api_client.get("/api/v1/audit-logs", headers=admin_headers)
    assert logs.status_code == 200, logs.text
    body = logs.json()
    assert body["total"] >= 1
    assert {entry["tenant_id"] for entry in body["items"]} == {str(tenant_env.tenant_id)}
    assert any(entry["action"] == "api_key.created" for entry in body["items"])

    # 应用角色没有 audit_log 的 update/delete 权限
    with pytest.raises(DBAPIError):
        async with session_scope(tenant_env.tenant_id) as session:
            await session.execute(
                text("update platform.audit_log set action = 'tampered' where tenant_id = :tid"),
                {"tid": tenant_env.tenant_id},
            )

    # 没有更新/删除审计记录的路由
    assert (await api_client.delete("/api/v1/audit-logs", headers=admin_headers)).status_code in {
        404,
        405,
    }


async def test_audit_log_is_invisible_to_other_tenant(
    api_client, tenant_env: TenantEnv, admin_headers: dict[str, str]
) -> None:
    from agent_platform.bootstrap import bootstrap
    from tests.integration.conftest import purge_tenant

    suffix = uuid.uuid4().hex[:8]
    other = await bootstrap(
        tenant_code=f"o{suffix}",
        tenant_name="Other Tenant",
        admin_email=f"other-{suffix}@example.com",
        admin_password="Passw0rd!456",
    )
    try:
        login = await api_client.post(
            "/api/v1/auth/login",
            json={
                "tenant_code": f"o{suffix}",
                "email": f"other-{suffix}@example.com",
                "password": "Passw0rd!456",
            },
        )
        other_headers = _bearer(login.json()["access_token"])
        logs = await api_client.get("/api/v1/audit-logs", headers=other_headers)
        assert logs.status_code == 200
        assert logs.json()["items"] == []
    finally:
        await purge_tenant(tenant_id=other.tenant_id, user_id=other.user_id)


async def test_member_without_audit_permission_is_forbidden(
    api_client, tenant_env: TenantEnv
) -> None:
    email = f"member-{uuid.uuid4().hex[:8]}@example.com"
    registered = await api_client.post(
        "/api/v1/auth/register",
        json={
            "tenant_code": tenant_env.tenant_code,
            "email": email,
            "password": "MemberPass123!",
            "display_name": "Member",
        },
    )
    assert registered.status_code == 201, registered.text

    login = await api_client.post(
        "/api/v1/auth/login",
        json={"tenant_code": tenant_env.tenant_code, "email": email, "password": "MemberPass123!"},
    )
    assert login.status_code == 200, login.text
    headers = _bearer(login.json()["access_token"])

    assert (await api_client.get("/api/v1/auth/me", headers=headers)).status_code == 200
    forbidden = await api_client.get("/api/v1/audit-logs", headers=headers)
    assert forbidden.status_code == 403

    async with system_session_scope() as session:
        await session.execute(
            text("delete from platform.membership where user_id = :uid"),
            {"uid": registered.json()["user_id"]},
        )
        await session.execute(
            text("delete from platform.user_role where user_id = :uid"),
            {"uid": registered.json()["user_id"]},
        )
        await session.execute(
            text("delete from platform.user_account where id = :uid"),
            {"uid": registered.json()["user_id"]},
        )
