"""Skill 集成测试的公共构造器（非测试文件）。"""

from __future__ import annotations

from typing import Any

import httpx

from tests.integration.agent_helpers import suffix


async def create_draft_skill(
    api_client: httpx.AsyncClient,
    headers: dict[str, str],
    *,
    code: str | None = None,
    name: str = "天气助手",
    description: str = "查询天气时使用",
) -> dict[str, Any]:
    response = await api_client.post(
        "/api/v1/skills",
        headers=headers,
        json={
            "code": code or f"skill-{suffix()}",
            "name": name,
            "description": description,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


async def add_skill_version(
    api_client: httpx.AsyncClient,
    headers: dict[str, str],
    skill_id: str,
    *,
    body: str = "先确认城市，再调用工具查询天气。",
    tool_version_ids: list[str] | None = None,
    load_mode: str = "always",
    note: str | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "body": body,
        "tool_version_ids": tool_version_ids or [],
        "load_mode": load_mode,
    }
    if note is not None:
        payload["note"] = note
    response = await api_client.post(
        f"/api/v1/skills/{skill_id}/versions", headers=headers, json=payload
    )
    assert response.status_code == 201, response.text
    return response.json()


async def create_skill(
    api_client: httpx.AsyncClient,
    headers: dict[str, str],
    *,
    body: str = "先确认城市，再调用工具查询天气。",
    tool_version_ids: list[str] | None = None,
    grant: bool = True,
    code: str | None = None,
    name: str = "天气助手",
    description: str = "查询天气时使用",
) -> tuple[dict[str, Any], dict[str, Any]]:
    skill = await create_draft_skill(
        api_client, headers, code=code, name=name, description=description
    )
    version = await add_skill_version(
        api_client,
        headers,
        skill["id"],
        body=body,
        tool_version_ids=tool_version_ids,
    )
    if grant:
        granted = await api_client.post(f"/api/v1/skills/{skill['id']}/grant", headers=headers)
        assert granted.status_code == 204, granted.text
    detail = await api_client.get(f"/api/v1/skills/{skill['id']}", headers=headers)
    assert detail.status_code == 200, detail.text
    return detail.json(), version
