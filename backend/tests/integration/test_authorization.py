"""授权判定：统一走权限点，管理员不短路。"""

from __future__ import annotations

import uuid

import pytest

from agent_platform.contexts.platform.application.auth_service import auth_service
from agent_platform.contexts.platform.application.authorization_service import AuthorizationService
from agent_platform.contexts.platform.domain.permissions import ROLE_ADMIN, ROLE_MEMBER
from agent_platform.contexts.platform.infrastructure.repositories import UserRepository
from agent_platform.shared.context import ActorContext
from agent_platform.shared.db import session_scope
from agent_platform.shared.errors import ForbiddenError, UnauthorizedError
from agent_platform.shared.security import hash_password
from tests.integration.conftest import OrgEnv


async def _create_member(api_client, admin_headers: dict[str, str]) -> tuple[str, str]:
    email = f"member-{uuid.uuid4().hex[:8]}@example.com"
    password = "MemberPass123!"
    created = await api_client.post(
        "/api/v1/users",
        headers=admin_headers,
        json={"email": email, "password": password, "display_name": "Member"},
    )
    assert created.status_code == 201, created.text
    return email, password


async def _member_headers(api_client, admin_headers: dict[str, str]) -> dict[str, str]:
    email, password = await _create_member(api_client, admin_headers)
    login = await api_client.post(
        "/api/v1/auth/login", json={"email": email, "password": password}
    )
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


async def test_user_without_roles_has_no_permissions(org_env: OrgEnv) -> None:
    async with session_scope() as session:
        user = await UserRepository().create(
            session,
            email=f"outsider-{uuid.uuid4().hex[:8]}@example.com",
            password_hash=hash_password("OutsiderPass123!"),
            display_name="Outsider",
        )
        user_id = user.id

    actor = await auth_service.build_actor(user_id=user_id)
    assert actor.permissions == frozenset()
    assert actor.roles == frozenset()


async def test_disabled_user_cannot_build_actor(org_env: OrgEnv) -> None:
    async with session_scope() as session:
        user = await UserRepository().create(
            session,
            email=f"disabled-{uuid.uuid4().hex[:8]}@example.com",
            password_hash=hash_password("DisabledPass123!"),
            display_name="Disabled",
        )
        user.status = user.status.DISABLED
        user_id = user.id

    with pytest.raises(UnauthorizedError):
        await auth_service.build_actor(user_id=user_id)


async def test_member_role_gets_run_delete_without_duplicate_links(
    org_env: OrgEnv,
) -> None:
    """会话删除权限点授予内置 member；重复播种不产生重复的角色权限链接。"""
    from sqlalchemy import select

    from agent_platform.contexts.platform.application.defaults import ensure_platform_defaults
    from agent_platform.contexts.platform.infrastructure.tables import (
        Permission as PermissionRow,
    )
    from agent_platform.contexts.platform.infrastructure.tables import Role, RolePermission

    async with session_scope() as session:
        await ensure_platform_defaults(session)
        await ensure_platform_defaults(session)

    async with session_scope() as session:
        pairs = (
            await session.execute(
                select(Role.code, PermissionRow.code)
                .join(RolePermission, RolePermission.role_id == Role.id)
                .join(PermissionRow, PermissionRow.id == RolePermission.permission_id)
            )
        ).all()

    member_codes = [code for role_code, code in pairs if role_code == ROLE_MEMBER]
    assert "run:delete" in member_codes
    assert len(member_codes) == len(set(member_codes)), "重复播种产生了重复链接"
    admin_codes = {code for role_code, code in pairs if role_code == ROLE_ADMIN}
    assert "run:delete" in admin_codes
    assert "user:manage" in admin_codes
    assert "department:manage" in admin_codes
    assert "role:manage" in admin_codes
    assert "worker:manage" in admin_codes
    assert "insight:read_content" not in member_codes
    assert "worker:manage" not in member_codes


async def test_missing_permission_is_rejected(org_env: OrgEnv) -> None:
    member = ActorContext(
        actor_type="USER",
        actor_id=uuid.uuid4(),
        permissions=frozenset({"agent:read"}),
        roles=frozenset({ROLE_MEMBER}),
    )
    with pytest.raises(ForbiddenError):
        await AuthorizationService().require_permission(member, "agent:manage")


async def test_admin_role_does_not_bypass_permission_check(org_env: OrgEnv) -> None:
    """管理员不按角色短路：只持有角色名但缺少权限点仍被拒绝。"""
    admin_without_perms = ActorContext(
        actor_type="USER",
        actor_id=uuid.uuid4(),
        permissions=frozenset(),
        roles=frozenset({ROLE_ADMIN}),
    )
    with pytest.raises(ForbiddenError):
        await AuthorizationService().require_permission(admin_without_perms, "agent:manage")

    with_perms = ActorContext(
        actor_type="USER",
        actor_id=uuid.uuid4(),
        permissions=frozenset({"agent:manage"}),
        roles=frozenset({ROLE_ADMIN}),
    )
    await AuthorizationService().require_permission(with_perms, "agent:manage")


async def test_member_cannot_toggle_tool_status_or_grant(
    api_client, org_env: OrgEnv, admin_headers: dict[str, str]
) -> None:
    created = await api_client.post(
        "/api/v1/tools",
        headers=admin_headers,
        json={
            "code": f"rbac-{uuid.uuid4().hex[:6]}",
            "name": "RBAC",
            "spec": {"method": "POST", "url": "https://tools.local/echo"},
        },
    )
    assert created.status_code == 201, created.text
    tool_id = created.json()["id"]

    member_headers = await _member_headers(api_client, admin_headers)

    patched = await api_client.patch(
        f"/api/v1/tools/{tool_id}/status",
        headers=member_headers,
        json={"status": "DISABLED"},
    )
    assert patched.status_code == 403, patched.text
    granted = await api_client.post(f"/api/v1/tools/{tool_id}/grant", headers=member_headers)
    assert granted.status_code == 403, granted.text
    revoked = await api_client.delete(f"/api/v1/tools/{tool_id}/grant", headers=member_headers)
    assert revoked.status_code == 403, revoked.text

    unchanged = await api_client.get(f"/api/v1/tools/{tool_id}", headers=admin_headers)
    assert unchanged.json()["status"] == "ACTIVE"
    assert unchanged.json()["granted"] is False


async def test_member_cannot_delete_tool_but_admin_can(
    api_client, org_env: OrgEnv, admin_headers: dict[str, str]
) -> None:
    created = await api_client.post(
        "/api/v1/tools",
        headers=admin_headers,
        json={
            "code": f"rbac-del-{uuid.uuid4().hex[:6]}",
            "name": "RBAC delete",
            "spec": {"method": "POST", "url": "https://tools.local/echo"},
        },
    )
    assert created.status_code == 201, created.text
    tool_id = created.json()["id"]

    member_headers = await _member_headers(api_client, admin_headers)

    forbidden = await api_client.delete(f"/api/v1/tools/{tool_id}", headers=member_headers)
    assert forbidden.status_code == 403, forbidden.text
    assert forbidden.json()["error"]["code"] == "FORBIDDEN"

    unchanged = await api_client.get(f"/api/v1/tools/{tool_id}", headers=admin_headers)
    assert unchanged.status_code == 200, unchanged.text
    assert unchanged.json()["status"] == "ACTIVE"
    assert unchanged.json()["granted"] is False

    deleted = await api_client.delete(f"/api/v1/tools/{tool_id}", headers=admin_headers)
    assert deleted.status_code == 204, deleted.text
