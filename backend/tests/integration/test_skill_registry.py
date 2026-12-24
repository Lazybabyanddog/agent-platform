"""Skill 注册表契约：CRUD、不可变版本、工具校验、授权、预览、引用方与权限。"""

from __future__ import annotations

import uuid

import httpx
from sqlalchemy import select

from agent_platform.contexts.platform.application.defaults import ensure_platform_defaults
from agent_platform.contexts.platform.infrastructure.tables import (
    Permission as PermissionRow,
)
from agent_platform.contexts.platform.infrastructure.tables import Role, RolePermission
from agent_platform.shared.db import session_scope
from tests.integration.agent_helpers import (
    add_tool_version,
    create_agent,
    create_agent_version,
    create_model,
    create_prompt_version,
    create_tool_version,
)
from tests.integration.conftest import OrgEnv
from tests.integration.skill_helpers import (
    add_skill_version,
    create_draft_skill,
    create_skill,
)


async def test_skill_versions_are_immutable_and_unchanged_save_is_rejected(
    api_client: httpx.AsyncClient,
    org_env: OrgEnv,
    admin_headers: dict[str, str],
) -> None:
    high = await create_tool_version(api_client, admin_headers, risk_level="HIGH")
    read_only = await create_tool_version(api_client, admin_headers, risk_level="READ_ONLY")
    skill = await create_draft_skill(api_client, admin_headers, code="weather.helper-1")
    skill_id = skill["id"]
    assert skill["status"] == "DRAFT"
    assert skill["latest_version_no"] is None
    assert skill["risk_level"] is None
    assert skill["granted"] is False
    assert skill["reference_count"] == 0

    conflict = await api_client.post(
        "/api/v1/skills",
        headers=admin_headers,
        json={"code": "weather.helper-1", "name": "重复", "description": "重复编码"},
    )
    assert conflict.status_code == 409, conflict.text

    missing_description = await api_client.post(
        "/api/v1/skills",
        headers=admin_headers,
        json={"code": "blank-desc", "name": "空白", "description": "   "},
    )
    assert missing_description.status_code == 422, missing_description.text
    assert missing_description.json()["error"]["details"][0]["field"] == "description"

    v1 = await add_skill_version(
        api_client,
        admin_headers,
        skill_id,
        body="第一版正文原文",
        tool_version_ids=[high["id"], read_only["id"]],
        note="v1",
    )
    assert v1["version_no"] == 1
    assert v1["load_mode"] == "always"
    assert v1["risk_level"] == "HIGH"
    assert [item["tool_version_id"] for item in v1["tool_refs"]] == [high["id"], read_only["id"]]

    detail = await api_client.get(f"/api/v1/skills/{skill_id}", headers=admin_headers)
    assert detail.status_code == 200, detail.text
    assert detail.json()["status"] == "ACTIVE"
    assert detail.json()["latest_version_no"] == 1
    assert detail.json()["risk_level"] == "HIGH"

    unchanged = await api_client.post(
        f"/api/v1/skills/{skill_id}/versions",
        headers=admin_headers,
        json={
            "body": "第一版正文原文",
            "tool_version_ids": [high["id"], read_only["id"]],
            "load_mode": "always",
        },
    )
    assert unchanged.status_code == 409, unchanged.text
    assert unchanged.json()["error"]["code"] == "SKILL_VERSION_UNCHANGED"
    versions = await api_client.get(f"/api/v1/skills/{skill_id}/versions", headers=admin_headers)
    assert [item["version_no"] for item in versions.json()] == [1]

    v2 = await add_skill_version(
        api_client, admin_headers, skill_id, body="第二版正文原文", tool_version_ids=[high["id"]]
    )
    assert v2["version_no"] == 2

    old = await api_client.get(f"/api/v1/skill-versions/{v1['id']}", headers=admin_headers)
    assert old.status_code == 200, old.text
    assert old.json()["body"] == "第一版正文原文"
    assert old.json()["config_hash"] == v1["config_hash"]
    assert len(old.json()["tool_refs"]) == 2
    versions = await api_client.get(f"/api/v1/skills/{skill_id}/versions", headers=admin_headers)
    assert [item["version_no"] for item in versions.json()] == [2, 1]

    listed = await api_client.get("/api/v1/skills", headers=admin_headers)
    assert listed.status_code == 200, listed.text
    item = next(row for row in listed.json() if row["id"] == skill_id)
    assert item["latest_version_no"] == 2
    assert item["risk_level"] == "HIGH"
    assert item["reference_count"] == 0

    disabled = await api_client.patch(
        f"/api/v1/skills/{skill_id}/status",
        headers=admin_headers,
        json={"status": "DISABLED"},
    )
    assert disabled.status_code == 200, disabled.text
    assert disabled.json()["status"] == "DISABLED"
    back_to_draft = await api_client.patch(
        f"/api/v1/skills/{skill_id}/status",
        headers=admin_headers,
        json={"status": "DRAFT"},
    )
    assert back_to_draft.status_code == 422, back_to_draft.text


