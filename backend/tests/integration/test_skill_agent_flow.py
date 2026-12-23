"""Skill 与 Agent/执行联动：装配、复检、预览、注入、运行记录与版本对比。"""

from __future__ import annotations

import json
import uuid

import httpx
import pytest

from agent_platform.contexts.execution.application.invocation_service import invocation_service
from agent_platform.contexts.execution.domain.ports import (
    ModelRequest,
    ModelResponse,
    ToolCall,
    ToolResult,
)
from agent_platform.contexts.insight.infrastructure.repositories import ToolCallRepository
from agent_platform.shared.db import session_scope
from tests.integration.agent_helpers import (
    add_tool_version,
    create_agent,
    create_agent_version,
    create_model,
    create_prompt_version,
    create_tool_version,
)
from tests.integration.conftest import TenantEnv
from tests.integration.skill_helpers import add_skill_version, create_skill


class StaticModel:
    def __init__(self, *, content: str = "hello") -> None:
        self.content = content
        self.requests: list[ModelRequest] = []

    async def chat(self, request: ModelRequest) -> ModelResponse:
        self.requests.append(request)
        return ModelResponse(content=self.content, input_tokens=10, output_tokens=5)


class ToolCallingModel:
    def __init__(self, tool_code: str) -> None:
        self.tool_code = tool_code
        self.requests: list[ModelRequest] = []
        self.calls = 0

    async def chat(self, request: ModelRequest) -> ModelResponse:
        self.requests.append(request)
        self.calls += 1
        if self.calls == 1:
            return ModelResponse(
                content="",
                tool_calls=(ToolCall(id="call-1", name=self.tool_code, arguments={"text": "hi"}),),
                input_tokens=5,
                output_tokens=2,
            )
        return ModelResponse(content="done", input_tokens=3, output_tokens=4)


class EchoTool:
    def __init__(self) -> None:
        self.calls = 0

    async def invoke(self, *, tool_code, tool_version_id, arguments) -> ToolResult:
        del tool_code, tool_version_id
        self.calls += 1
        return ToolResult(ok=True, content=json.dumps({"ok": True, "text": arguments["text"]}))


def use_model(monkeypatch: pytest.MonkeyPatch, model) -> None:
    async def factory(actor, snapshot, timeout_s):
        del actor, snapshot, timeout_s
        return model

    monkeypatch.setattr(invocation_service, "_model_factory", factory)


def use_tool(monkeypatch: pytest.MonkeyPatch, tool) -> None:
    monkeypatch.setattr(invocation_service, "_tool_factory", lambda actor: tool)


async def _publish(
    api_client: httpx.AsyncClient,
    headers: dict[str, str],
    agent_id: str,
    version_id: str,
    env: str = "DEV",
) -> httpx.Response:
    return await api_client.post(
        f"/api/v1/agents/{agent_id}/releases",
        headers=headers,
        json={"agent_version_id": version_id, "env": env},
    )


