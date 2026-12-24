"""单组织身份与访问：用户、部门、角色、权限点与审计覆盖。"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text

from agent_platform.shared.db import session_scope
from tests.integration.conftest import OrgEnv

pytestmark = pytest.mark.usefixtures("org_env")


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def _login(api_client, email: str, password: str) -> dict[str, str]:
    response = await api_client.post(
        "/api/v1/auth/login", json={"email": email, "password": password}
    )
    assert response.status_code == 200, response.text
    return _bearer(response.json()["access_token"])


async def _create_user(
    api_client,
    admin_headers: dict[str, str],
    *,
    email: str | None = None,
    password: str = "UserPass123!",
    department_id: str | None = None,
    role_codes: list[str] | None = None,
) -> dict:
    payload: dict = {
        "email": email or f"user-{uuid.uuid4().hex[:8]}@example.com",
        "password": password,
        "display_name": "Test User",
    }
    if department_id is not None:
        payload["department_id"] = department_id
    if role_codes is not None:
        payload["role_codes"] = role_codes
    created = await api_client.post("/api/v1/users", headers=admin_headers, json=payload)
    assert created.status_code == 201, created.text
    return created.json()


async def test_public_register_is_gone(api_client) -> None:
    response = await api_client.post(
        "/api/v1/auth/register",
        json={
            "email": f"nobody-{uuid.uuid4().hex[:8]}@example.com",
            "password": "NobodyPass123!",
            "display_name": "Nobody",
        },
    )
    assert response.status_code == 404


async def test_login_request_body_only_uses_email_and_password(
    api_client, admin_headers: dict[str, str], org_env: OrgEnv
) -> None:
    # 请求体里伪造身份字段不会提升权限
    login = await api_client.post(
        "/api/v1/auth/login",
        json={
            "email": org_env.email,
            "password": org_env.password,
            "actor_id": str(uuid.uuid4()),
            "roles": ["admin"],
            "permissions": ["user:manage"],
        },
    )
    assert login.status_code == 200, login.text
    body = login.json()
    assert body["actor_id"] == str(org_env.user_id)
    assert "tenant_id" not in body


async def test_create_user_default_role_and_email_conflict(
    api_client, admin_headers: dict[str, str]
) -> None:
    email = f"default-{uuid.uuid4().hex[:8]}@example.com"
    created = await _create_user(api_client, admin_headers, email=email)
    assert [role["code"] for role in created["roles"]] == ["member"]

    duplicated = await api_client.post(
        "/api/v1/users",
        headers=admin_headers,
        json={"email": email, "password": "UserPass123!", "display_name": "Dup"},
    )
    assert duplicated.status_code == 409, duplicated.text
    assert duplicated.json()["error"]["details"][0]["field"] == "email"

    login = await api_client.post(
        "/api/v1/auth/login", json={"email": email, "password": "UserPass123!"}
    )
    assert login.status_code == 200, login.text
    assert login.json()["roles"] == ["member"]


async def test_disabled_user_loses_login_and_existing_token(
    api_client, admin_headers: dict[str, str]
) -> None:
    email = f"disabled-{uuid.uuid4().hex[:8]}@example.com"
    user = await _create_user(api_client, admin_headers, email=email)
    headers = await _login(api_client, email, "UserPass123!")

    assert (await api_client.get("/api/v1/auth/me", headers=headers)).status_code == 200

    patched = await api_client.patch(
        f"/api/v1/users/{user['id']}", headers=admin_headers, json={"status": "DISABLED"}
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["status"] == "DISABLED"

    blocked_token = await api_client.get("/api/v1/auth/me", headers=headers)
    assert blocked_token.status_code == 401

    blocked_login = await api_client.post(
        "/api/v1/auth/login", json={"email": email, "password": "UserPass123!"}
    )
    assert blocked_login.status_code == 401


async def test_reset_password_and_roles_union_and_removal(
    api_client, admin_headers: dict[str, str]
) -> None:
    roles = (await api_client.get("/api/v1/roles", headers=admin_headers)).json()["items"]
    admin_role = next(r for r in roles if r["code"] == "admin")
    member_role = next(r for r in roles if r["code"] == "member")

    custom = await api_client.post(
        "/api/v1/roles",
        headers=admin_headers,
        json={"code": f"auditor-{uuid.uuid4().hex[:6]}", "name": "Auditor", "permission_codes": ["audit:read"]},
    )
    assert custom.status_code == 201, custom.text
    custom_role = custom.json()

    email = f"multi-{uuid.uuid4().hex[:8]}@example.com"
    user = await _create_user(api_client, admin_headers, email=email)
    user_headers = await _login(api_client, email, "UserPass123!")
    assert (await api_client.get("/api/v1/audit-logs", headers=user_headers)).status_code == 403

    assign = await api_client.put(
        f"/api/v1/users/{user['id']}/roles",
        headers=admin_headers,
        json={"role_ids": [member_role["id"], custom_role["id"]]},
    )
    assert assign.status_code == 200, assign.text
    assert sorted(r["code"] for r in assign.json()["roles"]) == sorted(
        ["member", custom_role["code"]]
    )
    # 角色分配在下一次请求立即生效，无需重新登录
    me = await api_client.get("/api/v1/auth/me", headers=user_headers)
    assert "audit:read" in me.json()["permissions"]
    assert (await api_client.get("/api/v1/audit-logs", headers=user_headers)).status_code == 200

    removed = await api_client.put(
        f"/api/v1/users/{user['id']}/roles",
        headers=admin_headers,
        json={"role_ids": [member_role["id"]]},
    )
    assert removed.status_code == 200, removed.text
    after_remove = await api_client.get("/api/v1/auth/me", headers=user_headers)
    assert "audit:read" not in after_remove.json()["permissions"]
    assert (await api_client.get("/api/v1/audit-logs", headers=user_headers)).status_code == 403

    # 重置密码后旧密码失效
    reset = await api_client.post(
        f"/api/v1/users/{user['id']}/reset-password",
        headers=admin_headers,
        json={"password": "NewPassw0rd!456"},
    )
    assert reset.status_code == 204, reset.text
    assert (
        await api_client.post(
            "/api/v1/auth/login", json={"email": email, "password": "UserPass123!"}
        )
    ).status_code == 401
    await _login(api_client, email, "NewPassw0rd!456")

    # 审计覆盖：用户创建 / 角色变更 / 重置密码
    async with session_scope() as session:
        actions = set(
            (
                await session.scalars(
                    text(
                        "select action from platform.audit_log where resource_type = 'user'"
                    )
                )
            ).all()
        )
    assert {"user.created", "user.roles_changed", "user.password_reset"} <= actions


async def test_roles_crud_conflict_and_builtin_protection(
    api_client, admin_headers: dict[str, str]
) -> None:
    permissions = await api_client.get("/api/v1/permissions", headers=admin_headers)
    assert permissions.status_code == 200, permissions.text
    codes = {item["code"] for item in permissions.json()["items"]}
    assert {"user:manage", "department:manage", "role:manage", "worker:manage"} <= codes
    assert "tenant:manage" not in codes
    assert "grant:manage" not in codes

    code = f"custom-{uuid.uuid4().hex[:6]}"
    created = await api_client.post(
        "/api/v1/roles",
        headers=admin_headers,
        json={"code": code, "name": "Custom", "permission_codes": ["agent:read"]},
    )
    assert created.status_code == 201, created.text
    role = created.json()
    assert role["builtin"] is False
    assert role["permissions"] == ["agent:read"]

    conflict = await api_client.post(
        "/api/v1/roles",
        headers=admin_headers,
        json={"code": code, "name": "Duplicate"},
    )
    assert conflict.status_code == 409, conflict.text
    assert conflict.json()["error"]["details"][0]["field"] == "code"

    roles = (await api_client.get("/api/v1/roles", headers=admin_headers)).json()["items"]
    admin_role = next(r for r in roles if r["code"] == "admin")
    member_role = next(r for r in roles if r["code"] == "member")

    assert (
        await api_client.delete(f"/api/v1/roles/{admin_role['id']}", headers=admin_headers)
    ).status_code == 409
    assert (
        await api_client.delete(f"/api/v1/roles/{member_role['id']}", headers=admin_headers)
    ).status_code == 409
    rename_builtin = await api_client.patch(
        f"/api/v1/roles/{admin_role['id']}",
        headers=admin_headers,
        json={"code": "super-admin"},
    )
    assert rename_builtin.status_code == 422, rename_builtin.text

    changed = await api_client.put(
        f"/api/v1/roles/{role['id']}/permissions",
        headers=admin_headers,
        json={"permission_codes": ["agent:read", "model:read"]},
    )
    assert changed.status_code == 200, changed.text
    assert sorted(changed.json()["permissions"]) == ["agent:read", "model:read"]

    # 删除自定义角色后，已分配用户的关联被移除
    email = f"temp-{uuid.uuid4().hex[:8]}@example.com"
    user = await _create_user(api_client, admin_headers, email=email)
    await api_client.put(
        f"/api/v1/users/{user['id']}/roles",
        headers=admin_headers,
        json={"role_ids": [member_role["id"], role["id"]]},
    )
    deleted = await api_client.delete(f"/api/v1/roles/{role['id']}", headers=admin_headers)
    assert deleted.status_code == 204, deleted.text

    members = (await api_client.get("/api/v1/users", headers=admin_headers)).json()["items"]
    target = next(item for item in members if item["id"] == user["id"])
    assert [r["code"] for r in target["roles"]] == ["member"]

    async with session_scope() as session:
        actions = set(
            (
                await session.scalars(
                    text("select action from platform.audit_log where resource_type = 'role'")
                )
            ).all()
        )
    assert {"role.created", "role.permissions_changed", "role.deleted"} <= actions


async def test_role_management_requires_permission_and_audits_failure(
    api_client, admin_headers: dict[str, str]
) -> None:
    email = f"member-roles-{uuid.uuid4().hex[:8]}@example.com"
    await _create_user(api_client, admin_headers, email=email)
    member_headers = await _login(api_client, email, "UserPass123!")

    forbidden = await api_client.post(
        "/api/v1/roles",
        headers=member_headers,
        json={"code": f"nope-{uuid.uuid4().hex[:6]}", "name": "Nope"},
    )
    assert forbidden.status_code == 403

    async with session_scope() as session:
        failed = await session.scalar(
            text(
                "select count(*) from platform.audit_log "
                "where action = 'role.created' and result = 'FAILURE'"
            )
        )
    assert failed >= 1


async def test_department_tree_lifecycle(
    api_client, admin_headers: dict[str, str]
) -> None:
    root_name = f"Engineering-{uuid.uuid4().hex[:6]}"
    root = await api_client.post(
        "/api/v1/departments", headers=admin_headers, json={"name": root_name}
    )
    assert root.status_code == 201, root.text
    root_id = root.json()["id"]

    duplicate = await api_client.post(
        "/api/v1/departments", headers=admin_headers, json={"name": root_name}
    )
    assert duplicate.status_code == 409, duplicate.text
    assert duplicate.json()["error"]["details"][0]["field"] == "name"

    child = await api_client.post(
        "/api/v1/departments",
        headers=admin_headers,
        json={"name": "Platform", "parent_id": root_id},
    )
    assert child.status_code == 201, child.text
    child_id = child.json()["id"]
    assert child.json()["parent_id"] == root_id

    duplicate_child = await api_client.post(
        "/api/v1/departments",
        headers=admin_headers,
        json={"name": "Platform", "parent_id": root_id},
    )
    assert duplicate_child.status_code == 409

    # 调整上级形成环被拒
    cyclic = await api_client.patch(
        f"/api/v1/departments/{root_id}",
        headers=admin_headers,
        json={"parent_id": child_id},
    )
    assert cyclic.status_code == 422, cyclic.text

    renamed = await api_client.patch(
        f"/api/v1/departments/{child_id}",
        headers=admin_headers,
        json={"name": "Platform-team"},
    )
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["name"] == "Platform-team"

    # 成员归属部门与筛选
    email = f"dept-{uuid.uuid4().hex[:8]}@example.com"
    user = await _create_user(
        api_client, admin_headers, email=email, department_id=root_id
    )
    by_root = await api_client.get(
        f"/api/v1/users?department_id={root_id}", headers=admin_headers
    )
    assert [item["id"] for item in by_root.json()["items"]] == [user["id"]]

    moved = await api_client.patch(
        f"/api/v1/users/{user['id']}",
        headers=admin_headers,
        json={"department_id": child_id},
    )
    assert moved.status_code == 200, moved.text
    assert moved.json()["department_id"] == child_id

    after_root = await api_client.get(
        f"/api/v1/users?department_id={root_id}", headers=admin_headers
    )
    assert after_root.json()["items"] == []
    after_child = await api_client.get(
        f"/api/v1/users?department_id={child_id}", headers=admin_headers
    )
    assert [item["id"] for item in after_child.json()["items"]] == [user["id"]]

    # 非空部门（有子部门/成员）不可删
    assert (
        await api_client.delete(f"/api/v1/departments/{root_id}", headers=admin_headers)
    ).status_code == 409
    assert (
        await api_client.delete(f"/api/v1/departments/{child_id}", headers=admin_headers)
    ).status_code == 409

    # 清空成员后自底向上删除
    await api_client.patch(
        f"/api/v1/users/{user['id']}",
        headers=admin_headers,
        json={"department_id": None},
    )
    assert (
        await api_client.delete(f"/api/v1/departments/{child_id}", headers=admin_headers)
    ).status_code == 204
    assert (
        await api_client.delete(f"/api/v1/departments/{root_id}", headers=admin_headers)
    ).status_code == 204

    async with session_scope() as session:
        actions = set(
            (
                await session.scalars(
                    text(
                        "select action from platform.audit_log where resource_type = 'department'"
                    )
                )
            ).all()
        )
    assert {
        "department.created",
        "department.updated",
        "department.deleted",
    } <= actions


async def test_departments_do_not_limit_business_data_visibility(
    api_client, admin_headers: dict[str, str]
) -> None:
    dept_a = (
        await api_client.post(
            "/api/v1/departments", headers=admin_headers, json={"name": "Dept A"}
        )
    ).json()["id"]
    dept_b = (
        await api_client.post(
            "/api/v1/departments", headers=admin_headers, json={"name": "Dept B"}
        )
    ).json()["id"]

    email_a = f"depta-{uuid.uuid4().hex[:8]}@example.com"
    email_b = f"deptb-{uuid.uuid4().hex[:8]}@example.com"
    await _create_user(api_client, admin_headers, email=email_a, department_id=dept_a)
    await _create_user(api_client, admin_headers, email=email_b, department_id=dept_b)

    headers_a = await _login(api_client, email_a, "UserPass123!")
    headers_b = await _login(api_client, email_b, "UserPass123!")

    listed_a = await api_client.get("/api/v1/agents", headers=headers_a)
    listed_b = await api_client.get("/api/v1/agents", headers=headers_b)
    assert listed_a.status_code == 200, listed_a.text
    assert listed_b.status_code == 200, listed_b.text
    assert listed_a.json() == listed_b.json()


async def test_worker_management_requires_worker_manage(
    api_client, admin_headers: dict[str, str]
) -> None:
    assert (await api_client.get("/api/v1/workers", headers=admin_headers)).status_code == 200

    email = f"member-worker-{uuid.uuid4().hex[:8]}@example.com"
    await _create_user(api_client, admin_headers, email=email)
    member_headers = await _login(api_client, email, "UserPass123!")
    assert (await api_client.get("/api/v1/workers", headers=member_headers)).status_code == 403

    role = await api_client.post(
        "/api/v1/roles",
        headers=admin_headers,
        json={
            "code": f"worker-mgr-{uuid.uuid4().hex[:6]}",
            "name": "Worker Manager",
            "permission_codes": ["worker:manage"],
        },
    )
    assert role.status_code == 201, role.text
    members = (await api_client.get("/api/v1/users", headers=admin_headers)).json()["items"]
    user = next(item for item in members if item["email"] == email)
    member_role_id = next(r["id"] for r in user["roles"] if r["code"] == "member")
    assigned = await api_client.put(
        f"/api/v1/users/{user['id']}/roles",
        headers=admin_headers,
        json={"role_ids": [member_role_id, role.json()["id"]]},
    )
    assert assigned.status_code == 200, assigned.text
    assert (await api_client.get("/api/v1/workers", headers=member_headers)).status_code == 200