async def test_skill_version_validates_tools_body_load_mode_and_resources(
    api_client: httpx.AsyncClient,
    admin_headers: dict[str, str],
) -> None:
    ungranted = await create_tool_version(api_client, admin_headers, grant=False)
    disabled_tool = await create_tool_version(api_client, admin_headers)
    disabled_response = await api_client.patch(
        f"/api/v1/tools/{disabled_tool['tool_id']}/status",
        headers=admin_headers,
        json={"status": "DISABLED"},
    )
    assert disabled_response.status_code == 200, disabled_response.text
    tool_v1 = await create_tool_version(api_client, admin_headers)
    tool_v2 = await add_tool_version(api_client, admin_headers, tool_v1["tool_id"])

    skill = await create_draft_skill(api_client, admin_headers)
    base_payload = {"body": "合法正文", "tool_version_ids": [], "load_mode": "always"}

    unauthorized = await api_client.post(
        f"/api/v1/skills/{skill['id']}/versions",
        headers=admin_headers,
        json={**base_payload, "tool_version_ids": [ungranted["id"]]},
    )
    assert unauthorized.status_code == 422, unauthorized.text
    detail = unauthorized.json()["error"]["details"][0]
    assert detail["field"] == "tool_version_ids"
    assert detail["tool_code"] == ungranted["tool_code"]
    assert "not granted" in detail["reason"]

    disabled = await api_client.post(
        f"/api/v1/skills/{skill['id']}/versions",
        headers=admin_headers,
        json={**base_payload, "tool_version_ids": [disabled_tool["id"]]},
    )
    assert disabled.status_code == 422, disabled.text
    detail = disabled.json()["error"]["details"][0]
    assert detail["tool_code"] == disabled_tool["tool_code"]
    assert "disabled" in detail["reason"]

    multi_version = await api_client.post(
        f"/api/v1/skills/{skill['id']}/versions",
        headers=admin_headers,
        json={**base_payload, "tool_version_ids": [tool_v1["id"], tool_v2["id"]]},
    )
    assert multi_version.status_code == 422, multi_version.text
    detail = multi_version.json()["error"]["details"][0]
    assert detail["field"] == "tool_version_ids"
    assert "only one version" in detail["reason"]

    empty_body = await api_client.post(
        f"/api/v1/skills/{skill['id']}/versions",
        headers=admin_headers,
        json={**base_payload, "body": "   "},
    )
    assert empty_body.status_code == 422, empty_body.text
    assert empty_body.json()["error"]["details"][0]["field"] == "body"

    too_long = await api_client.post(
        f"/api/v1/skills/{skill['id']}/versions",
        headers=admin_headers,
        json={**base_payload, "body": "x" * 16001},
    )
    assert too_long.status_code == 422, too_long.text
    assert too_long.json()["error"]["details"][0]["field"] == "body"

    bad_mode = await api_client.post(
        f"/api/v1/skills/{skill['id']}/versions",
        headers=admin_headers,
        json={**base_payload, "load_mode": "on_demand"},
    )
    assert bad_mode.status_code == 422, bad_mode.text
    detail = bad_mode.json()["error"]["details"][0]
    assert detail["field"] == "load_mode"
    assert "always" in detail["reason"]

    scripts = await api_client.post(
        f"/api/v1/skills/{skill['id']}/versions",
        headers=admin_headers,
        json={**base_payload, "scripts": ["evil.sh"]},
    )
    assert scripts.status_code == 422, scripts.text
    detail = scripts.json()["error"]["details"][0]
    assert detail["field"] == "scripts"
    assert "does not host executable" in detail["reason"]