async def test_mount_skill_expands_tools_and_freezes_snapshot(
    api_client: httpx.AsyncClient,
    tenant_env: TenantEnv,
    admin_headers: dict[str, str],
) -> None:
    model = await create_model(api_client, admin_headers)
    prompt_version = await create_prompt_version(api_client, admin_headers)
    tool_one = await create_tool_version(api_client, admin_headers)
    tool_two = await create_tool_version(api_client, admin_headers)
    skill, version = await create_skill(
        api_client,
        admin_headers,
        body="技能正文逐字固化",
        tool_version_ids=[tool_one["id"], tool_two["id"]],
    )
    agent = await create_agent(api_client, admin_headers)

    first = await create_agent_version(
        api_client,
        admin_headers,
        agent["id"],
        model_id=model["id"],
        prompt_version_id=prompt_version["id"],
        skills=[{"skill_version_id": version["id"]}],
    )
    snapshot = first["snapshot"]
    assert snapshot["snapshot_schema_version"] == 2
    assert len(snapshot["skills"]) == 1
    skill_snapshot = snapshot["skills"][0]
    assert skill_snapshot["skill_id"] == skill["id"]
    assert skill_snapshot["skill_code"] == skill["code"]
    assert skill_snapshot["skill_version_id"] == version["id"]
    assert skill_snapshot["version_no"] == 1
    assert skill_snapshot["load_mode"] == "always"
    assert skill_snapshot["description"] == "查询天气时使用"
    assert skill_snapshot["body"] == "技能正文逐字固化"
    assert [item["tool_version_id"] for item in skill_snapshot["tools"]] == [
        tool_one["id"],
        tool_two["id"],
    ]
    assert [item["tool_version_id"] for item in snapshot["tools"]] == [
        tool_one["id"],
        tool_two["id"],
    ]
    assert {tuple(item["sources"]) for item in snapshot["tools"]} == {
        (f"skill:{skill['code']}",)
    }

    second = await create_agent_version(
        api_client,
        admin_headers,
        agent["id"],
        model_id=model["id"],
        prompt_version_id=prompt_version["id"],
        skills=[{"skill_version_id": version["id"]}],
    )
    assert second["config_hash"] == first["config_hash"]

    readiness = await api_client.get(
        f"/api/v1/agents/{agent['id']}/versions/{first['id']}/readiness",
        headers=admin_headers,
    )
    assert readiness.status_code == 200, readiness.text
    readiness_body = readiness.json()
    assert readiness_body["ready"] is True
    roles = [item["role"] for item in readiness_body["bindings"]]
    assert roles == ["MODEL", "PROMPT", "SKILL", "TOOL", "TOOL"]
    skill_binding = next(item for item in readiness_body["bindings"] if item["role"] == "SKILL")
    assert skill_binding["available"] is True
    assert skill_binding["resource_id"] == skill["id"]
    assert skill_binding["resource_version_id"] == version["id"]

    # 同一工具同时来源显式与 Skill 时合并来源，不产生重复工具
    third = await create_agent_version(
        api_client,
        admin_headers,
        agent["id"],
        model_id=model["id"],
        prompt_version_id=prompt_version["id"],
        tool_version_ids=[tool_one["id"]],
        skills=[{"skill_version_id": version["id"]}],
    )
    assert [item["tool_version_id"] for item in third["snapshot"]["tools"]] == [
        tool_one["id"],
        tool_two["id"],
    ]
    assert third["snapshot"]["tools"][0]["sources"] == ["explicit", f"skill:{skill['code']}"]

    # Skill 产生新版本不影响旧 Agent 版本快照与摘要
    await add_skill_version(
        api_client, admin_headers, skill["id"], body="新版正文", tool_version_ids=[tool_one["id"]]
    )
    reloaded = await api_client.get(
        f"/api/v1/agent-versions/{first['id']}", headers=admin_headers
    )
    assert reloaded.status_code == 200, reloaded.text
    assert reloaded.json()["snapshot"]["skills"][0]["body"] == "技能正文逐字固化"
    assert reloaded.json()["config_hash"] == first["config_hash"]


