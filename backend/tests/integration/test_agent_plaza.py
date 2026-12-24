"""Agent 广场：收录口径、上架/可见范围与广场查询。"""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest

from tests.integration.agent_helpers import (
    create_agent,
    create_agent_version,
    create_model,
    create_prompt_version,
    suffix,
)
from tests.integration.conftest import OrgEnv
from tests.integration.test_agent_invoke import StaticModel, use_model


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def _login(api_client: httpx.AsyncClient, email: str, password: str) -> dict[str, str]:
    response = await api_client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert response.status_code == 200, response.text
    return _bearer(response.json()["access_token"])


async def _create_user(
    api_client: httpx.AsyncClient,
    admin_headers: dict[str, str],
    *,
    department_id: str | None = None,
    role_codes: list[str] | None = None,
) -> tuple[dict[str, Any], dict[str, str]]:
    email = f"plaza-user-{suffix()}@example.com"
    payload: dict[str, Any] = {
        "email": email,
        "password": "UserPass123!",
        "display_name": "Plaza Member",
    }
    if department_id is not None:
        payload["department_id"] = department_id
    if role_codes is not None:
        payload["role_codes"] = role_codes
    created = await api_client.post("/api/v1/users", headers=admin_headers, json=payload)
    assert created.status_code == 201, created.text
    return created.json(), await _login(api_client, email, "UserPass123!")


async def _publish(
    api_client: httpx.AsyncClient,
    headers: dict[str, str],
    agent_id: str,
    version_id: str,
    env: str,
) -> dict[str, Any]:
    response = await api_client.post(
        f"/api/v1/agents/{agent_id}/releases",
        headers=headers,
        json={"agent_version_id": version_id, "env": env},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _published_agent(
    api_client: httpx.AsyncClient,
    headers: dict[str, str],
    *,
    env: str = "PROD",
    name: str = "Plaza Agent",
    description: str | None = "Answers customer questions",
    tags: list[str] | None = None,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any] | None]:
    model = await create_model(api_client, headers)
    prompt_version = await create_prompt_version(api_client, headers)
    created = await api_client.post(
        "/api/v1/agents",
        headers=headers,
        json={
            "code": f"plaza-{suffix()}",
            "name": name,
            "description": description,
            "tags": tags or ["support"],
        },
    )
    assert created.status_code == 201, created.text
    agent = created.json()
    version = await create_agent_version(
        api_client,
        headers,
        agent["id"],
        model_id=model["id"],
        prompt_version_id=prompt_version["id"],
    )
    release = await _publish(api_client, headers, agent["id"], version["id"], env)
    return agent, version, release