async def test_skill_preview_diff_and_references(
    api_client: httpx.AsyncClient,
    org_env: OrgEnv,
    admin_headers: dict[str, str],
) -> None:
    tool_a = await create_tool_version(api_client, admin_headers)
    tool_b = await create_tool_version(api_client, admin_headers)
    tool_c_v1 = await create_tool_version(api_client, admin_headers)
    tool_c_v2 = await add_tool_version(api_client, admin_headers, tool_c_v1["tool_id"])

    skill, v1 = await create_skill(
        api_client,
        admin_headers,
        body="V1 正文",
        tool_version_ids=[tool_a["id"], tool_c_v1["id"]],
        grant=False,
    )
    skill_id = skill["id"]
    assert skill["granted"] is False

    granted = await api_client.post(f"/api/v1/skills/{skill_id}/grant", headers=admin_headers)
    assert granted.status_code == 204, granted.text
    again = await api_client.post(f"/api/v1/skills/{skill_id}/grant", headers=admin_headers)
    assert again.status_code == 409, again.text

    grant_view = await api_client.get(f"/api/v1/skills/{skill_id}/grant", headers=admin_headers)
    assert grant_view.status_code == 200, grant_view.text
    assert grant_view.json()["granted"] is True

    preview = await api_client.post(
        f"/api/v1/skills/{skill_id}/versions/{v1['id']}/preview", headers=admin_headers
    )
    assert preview.status_code == 200, preview.text
    preview_body = preview.json()
    assert preview_body["available"] is True
    assert preview_body["text"] == (
        f"## Skill: {skill['name']} ({skill['code']} v1)\n"
        "查询天气时使用\n\n"
        "V1 正文\n"
        "---"
    )
    assert preview_body["char_count"] == len(preview_body["text"])
    assert len(preview_body["tools"]) == 2
    assert {item["source"] for item in preview_body["tools"]} == {f"skill:{skill['code']}"}
    assert all(item["available"] is True for item in preview_body["tools"])

    v2 = await add_skill_version(
        api_client,
        admin_headers,
        skill_id,
        body="V2 正文",
        tool_version_ids=[tool_b["id"], tool_c_v2["id"]],
    )

    diff = await api_client.get(
        "/api/v1/skill-versions/diff",
        headers=admin_headers,
        params={"base": v1["id"], "target": v2["id"]},
    )
    assert diff.status_code == 200, diff.text
    diff_body = diff.json()
    assert diff_body["identical"] is False
    assert diff_body["body_changed"] is True
    assert diff_body["body_base"] == "V1 正文"
    assert diff_body["body_target"] == "V2 正文"
    assert [item["tool_code"] for item in diff_body["tools_added"]] == [tool_b["tool_code"]]
    assert [item["tool_code"] for item in diff_body["tools_removed"]] == [tool_a["tool_code"]]
    assert [item["tool_code"] for item in diff_body["tools_changed"]] == [tool_c_v1["tool_code"]]
    assert diff_body["tools_changed"][0]["base"]["version_no"] == 1
    assert diff_body["tools_changed"][0]["target"]["version_no"] == 2

    same = await api_client.get(
        "/api/v1/skill-versions/diff",
        headers=admin_headers,
        params={"base": v1["id"], "target": v1["id"]},
    )
    assert same.status_code == 200, same.text
    assert same.json()["identical"] is True
    assert same.json()["tools_added"] == []
    assert same.json()["tools_removed"] == []
    assert same.json()["tools_changed"] == []

    # 预览不产生运行记录
    runs = await api_client.get("/api/v1/runs", headers=admin_headers)
    assert runs.status_code == 200, runs.text
    assert runs.json()["total"] == 0

    # 停用被引用工具后，预览失败且不展示部分结果
    disabled = await api_client.patch(
        f"/api/v1/tools/{tool_a['tool_id']}/status",
        headers=admin_headers,
        json={"status": "DISABLED"},
    )
    assert disabled.status_code == 200, disabled.text
    failed_preview = await api_client.post(
        f"/api/v1/skills/{skill_id}/versions/{v1['id']}/preview", headers=admin_headers
    )
    assert failed_preview.status_code == 200, failed_preview.text
    failed_body = failed_preview.json()
    assert failed_body["available"] is False
    assert failed_body["text"] is None
    assert failed_body["tools"] == []
    assert failed_body["problems"][0]["tool_code"] == tool_a["tool_code"]
    assert "disabled" in failed_body["problems"][0]["reason"]

    # 引用方：无引用时返回空列表
    references = await api_client.get(
        f"/api/v1/skills/{skill_id}/references", headers=admin_headers
    )
    assert references.status_code == 200, references.text
    assert references.json() == {"items": [], "affected_environments": []}