async def test_mount_skill_conflicts_and_unavailable_skills_are_rejected(
    api_client: httpx.AsyncClient,
    admin_headers: dict[str, str],
) -> None:
    model = await create_model(api_client, admin_headers)
    prompt_version = await create_prompt_version(api_client, admin_headers)
    agent = await create_agent(api_client, admin_headers)

    tool_v1 = await create_tool_version(api_client, admin_headers)
    tool_v2 = await add_tool_version(api_client, admin_headers, tool_v1["tool_id"])
    skill, version = await create_skill(
        api_client, admin_headers, tool_version_ids=[tool_v2["id"]]
    )
    conflict = await api_client.post(
        f"/api/v1/agents/{agent['id']}/versions",
        headers=admin_headers,
        json={
            "model_id": model["id"],
            "prompt_version_id": prompt_version["id"],
            "tool_version_ids": [tool_v1["id"]],
            "skills": [{"skill_version_id": version["id"]}],
        },
    )
    assert conflict.status_code == 409, conflict.text
    error = conflict.json()["error"]
    assert error["code"] == "RESOURCE_UNAVAILABLE"
    detail = next(item for item in error["details"] if item["field"] == "tool_version_ids")
    assert detail["tool_code"] == tool_v1["tool_code"]
    assert "conflicting versions" in detail["reason"]
    versions = await api_client.get(
        f"/api/v1/agents/{agent['id']}/versions", headers=admin_headers
    )
    assert versions.json() == []

    ungranted, ungranted_version = await create_skill(
        api_client, admin_headers, grant=False
    )
    forbidden = await api_client.post(
        f"/api/v1/agents/{agent['id']}/versions",
        headers=admin_headers,
        json={
            "model_id": model["id"],
            "prompt_version_id": prompt_version["id"],
            "skills": [{"skill_version_id": ungranted_version["id"]}],
        },
    )
    assert forbidden.status_code == 409, forbidden.text
    detail = forbidden.json()["error"]["details"][0]
    assert detail["skill_code"] == ungranted["code"]
    assert detail["reason"] == "skill is not granted"

    disabled = await api_client.patch(
        f"/api/v1/skills/{skill['id']}/status",
        headers=admin_headers,
        json={"status": "DISABLED"},
    )
    assert disabled.status_code == 200, disabled.text
    disabled_version = await api_client.post(
        f"/api/v1/agents/{agent['id']}/versions",
        headers=admin_headers,
        json={
            "model_id": model["id"],
            "prompt_version_id": prompt_version["id"],
            "skills": [{"skill_version_id": version["id"]}],
        },
    )
    assert disabled_version.status_code == 409, disabled_version.text
    detail = disabled_version.json()["error"]["details"][0]
    assert detail["skill_code"] == skill["code"]
    assert detail["reason"] == "skill is disabled"

    invalid_mode = await api_client.post(
        f"/api/v1/agents/{agent['id']}/versions",
        headers=admin_headers,
        json={
            "model_id": model["id"],
            "prompt_version_id": prompt_version["id"],
            "skills": [{"skill_version_id": version["id"], "mode": "on_demand"}],
        },
    )
    assert invalid_mode.status_code == 422, invalid_mode.text
    assert invalid_mode.json()["error"]["details"][0]["field"] == "load_mode"