async def _plaza(api_client: httpx.AsyncClient, headers: dict[str, str]) -> dict[str, Any]:
    response = await api_client.get("/api/v1/plaza/agents", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


async def _set_listing(
    api_client: httpx.AsyncClient,
    headers: dict[str, str],
    agent_id: str,
    listed: bool,
) -> httpx.Response:
    return await api_client.post(
        f"/api/v1/agents/{agent_id}/listing",
        headers=headers,
        json={"listed": listed},
    )


async def test_plaza_lists_only_listed_and_prod_published_agents(
    api_client: httpx.AsyncClient, org_env: OrgEnv, admin_headers: dict[str, str]
) -> None:
    listed_agent, version, release = await _published_agent(
        api_client, admin_headers, name="Support Assistant"
    )
    unlisted_agent, _, _ = await _published_agent(api_client, admin_headers, name="Hidden")
    dev_only_agent, _, _ = await _published_agent(api_client, admin_headers, env="DEV", name="Dev Only")
    dev_only_agent_id = dev_only_agent["id"]
    # DEV 发布不能作为 PROD 已发布；给 dev_only 上架会被拒绝，直接断言校验即可
    rejected = await _set_listing(api_client, admin_headers, dev_only_agent_id, True)
    assert rejected.status_code == 409, rejected.text
    assert rejected.json()["error"]["code"] == "AGENT_NOT_PUBLISHED_IN_PROD"
    assert await _plaza(api_client, admin_headers) == {
        "items": [],
        "total": 0,
        "page": 1,
        "page_size": 20,
    }

    listed = await _set_listing(api_client, admin_headers, listed_agent["id"], True)
    assert listed.status_code == 200, listed.text
    assert listed.json()["listed"] is True
    assert listed.json()["listed_at"] is not None

    body = await _plaza(api_client, admin_headers)
    assert body["total"] == 1
    assert [item["id"] for item in body["items"]] == [listed_agent["id"]]
    card = body["items"][0]
    assert card["code"] == listed_agent["code"]
    assert card["name"] == "Support Assistant"
    assert card["description"] == "Answers customer questions"
    assert card["tags"] == ["support"]
    assert card["owner_id"] == listed_agent["owner_id"]
    assert card["owner_name"] == "Test Admin"
    assert card["prod_version_no"] == version["version_no"] == 1
    assert card["prod_released_at"] == release["released_at"]
    assert card["listed_at"] == listed.json()["listed_at"]

    # 下架后立即从广场消失
    unlisted = await _set_listing(api_client, admin_headers, listed_agent["id"], False)
    assert unlisted.status_code == 200, unlisted.text
    assert unlisted.json()["listed"] is False
    assert (await _plaza(api_client, admin_headers))["total"] == 0
    # 从未上架的 agent 始终不收录
    assert (await _plaza(api_client, admin_headers))["total"] == 0
    assert unlisted_agent["id"] != listed_agent["id"]


async def test_listing_does_not_touch_status_or_releases(
    api_client: httpx.AsyncClient, org_env: OrgEnv, admin_headers: dict[str, str]
) -> None:
    agent, version, release = await _published_agent(api_client, admin_headers)
    before_detail = await api_client.get(f"/api/v1/agents/{agent['id']}", headers=admin_headers)
    assert before_detail.status_code == 200, before_detail.text
    before = before_detail.json()
    assert before["status"] == "ACTIVE"
    assert before["listing"] == {"listed": False, "listed_at": None}
    releases_before = await api_client.get(f"/api/v1/agents/{agent['id']}/releases", headers=admin_headers)
    pointer_before = await api_client.get(
        f"/api/v1/agents/{agent['id']}/pointers/PROD", headers=admin_headers
    )

    assert (await _set_listing(api_client, admin_headers, agent["id"], True)).status_code == 200

    after_detail = await api_client.get(f"/api/v1/agents/{agent['id']}", headers=admin_headers)
    after = after_detail.json()
    assert after["status"] == before["status"] == "ACTIVE"
    assert after["updated_at"] == before["updated_at"]
    assert after["listing"]["listed"] is True
    assert after["listing"]["listed_at"] is not None
    assert after["environments"] == before["environments"]
    releases_after = await api_client.get(f"/api/v1/agents/{agent['id']}/releases", headers=admin_headers)
    assert releases_after.json() == releases_before.json()
    pointer_after = await api_client.get(f"/api/v1/agents/{agent['id']}/pointers/PROD", headers=admin_headers)
    assert pointer_after.json() == pointer_before.json()

    # 幂等：重复上架不改变 listed_at
    again = await _set_listing(api_client, admin_headers, agent["id"], True)
    assert again.status_code == 200, again.text
    assert again.json()["listed_at"] == after["listing"]["listed_at"]

    # 管理列表可按 listed 过滤，且返回 listing 字段
    listed_list = await api_client.get("/api/v1/agents", headers=admin_headers, params={"listed": True})
    assert [item["id"] for item in listed_list.json()["items"]] == [agent["id"]]
    assert listed_list.json()["items"][0]["listing"]["listed"] is True
    unlisted_list = await api_client.get("/api/v1/agents", headers=admin_headers, params={"listed": False})
    assert unlisted_list.json()["total"] == 0


async def test_inactive_listed_agent_stays_out_of_plaza(
    api_client: httpx.AsyncClient, org_env: OrgEnv, admin_headers: dict[str, str]
) -> None:
    agent, _, _ = await _published_agent(api_client, admin_headers)
    listed = await _set_listing(api_client, admin_headers, agent["id"], True)
    assert listed.status_code == 200, listed.text
    assert (await _plaza(api_client, admin_headers))["total"] == 1

    deactivated = await api_client.post(f"/api/v1/agents/{agent['id']}/deactivate", headers=admin_headers)
    assert deactivated.status_code == 200, deactivated.text
    assert deactivated.json()["status"] == "INACTIVE"
    # 停用不改 listing 状态，操作响应同样返回实际上架状态
    assert deactivated.json()["listing"]["listed"] is True
    assert deactivated.json()["environments"]["PROD"] is not None
    assert (await _plaza(api_client, admin_headers))["total"] == 0

    # 恢复启用后重新被收录（上架状态未在停用期间丢失）
    activated = await api_client.post(f"/api/v1/agents/{agent['id']}/activate", headers=admin_headers)
    assert activated.status_code == 200, activated.text
    assert activated.json()["status"] == "ACTIVE"
    assert activated.json()["listing"]["listed"] is True
    assert activated.json()["environments"]["PROD"] is not None
    body = await _plaza(api_client, admin_headers)
    assert [item["id"] for item in body["items"]] == [agent["id"]]


async def test_listing_requires_prod_release(
    api_client: httpx.AsyncClient, org_env: OrgEnv, admin_headers: dict[str, str]
) -> None:
    agent = await create_agent(api_client, admin_headers)
    response = await _set_listing(api_client, admin_headers, agent["id"], True)
    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == "AGENT_NOT_PUBLISHED_IN_PROD"

    # 下架不要求 PROD 已发布
    unlisted = await _set_listing(api_client, admin_headers, agent["id"], False)
    assert unlisted.status_code == 200, unlisted.text
    assert unlisted.json() == {"listed": False, "listed_at": None}
    assert (await _plaza(api_client, admin_headers))["total"] == 0


async def test_plaza_follows_prod_pointer_without_changing_listing(
    api_client: httpx.AsyncClient, org_env: OrgEnv, admin_headers: dict[str, str]
) -> None:
    agent, version_one, release_one = await _published_agent(api_client, admin_headers)
    listed = await _set_listing(api_client, admin_headers, agent["id"], True)
    assert listed.status_code == 200, listed.text
    listed_at = listed.json()["listed_at"]

    card = (await _plaza(api_client, admin_headers))["items"][0]
    assert card["prod_version_no"] == version_one["version_no"] == 1

    model = await create_model(api_client, admin_headers)
    prompt_version = await create_prompt_version(api_client, admin_headers)
    version_two = await create_agent_version(
        api_client,
        admin_headers,
        agent["id"],
        model_id=model["id"],
        prompt_version_id=prompt_version["id"],
    )
    release_two = await _publish(api_client, admin_headers, agent["id"], version_two["id"], "PROD")
    card = (await _plaza(api_client, admin_headers))["items"][0]
    assert card["prod_version_no"] == 2
    assert card["prod_released_at"] == release_two["released_at"]
    assert card["listed_at"] == listed_at
    detail = (await api_client.get(f"/api/v1/agents/{agent['id']}", headers=admin_headers)).json()
    assert detail["listing"] == {"listed": True, "listed_at": listed_at}

    rollback = await api_client.post(
        f"/api/v1/agents/{agent['id']}/rollback",
        headers=admin_headers,
        json={"env": "PROD", "release_id": release_one["release_id"]},
    )
    assert rollback.status_code == 200, rollback.text
    card = (await _plaza(api_client, admin_headers))["items"][0]
    assert card["prod_version_no"] == version_one["version_no"] == 1
    assert card["listed_at"] == listed_at


async def test_plaza_permissions(
    api_client: httpx.AsyncClient, org_env: OrgEnv, admin_headers: dict[str, str]
) -> None:
    agent, _, _ = await _published_agent(api_client, admin_headers)
    assert (await _set_listing(api_client, admin_headers, agent["id"], True)).status_code == 200

    # 仅 agent:read 的成员可访问广场（内置 member 角色具备 agent:read，无 agent:manage）
    member, member_headers = await _create_user(api_client, admin_headers, role_codes=["member"])
    me = (await api_client.get("/api/v1/auth/me", headers=member_headers)).json()
    assert "agent:read" in me["permissions"]
    assert "agent:manage" not in me["permissions"]
    assert (await _plaza(api_client, member_headers))["total"] == 1
    forbidden = await _set_listing(api_client, member_headers, agent["id"], False)
    assert forbidden.status_code == 403, forbidden.text
    forbidden_access = await api_client.post(
        f"/api/v1/agents/{agent['id']}/listing/access",
        headers=member_headers,
        json={"subjects": []},
    )
    assert forbidden_access.status_code == 403, forbidden_access.text

    # 只有 run:read 的角色不能访问广场
    reader_role = await api_client.post(
        "/api/v1/roles",
        headers=admin_headers,
        json={"code": f"reader-{suffix()}", "name": "Reader", "permission_codes": ["run:read"]},
    )
    assert reader_role.status_code == 201, reader_role.text
    _, reader_headers = await _create_user(api_client, admin_headers, role_codes=[reader_role.json()["code"]])
    denied = await api_client.get("/api/v1/plaza/agents", headers=reader_headers)
    assert denied.status_code == 403, denied.text
    assert member["id"] != org_env.user_id


async def test_visibility_access_filters_plaza_only(
    api_client: httpx.AsyncClient, org_env: OrgEnv, admin_headers: dict[str, str]
) -> None:
    agent, _, _ = await _published_agent(api_client, admin_headers)
    assert (await _set_listing(api_client, admin_headers, agent["id"], True)).status_code == 200

    custom_role = await api_client.post(
        "/api/v1/roles",
        headers=admin_headers,
        json={
            "code": f"plaza-role-{suffix()}",
            "name": "Plaza Role",
            "permission_codes": ["agent:read"],
        },
    )
    assert custom_role.status_code == 201, custom_role.text
    department = await api_client.post(
        "/api/v1/departments", headers=admin_headers, json={"name": f"Dept {suffix()}"}
    )
    assert department.status_code == 201, department.text
    department_id = department.json()["id"]

    allowed_user, allowed_headers = await _create_user(api_client, admin_headers, role_codes=["member"])
    role_user, role_headers = await _create_user(
        api_client, admin_headers, role_codes=[custom_role.json()["code"]]
    )
    dept_user, dept_headers = await _create_user(
        api_client, admin_headers, department_id=department_id, role_codes=["member"]
    )
    outsider, outsider_headers = await _create_user(api_client, admin_headers, role_codes=["member"])

    # 无配置：默认对所有具备 agent:read 的成员可见
    for headers in (allowed_headers, role_headers, dept_headers, outsider_headers):
        assert [item["id"] for item in (await _plaza(api_client, headers))["items"]] == [agent["id"]]

    configured = await api_client.post(
        f"/api/v1/agents/{agent['id']}/listing/access",
        headers=admin_headers,
        json={
            "subjects": [
                {"type": "USER", "id": allowed_user["id"]},
                {"type": "ROLE", "id": custom_role.json()["id"]},
                {"type": "DEPARTMENT", "id": department_id},
            ]
        },
    )
    assert configured.status_code == 200, configured.text
    saved = await api_client.get(f"/api/v1/agents/{agent['id']}/listing/access", headers=admin_headers)
    assert saved.status_code == 200, saved.text
    assert sorted((item["type"], item["id"]) for item in saved.json()["subjects"]) == sorted(
        [
            ("USER", allowed_user["id"]),
            ("ROLE", custom_role.json()["id"]),
            ("DEPARTMENT", department_id),
        ]
    )

    assert (await _plaza(api_client, allowed_headers))["total"] == 1
    assert (await _plaza(api_client, role_headers))["total"] == 1
    assert (await _plaza(api_client, dept_headers))["total"] == 1
    assert (await _plaza(api_client, outsider_headers))["total"] == 0

    # 不影响管理列表
    managed = await api_client.get("/api/v1/agents", params={"q": agent["code"]}, headers=outsider_headers)
    assert managed.status_code == 200, managed.text
    assert [item["id"] for item in managed.json()["items"]] == [agent["id"]]

    # 下架保留可见范围配置，重新上架无需重配
    assert (await _set_listing(api_client, admin_headers, agent["id"], False)).status_code == 200
    saved_after_unlist = await api_client.get(
        f"/api/v1/agents/{agent['id']}/listing/access", headers=admin_headers
    )
    assert len(saved_after_unlist.json()["subjects"]) == 3
    assert (await _plaza(api_client, allowed_headers))["total"] == 0
    assert (await _set_listing(api_client, admin_headers, agent["id"], True)).status_code == 200
    assert (await _plaza(api_client, allowed_headers))["total"] == 1
    assert (await _plaza(api_client, outsider_headers))["total"] == 0

    # 清空配置恢复默认全成员可见
    cleared = await api_client.post(
        f"/api/v1/agents/{agent['id']}/listing/access",
        headers=admin_headers,
        json={"subjects": []},
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["subjects"] == []
    assert (await _plaza(api_client, outsider_headers))["total"] == 1


async def test_visibility_access_does_not_block_invocation(
    api_client: httpx.AsyncClient,
    org_env: OrgEnv,
    admin_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    use_model(monkeypatch, StaticModel(content="hi"))
    agent, _, _ = await _published_agent(api_client, admin_headers)
    assert (await _set_listing(api_client, admin_headers, agent["id"], True)).status_code == 200
    outsider, outsider_headers = await _create_user(api_client, admin_headers, role_codes=["member"])
    configured = await api_client.post(
        f"/api/v1/agents/{agent['id']}/listing/access",
        headers=admin_headers,
        json={"subjects": [{"type": "USER", "id": str(uuid.uuid4())}]},
    )
    assert configured.status_code == 200, configured.text
    assert (await _plaza(api_client, outsider_headers))["total"] == 0

    response = await api_client.post(
        f"/api/v1/agents/{agent['id']}/invoke",
        headers=outsider_headers,
        json={"env": "PROD", "input": {}},
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "SUCCESS"
    assert outsider["id"]