async def test_skill_references_include_published_environment(
    api_client: httpx.AsyncClient,
    org_env: OrgEnv,
    admin_headers: dict[str, str],
) -> None:
    model = await create_model(api_client, admin_headers)
    prompt_version = await create_prompt_version(api_client, admin_headers)
    skill, version = await create_skill(api_client, admin_headers)
    agent = await create_agent(api_client, admin_headers)
    agent_version = await create_agent_version(
        api_client,
        admin_headers,
        agent["id"],
        model_id=model["id"],
        prompt_version_id=prompt_version["id"],
        skills=[{"skill_version_id": version["id"]}],
    )
    published = await api_client.post(
        f"/api/v1/agents/{agent['id']}/releases",
        headers=admin_headers,
        json={"agent_version_id": agent_version["id"], "env": "DEV"},
    )
    assert published.status_code == 201, published.text

    references = await api_client.get(
        f"/api/v1/skills/{skill['id']}/references", headers=admin_headers
    )
    assert references.status_code == 200, references.text
    body = references.json()
    assert body["affected_environments"] == ["DEV"]
    assert len(body["items"]) == 1
    item = body["items"][0]
    assert item["agent_id"] == agent["id"]
    assert item["agent_version_id"] == agent_version["id"]
    assert item["agent_version_no"] == 1
    assert item["environments"] == ["DEV"]
    assert item["skill_version_id"] == version["id"]

    filtered = await api_client.get(
        f"/api/v1/skills/{skill['id']}/references",
        headers=admin_headers,
        params={"version_id": str(uuid.uuid4())},
    )
    assert filtered.status_code == 200, filtered.text
    assert filtered.json() == {"items": [], "affected_environments": []}

    detail = await api_client.get(f"/api/v1/skills/{skill['id']}", headers=admin_headers)
    assert detail.json()["reference_count"] == 1


async def test_skill_endpoints_require_permission_and_seed_is_idempotent(
    api_client: httpx.AsyncClient,
    org_env: OrgEnv,
    admin_headers: dict[str, str],
) -> None:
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
    admin_codes = [code for role_code, code in pairs if role_code == "admin"]
    assert "skill:read" in admin_codes
    assert "skill:manage" in admin_codes
    assert len(admin_codes) == len(set(admin_codes))

    email = f"skill-member-{uuid.uuid4().hex[:8]}@example.com"
    password = "MemberPass123!"
    registered = await api_client.post(
        "/api/v1/users",
        headers=admin_headers,
        json={
            "email": email,
            "password": password,
            "display_name": "Skill Member",
        },
    )
    assert registered.status_code == 201, registered.text
    user_id = registered.json()["id"]
    try:
        # 内置 member 角色可读不可写；另建一个不含 skill:read 的自定义角色验证读权限
        login = await api_client.post(
            "/api/v1/auth/login",
            json={"email": email, "password": password},
        )
        assert login.status_code == 200, login.text
        member_headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
        listed = await api_client.get("/api/v1/skills", headers=member_headers)
        assert listed.status_code == 200, listed.text

        no_skill = await api_client.post(
            "/api/v1/roles",
            headers=admin_headers,
            json={"code": f"no-skill-{uuid.uuid4().hex[:6]}", "name": "无 Skill 权限"},
        )
        assert no_skill.status_code == 201, no_skill.text
        assigned = await api_client.put(
            f"/api/v1/users/{user_id}/roles",
            headers=admin_headers,
            json={"role_ids": [no_skill.json()["id"]]},
        )
        assert assigned.status_code == 200, assigned.text
        forbidden_list = await api_client.get("/api/v1/skills", headers=member_headers)
        assert forbidden_list.status_code == 403, forbidden_list.text

        created = await api_client.post(
            "/api/v1/skills",
            headers=member_headers,
            json={"code": "forbidden", "name": "无权限", "description": "无权限创建"},
        )
        assert created.status_code == 403, created.text
        assert created.json()["error"]["code"] == "FORBIDDEN"

        admin_list = await api_client.get("/api/v1/skills", headers=admin_headers)
        assert admin_list.status_code == 200, admin_list.text
    finally:
        from sqlalchemy import text

        async with session_scope() as session:
            await session.execute(
                text("delete from platform.user_role where user_id = :uid"), {"uid": user_id}
            )
            await session.execute(
                text("delete from platform.user_account where id = :uid"), {"uid": user_id}
            )