async def test_preview_with_unsaved_skill_matches_saved_version_readiness(
    api_client: httpx.AsyncClient,
    admin_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    use_model(monkeypatch, StaticModel(content="preview with skill"))
    model = await create_model(api_client, admin_headers)
    prompt_version = await create_prompt_version(api_client, admin_headers)
    tool = await create_tool_version(api_client, admin_headers)
    skill, version = await create_skill(
        api_client, admin_headers, tool_version_ids=[tool["id"]]
    )
    agent = await create_agent(api_client, admin_headers)
    payload = {
        "model_id": model["id"],
        "prompt_version_id": prompt_version["id"],
        "tool_version_ids": [],
        "skills": [{"skill_version_id": version["id"]}],
        "input": {},
    }
    preview = await api_client.post(
        f"/api/v1/agents/{agent['id']}/preview", headers=admin_headers, json=payload
    )
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["status"] == "SUCCESS"
    preview_snapshot = body["preview_snapshot"]
    assert preview_snapshot["snapshot_schema_version"] == 2
    assert preview_snapshot["skills"][0]["skill_code"] == skill["code"]
    assert [item["tool_version_id"] for item in preview_snapshot["tools"]] == [tool["id"]]
    assert preview_snapshot["tools"][0]["sources"] == [f"skill:{skill['code']}"]

    saved = await api_client.post(
        f"/api/v1/agents/{agent['id']}/versions",
        headers=admin_headers,
        json={
            "model_id": model["id"],
            "prompt_version_id": prompt_version["id"],
            "tool_version_ids": [],
            "skills": [{"skill_version_id": version["id"]}],
        },
    )
    assert saved.status_code == 201, saved.text
    assert saved.json()["config_hash"] == body["config_hash"]
    readiness = await api_client.get(
        f"/api/v1/agents/{agent['id']}/versions/{saved.json()['id']}/readiness",
        headers=admin_headers,
    )
    assert readiness.status_code == 200, readiness.text
    bindings = readiness.json()["bindings"]
    assert next(item for item in bindings if item["role"] == "SKILL")["available"] is True
    assert next(item for item in bindings if item["role"] == "TOOL")["available"] is True


async def test_publish_and_invoke_fail_closed_on_skill_or_inner_tool_problems(
    api_client: httpx.AsyncClient,
    tenant_env: TenantEnv,
    admin_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    model = await create_model(api_client, admin_headers)
    prompt_version = await create_prompt_version(api_client, admin_headers)
    tool = await create_tool_version(api_client, admin_headers)
    skill, version = await create_skill(
        api_client, admin_headers, tool_version_ids=[tool["id"]]
    )
    agent = await create_agent(api_client, admin_headers)
    agent_version = await create_agent_version(
        api_client,
        admin_headers,
        agent["id"],
        model_id=model["id"],
        prompt_version_id=prompt_version["id"],
        skills=[{"skill_version_id": version["id"]}],
    )
    published = await _publish(api_client, admin_headers, agent["id"], agent_version["id"])
    assert published.status_code == 201, published.text

    async def assert_publish_rejected() -> dict:
        response = await _publish(
            api_client, admin_headers, agent["id"], agent_version["id"], env="TEST"
        )
        assert response.status_code == 409, response.text
        error = response.json()["error"]
        assert error["code"] == "RESOURCE_UNAVAILABLE"
        return error["details"]

    # 1) Skill 被停用：发布与调用均失败关闭
    disabled = await api_client.patch(
        f"/api/v1/skills/{skill['id']}/status",
        headers=admin_headers,
        json={"status": "DISABLED"},
    )
    assert disabled.status_code == 200, disabled.text
    details = await assert_publish_rejected()
    skill_detail = next(item for item in details if item["field"] == "skills")
    assert skill_detail["skill_code"] == skill["code"]
    assert skill_detail["reason"] == "skill is disabled"

    use_model(monkeypatch, StaticModel())
    invoked = await api_client.post(
        f"/api/v1/agents/{agent['id']}/invoke",
        headers=admin_headers,
        json={"env": "DEV", "input": {}},
    )
    assert invoked.status_code == 409, invoked.text
    assert invoked.json()["error"]["code"] == "RESOURCE_UNAVAILABLE"
    runs = await api_client.get("/api/v1/runs", headers=admin_headers)
    assert runs.json()["total"] == 0

    # 2) Skill 授权被撤销
    enabled = await api_client.patch(
        f"/api/v1/skills/{skill['id']}/status",
        headers=admin_headers,
        json={"status": "ACTIVE"},
    )
    assert enabled.status_code == 200, enabled.text
    revoked = await api_client.delete(
        f"/api/v1/skills/{skill['id']}/grant", headers=admin_headers
    )
    assert revoked.status_code == 204, revoked.text
    details = await assert_publish_rejected()
    skill_detail = next(item for item in details if item["field"] == "skills")
    assert skill_detail["skill_code"] == skill["code"]
    assert skill_detail["reason"] == "skill is not granted"

    # 3) Skill 内部工具被撤销授权：错误能定位到具体工具与带入它的 Skill
    regranted = await api_client.post(f"/api/v1/skills/{skill['id']}/grant", headers=admin_headers)
    assert regranted.status_code == 204, regranted.text
    tool_revoked = await api_client.delete(
        f"/api/v1/tools/{tool['tool_id']}/grant", headers=admin_headers
    )
    assert tool_revoked.status_code == 204, tool_revoked.text
    details = await assert_publish_rejected()
    tool_detail = next(item for item in details if item["field"] == "tool_version_ids")
    assert tool_detail["tool_code"] == tool["tool_code"]
    assert tool_detail["resource_id"] == tool["id"]
    assert tool_detail["skill_code"] == skill["code"]
    assert tool_detail["reason"] == "tool is not granted"


async def test_invoke_records_skill_injection_tools_applied_skills_and_trace(
    api_client: httpx.AsyncClient,
    tenant_env: TenantEnv,
    admin_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tool = await create_tool_version(api_client, admin_headers)
    body = "先确认城市。\n然后调用 echo 工具。"
    skill, version = await create_skill(
        api_client, admin_headers, body=body, tool_version_ids=[tool["id"]]
    )
    model = await create_model(api_client, admin_headers)
    prompt_version = await create_prompt_version(api_client, admin_headers)
    agent = await create_agent(api_client, admin_headers)
    agent_version = await create_agent_version(
        api_client,
        admin_headers,
        agent["id"],
        model_id=model["id"],
        prompt_version_id=prompt_version["id"],
        skills=[{"skill_version_id": version["id"]}],
    )
    published = await _publish(api_client, admin_headers, agent["id"], agent_version["id"])
    assert published.status_code == 201, published.text

    scripted_model = ToolCallingModel(tool["tool_code"])
    echo = EchoTool()
    use_model(monkeypatch, scripted_model)
    use_tool(monkeypatch, echo)

    invoked = await api_client.post(
        f"/api/v1/agents/{agent['id']}/invoke",
        headers=admin_headers,
        json={"env": "DEV", "input": {}},
    )
    assert invoked.status_code == 200, invoked.text
    assert invoked.json()["status"] == "SUCCESS"
    assert invoked.json()["output"] == "done"
    assert echo.calls == 1

    first_messages = scripted_model.requests[0].messages
    assert [item.role for item in first_messages] == ["system", "system"]
    skill_content = first_messages[1].content
    assert f"## Skill: {skill['name']} ({skill['code']} v1)" in skill_content
    assert body in skill_content
    assert first_messages[0].content == "You are a support agent."

    run_id = invoked.json()["run_id"]
    run = await api_client.get(f"/api/v1/runs/{run_id}", headers=admin_headers)
    assert run.status_code == 200, run.text
    applied = run.json()["applied_skills"]
    assert applied == [
        {
            "skill_id": skill["id"],
            "skill_code": skill["code"],
            "skill_version_id": version["id"],
            "version_no": 1,
        }
    ]
    assert body not in json.dumps(applied, ensure_ascii=False)

    trace = await api_client.get(f"/api/v1/runs/{run_id}/trace", headers=admin_headers)
    assert trace.status_code == 200, trace.text
    trace_body = trace.json()
    assert trace_body["run"]["applied_skills"] == applied
    tool_entries = [entry for entry in trace_body["entries"] if entry["type"] == "TOOL_CALL"]
    assert len(tool_entries) == 1
    assert tool_entries[0]["label"] == tool["tool_code"]
    assert tool_entries[0]["status"] == "SUCCESS"

    listed = await api_client.get("/api/v1/runs", headers=admin_headers)
    assert listed.status_code == 200, listed.text
    assert listed.json()["items"][0]["applied_skills"] == applied

    async with session_scope(tenant_env.tenant_id) as session:
        calls = await ToolCallRepository().list_for_run(
            session, tenant_id=tenant_env.tenant_id, run_id=uuid.UUID(run_id)
        )
    assert len(calls) == 1
    assert str(calls[0].tool_version_id) == tool["id"]


async def test_run_without_skill_has_null_applied_skills(
    api_client: httpx.AsyncClient,
    tenant_env: TenantEnv,
    admin_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    use_model(monkeypatch, StaticModel(content="no skill"))
    model = await create_model(api_client, admin_headers)
    prompt_version = await create_prompt_version(api_client, admin_headers)
    agent = await create_agent(api_client, admin_headers)
    agent_version = await create_agent_version(
        api_client,
        admin_headers,
        agent["id"],
        model_id=model["id"],
        prompt_version_id=prompt_version["id"],
    )
    published = await _publish(api_client, admin_headers, agent["id"], agent_version["id"])
    assert published.status_code == 201, published.text

    invoked = await api_client.post(
        f"/api/v1/agents/{agent['id']}/invoke",
        headers=admin_headers,
        json={"env": "DEV", "input": {}},
    )
    assert invoked.status_code == 200, invoked.text
    run_id = invoked.json()["run_id"]
    run = await api_client.get(f"/api/v1/runs/{run_id}", headers=admin_headers)
    assert run.status_code == 200, run.text
    assert run.json()["applied_skills"] is None
    trace = await api_client.get(f"/api/v1/runs/{run_id}/trace", headers=admin_headers)
    assert trace.status_code == 200, trace.text
    assert trace.json()["run"]["applied_skills"] is None


async def test_agent_version_diff_exposes_skill_changes_and_tool_sources(
    api_client: httpx.AsyncClient,
    admin_headers: dict[str, str],
) -> None:
    model = await create_model(api_client, admin_headers)
    prompt_version = await create_prompt_version(api_client, admin_headers)
    tool_a1 = await create_tool_version(api_client, admin_headers)
    tool_a2 = await create_tool_version(api_client, admin_headers)
    tool_b = await create_tool_version(api_client, admin_headers)

    skill_a, a_v1 = await create_skill(
        api_client,
        admin_headers,
        code=f"alpha-{uuid.uuid4().hex[:6]}",
        tool_version_ids=[tool_a1["id"]],
    )
    a_v2 = await add_skill_version(
        api_client,
        admin_headers,
        skill_a["id"],
        body="Alpha V2 正文",
        tool_version_ids=[tool_a2["id"]],
    )
    skill_b, b_v1 = await create_skill(
        api_client,
        admin_headers,
        code=f"beta-{uuid.uuid4().hex[:6]}",
        tool_version_ids=[tool_b["id"]],
    )
    agent = await create_agent(api_client, admin_headers)

    base = await create_agent_version(
        api_client,
        admin_headers,
        agent["id"],
        model_id=model["id"],
        prompt_version_id=prompt_version["id"],
        skills=[{"skill_version_id": a_v1["id"]}],
    )
    target = await create_agent_version(
        api_client,
        admin_headers,
        agent["id"],
        model_id=model["id"],
        prompt_version_id=prompt_version["id"],
        skills=[{"skill_version_id": a_v2["id"]}, {"skill_version_id": b_v1["id"]}],
    )

    diff = await api_client.get(
        "/api/v1/agent-versions/diff",
        headers=admin_headers,
        params={"base_version_id": base["id"], "target_version_id": target["id"]},
    )
    assert diff.status_code == 200, diff.text
    body = diff.json()
    assert body["identical"] is False
    assert body["skills"]["added"][0]["skill_code"] == skill_b["code"]
    assert [item["skill_code"] for item in body["skills"]["changed"]] == [skill_a["code"]]
    assert body["skills"]["changed"][0]["base"]["version_no"] == 1
    assert body["skills"]["changed"][0]["target"]["version_no"] == 2

    added_codes = {item["tool_code"]: item for item in body["tools"]["added"]}
    assert added_codes[tool_a2["tool_code"]]["sources"] == [f"skill:{skill_a['code']}"]
    assert added_codes[tool_b["tool_code"]]["sources"] == [f"skill:{skill_b['code']}"]
    removed_codes = {item["tool_code"]: item for item in body["tools"]["removed"]}
    assert removed_codes[tool_a1["tool_code"]]["sources"] == [f"skill:{skill_a['code']}"]

    without_a = await create_agent_version(
        api_client,
        admin_headers,
        agent["id"],
        model_id=model["id"],
        prompt_version_id=prompt_version["id"],
        skills=[{"skill_version_id": b_v1["id"]}],
    )
    removed_diff = await api_client.get(
        "/api/v1/agent-versions/diff",
        headers=admin_headers,
        params={"base_version_id": target["id"], "target_version_id": without_a["id"]},
    )
    assert removed_diff.status_code == 200, removed_diff.text
    removed_body = removed_diff.json()
    assert [item["skill_code"] for item in removed_body["skills"]["removed"]] == [
        skill_a["code"]
    ]
