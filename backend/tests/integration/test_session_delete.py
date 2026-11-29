"""调试台会话删除：同步不可见、归属与冲突、标识释放与审计留痕。"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy import text

from agent_platform.contexts.execution.application.invocation_service import invocation_service
from agent_platform.contexts.execution.application.session_purge_service import (
    session_purge_service,
)
from agent_platform.contexts.execution.domain.ports import ModelRequest, ModelResponse
from agent_platform.shared.db import system_session_scope
from tests.integration.agent_helpers import create_agent, create_model, suffix
from tests.integration.conftest import TenantEnv


class StaticModel:
    def __init__(self, *, content: str = "已收到") -> None:
        self.content = content

    async def chat(self, request: ModelRequest) -> ModelResponse:
        del request
        return ModelResponse(content=self.content, input_tokens=8, output_tokens=4)


def use_model(monkeypatch: pytest.MonkeyPatch, model: Any) -> None:
    async def factory(actor, snapshot, timeout_s):
        del actor, snapshot, timeout_s
        return model

    monkeypatch.setattr(invocation_service, "_model_factory", factory)


async def _create_prompt(api_client, headers: dict[str, str]) -> dict:
    created = await api_client.post(
        "/api/v1/prompts",
        headers=headers,
        json={
            "code": f"delete-prompt-{suffix()}",
            "name": "Delete QA",
            "messages": [{"role": "user", "content": "Q: {{question}}"}],
            "variables": [{"name": "question", "type": "string", "required": True}],
        },
    )
    assert created.status_code == 201, created.text
    versions = await api_client.get(
        f"/api/v1/prompts/{created.json()['id']}/versions", headers=headers
    )
    assert versions.status_code == 200, versions.text
    return versions.json()[0]


async def _agent_with_model(api_client, headers: dict[str, str]):
    model = await create_model(api_client, headers)
    prompt = await _create_prompt(api_client, headers)
    agent = await create_agent(api_client, headers)
    return agent, model, prompt


def _payload(model_id: str, prompt_version_id: str, *, session_key: str, text_value: str) -> dict:
    return {
        "env": "DEV",
        "model_id": model_id,
        "prompt_version_id": prompt_version_id,
        "tool_version_ids": [],
        "params": {},
        "policy": {"max_steps": 3},
        "input": {"question": text_value},
        "preview_session_id": session_key,
    }


async def _preview(api_client, headers: dict[str, str], agent_id: str, payload: dict) -> dict:
    response = await api_client.post(
        f"/api/v1/agents/{agent_id}/preview", headers=headers, json=payload
    )
    assert response.status_code == 200, response.text
    return response.json()


async def _sessions(api_client, headers: dict[str, str], agent_id: str, **params: Any) -> dict:
    response = await api_client.get(
        "/api/v1/sessions", headers=headers, params={"agent_id": agent_id, **params}
    )
    assert response.status_code == 200, response.text
    return response.json()


async def _history(api_client, headers: dict[str, str], session_id: str):
    return await api_client.get(f"/api/v1/sessions/{session_id}/history", headers=headers)


async def _delete(api_client, headers: dict[str, str], session_id: str):
    return await api_client.delete(f"/api/v1/sessions/{session_id}", headers=headers)


async def _register_member(api_client, tenant_env: TenantEnv) -> tuple[dict[str, str], uuid.UUID]:
    email = f"delete-member-{uuid.uuid4().hex[:8]}@example.com"
    password = "MemberPass123!"
    registered = await api_client.post(
        "/api/v1/auth/register",
        json={
            "tenant_code": tenant_env.tenant_code,
            "email": email,
            "password": password,
            "display_name": "Delete Member",
        },
    )
    assert registered.status_code == 201, registered.text
    login = await api_client.post(
        "/api/v1/auth/login",
        json={"tenant_code": tenant_env.tenant_code, "email": email, "password": password},
    )
    assert login.status_code == 200, login.text
    return (
        {"Authorization": f"Bearer {login.json()['access_token']}"},
        registered.json()["user_id"],
    )


async def _purge_member(user_id: uuid.UUID) -> None:
    async with system_session_scope() as session:
        for statement in (
            "delete from platform.membership where user_id = :uid",
            "delete from platform.user_role where user_id = :uid",
            "delete from platform.user_account where id = :uid",
        ):
            await session.execute(text(statement), {"uid": user_id})


async def _execute(statement: str, **params: Any) -> None:
    async with system_session_scope() as session:
        await session.execute(text(statement), params)


async def _one_preview_session(
    api_client, headers: dict[str, str], monkeypatch, *, text_value: str = "帮我梳理退款流程"
) -> tuple[dict, str]:
    use_model(monkeypatch, StaticModel())
    agent, model, prompt = await _agent_with_model(api_client, headers)
    key = f"del-{suffix()}"
    await _preview(
        api_client,
        headers,
        agent["id"],
        _payload(model["id"], prompt["id"], session_key=key, text_value=text_value),
    )
    item = (await _sessions(api_client, headers, agent["id"]))["items"][0]
    return agent, item["id"]


async def test_creator_delete_hides_session_and_releases_key(
    api_client, admin_headers: dict[str, str], monkeypatch
) -> None:
    agent, session_id = await _one_preview_session(api_client, admin_headers, monkeypatch)

    listed = await _sessions(api_client, admin_headers, agent["id"])
    assert listed["items"][0]["can_delete"] is True

    deleted = await _delete(api_client, admin_headers, session_id)
    assert deleted.status_code == 204, deleted.text
    assert deleted.text == ""

    after = await _sessions(api_client, admin_headers, agent["id"])
    assert after["total"] == 0
    assert after["items"] == []
    assert (await _history(api_client, admin_headers, session_id)).status_code == 404

    # 标识已释放：同一标识再发起对话按新会话处理，轮数从零开始
    use_model(monkeypatch, StaticModel(content="新的回答"))
    model = await create_model(api_client, admin_headers)
    prompt = await _create_prompt(api_client, admin_headers)
    await _preview(
        api_client,
        admin_headers,
        agent["id"],
        _payload(model["id"], prompt["id"], session_key="reuse-key", text_value="新问题"),
    )
    fresh = (await _sessions(api_client, admin_headers, agent["id"]))["items"][0]
    assert fresh["id"] != session_id
    assert fresh["turn_count"] == 1


async def test_deleted_key_can_be_reused_immediately(
    api_client, admin_headers: dict[str, str], monkeypatch
) -> None:
    use_model(monkeypatch, StaticModel())
    agent, model, prompt = await _agent_with_model(api_client, admin_headers)
    key = f"reuse-{suffix()}"
    payload = _payload(model["id"], prompt["id"], session_key=key, text_value="第一轮")
    await _preview(api_client, admin_headers, agent["id"], payload)
    first = (await _sessions(api_client, admin_headers, agent["id"]))["items"][0]

    assert (await _delete(api_client, admin_headers, first["id"])).status_code == 204

    # partial unique index 只约束未删除行：同一标识立即可复用，不会 500
    await _preview(
        api_client,
        admin_headers,
        agent["id"],
        _payload(model["id"], prompt["id"], session_key=key, text_value="第二轮"),
    )
    sessions = await _sessions(api_client, admin_headers, agent["id"])
    assert sessions["total"] == 1
    assert sessions["items"][0]["id"] != first["id"]
    assert sessions["items"][0]["turn_count"] == 1


async def test_delete_is_not_found_for_other_members(
    api_client, tenant_env: TenantEnv, admin_headers: dict[str, str], monkeypatch
) -> None:
    agent, session_id = await _one_preview_session(api_client, admin_headers, monkeypatch)
    member_headers, member_id = await _register_member(api_client, tenant_env)
    try:
        everyone = await _sessions(
            api_client, member_headers, agent["id"], mine_only="false"
        )
        others = [item for item in everyone["items"] if item["owned"] is False]
        assert others and others[0]["can_delete"] is False

        hidden = await _delete(api_client, member_headers, session_id)
        absent = await _delete(api_client, member_headers, str(uuid.uuid4()))
        assert hidden.status_code == absent.status_code == 404
        assert hidden.json()["error"]["code"] == absent.json()["error"]["code"]

        # 历史读取同样不泄露存在性：他人会话与不存在的会话响应除 trace_id 外一致
        other_history = await _history(api_client, member_headers, session_id)
        absent_history = await _history(api_client, member_headers, str(uuid.uuid4()))
        assert other_history.status_code == absent_history.status_code == 404
        other_error = other_history.json()["error"]
        absent_error = absent_history.json()["error"]
        assert other_error["code"] == absent_error["code"]
        assert other_error["message"] == absent_error["message"]

        # 会话未被删除
        assert (await _sessions(api_client, admin_headers, agent["id"]))["total"] == 1
    finally:
        await _purge_member(member_id)


async def test_ownerless_session_requires_admin(
    api_client, tenant_env: TenantEnv, admin_headers: dict[str, str], monkeypatch
) -> None:
    agent, session_id = await _one_preview_session(api_client, admin_headers, monkeypatch)
    await _execute(
        "update execution.execution_session set created_by = null where id = :sid",
        sid=session_id,
    )
    member_headers, member_id = await _register_member(api_client, tenant_env)
    try:
        member_view = await _sessions(api_client, member_headers, agent["id"])
        item = member_view["items"][0]
        # owned 对无归属会话恒为真，但删除入口必须按 can_delete 收敛
        assert item["owned"] is True
        assert item["can_delete"] is False

        admin_view = await _sessions(api_client, admin_headers, agent["id"])
        assert admin_view["items"][0]["can_delete"] is True

        assert (await _delete(api_client, member_headers, session_id)).status_code == 404
        assert (await _sessions(api_client, admin_headers, agent["id"]))["total"] == 1
        assert (await _delete(api_client, admin_headers, session_id)).status_code == 204
        assert (await _sessions(api_client, admin_headers, agent["id"]))["total"] == 0
    finally:
        await _purge_member(member_id)


async def test_busy_session_rejects_delete(
    api_client, admin_headers: dict[str, str], monkeypatch
) -> None:
    agent, session_id = await _one_preview_session(api_client, admin_headers, monkeypatch)
    await _execute(
        "update execution.execution_session "
        "set status = 'BUSY', busy_since = now() where id = :sid",
        sid=session_id,
    )

    rejected = await _delete(api_client, admin_headers, session_id)
    assert rejected.status_code == 409, rejected.text
    assert rejected.json()["error"]["code"] == "SESSION_BUSY"
    assert (await _sessions(api_client, admin_headers, agent["id"]))["total"] == 1
    assert (await _history(api_client, admin_headers, session_id)).status_code == 200


async def test_stale_busy_session_can_be_deleted(
    api_client, admin_headers: dict[str, str], monkeypatch
) -> None:
    agent, session_id = await _one_preview_session(api_client, admin_headers, monkeypatch)
    await _execute(
        "update execution.execution_session "
        "set status = 'BUSY', busy_since = now() - interval '10 minutes' where id = :sid",
        sid=session_id,
    )
    assert (await _delete(api_client, admin_headers, session_id)).status_code == 204
    assert (await _sessions(api_client, admin_headers, agent["id"]))["total"] == 0


async def test_delete_is_idempotent_in_effect(
    api_client, admin_headers: dict[str, str], monkeypatch
) -> None:
    _, session_id = await _one_preview_session(api_client, admin_headers, monkeypatch)
    assert (await _delete(api_client, admin_headers, session_id)).status_code == 204
    # 已删除会话在可见集合中不存在，重复删除与删除不存在的会话同响应
    assert (await _delete(api_client, admin_headers, session_id)).status_code == 404


async def test_delete_requires_run_delete_permission(
    api_client, admin_headers: dict[str, str], monkeypatch
) -> None:
    _, session_id = await _one_preview_session(api_client, admin_headers, monkeypatch)
    created = await api_client.post(
        "/api/v1/api-keys",
        headers=admin_headers,
        json={"name": f"reader-{suffix()}", "scopes": ["run:read"]},
    )
    assert created.status_code == 201, created.text
    reader = {"Authorization": f"ApiKey {created.json()['secret']}"}

    forbidden = await _delete(api_client, reader, session_id)
    assert forbidden.status_code == 403, forbidden.text
    assert forbidden.json()["error"]["code"] == "FORBIDDEN"


async def test_delete_writes_audit_event(
    api_client, admin_headers: dict[str, str], monkeypatch
) -> None:
    _, session_id = await _one_preview_session(api_client, admin_headers, monkeypatch)
    assert (await _delete(api_client, admin_headers, session_id)).status_code == 204

    response = await api_client.get(
        "/api/v1/audit-logs",
        headers=admin_headers,
        params={
            "resource_type": "session",
            "resource_id": session_id,
            "action": "session.deleted",
        },
    )
    assert response.status_code == 200, response.text
    items = response.json()["items"]
    assert items, "删除必须留审计"
    detail = items[0]["detail"]
    assert detail["env"] == "DEV"
    assert detail["kind"] == "PREVIEW"
    assert detail["turn_count"] == 1


async def test_expired_preview_key_reuse_tombstones_old_row(
    api_client, admin_headers: dict[str, str], monkeypatch
) -> None:
    """过期即新会话改走墓碑：不物理删行，也就不会把 checkpoint 留成孤儿。"""
    use_model(monkeypatch, StaticModel())
    agent, model, prompt = await _agent_with_model(api_client, admin_headers)
    key = f"expire-{suffix()}"
    await _preview(
        api_client,
        admin_headers,
        agent["id"],
        _payload(model["id"], prompt["id"], session_key=key, text_value="第一轮"),
    )
    first = (await _sessions(api_client, admin_headers, agent["id"]))["items"][0]

    await _execute(
        "update execution.execution_session "
        "set expires_at = now() - interval '1 hour' where id = :sid",
        sid=first["id"],
    )
    again = await _preview(
        api_client,
        admin_headers,
        agent["id"],
        _payload(model["id"], prompt["id"], session_key=key, text_value="第二轮"),
    )
    assert again["run_id"]

    sessions = await _sessions(api_client, admin_headers, agent["id"])
    assert sessions["total"] == 1, "过期行不应再可见"
    assert sessions["items"][0]["id"] != first["id"]

    async with system_session_scope() as session:
        deleted_at = await session.scalar(
            text("select deleted_at from execution.execution_session where id = :sid"),
            {"sid": first["id"]},
        )
    assert deleted_at is not None, "旧行必须以墓碑形式保留给清理进程"


async def _count(statement: str, **params: Any) -> int:
    async with system_session_scope() as session:
        return int(await session.scalar(text(statement), params) or 0)


async def _seed_checkpoints(thread_id: str) -> None:
    async with system_session_scope() as session:
        await session.execute(
            text(
                "insert into agent.checkpoints "
                "(thread_id, checkpoint_ns, checkpoint_id, type, checkpoint, metadata) "
                "values (:t, '', 'cp-1', 'json', '{}'::jsonb, '{}'::jsonb)"
            ),
            {"t": thread_id},
        )
        await session.execute(
            text(
                "insert into agent.checkpoint_writes "
                "(thread_id, checkpoint_ns, checkpoint_id, task_id, idx, channel, type, blob, task_path) "
                "values (:t, '', 'cp-1', 'task-1', 0, 'messages', 'json', :blob, '')"
            ),
            {"t": thread_id, "blob": b"\x00"},
        )
        await session.execute(
            text(
                "insert into agent.checkpoint_blobs "
                "(thread_id, checkpoint_ns, channel, version, type, blob) "
                "values (:t, '', 'messages', 'v1', 'json', :blob)"
            ),
            {"t": thread_id, "blob": b"\x00"},
        )


async def test_purge_recycles_content_and_spares_other_sessions(
    api_client, admin_headers: dict[str, str], monkeypatch
) -> None:
    use_model(monkeypatch, StaticModel())
    agent, model, prompt = await _agent_with_model(api_client, admin_headers)

    gone_key, kept_key = f"gone-{suffix()}", f"kept-{suffix()}"
    doomed = await _preview(
        api_client,
        admin_headers,
        agent["id"],
        _payload(model["id"], prompt["id"], session_key=gone_key, text_value="要删"),
    )
    kept = await _preview(
        api_client,
        admin_headers,
        agent["id"],
        _payload(model["id"], prompt["id"], session_key=kept_key, text_value="要留"),
    )
    items = (await _sessions(api_client, admin_headers, agent["id"]))["items"]
    target = next(item for item in items if item["session_key"] == gone_key)
    kept_item = next(item for item in items if item["session_key"] == kept_key)

    await _seed_checkpoints(f"sess-{target['id']}")
    await _seed_checkpoints(f"sess-{kept_item['id']}")

    assert (await _delete(api_client, admin_headers, target["id"])).status_code == 204

    processed = 0
    while await session_purge_service.purge_one() is not None:
        processed += 1
        assert processed < 10, "回收不应无限循环"

    assert await _count(
        "select count(*) from execution.execution_session where id = :sid", sid=target["id"]
    ) == 0
    assert await _count(
        "select count(*) from execution.run where execution_session_id = :sid", sid=target["id"]
    ) == 0
    assert await _count(
        "select count(*) from insight.llm_call where run_id = :rid", rid=doomed["run_id"]
    ) == 0
    assert await _count(
        "select count(*) from agent.checkpoints where thread_id = :t",
        t=f"sess-{target['id']}",
    ) == 0
    assert await _count(
        "select count(*) from agent.checkpoint_writes where thread_id = :t",
        t=f"sess-{target['id']}",
    ) == 0
    assert await _count(
        "select count(*) from agent.checkpoint_blobs where thread_id = :t",
        t=f"sess-{target['id']}",
    ) == 0

    # 同 Agent 的其他会话完全不受影响
    assert await _count(
        "select count(*) from execution.run where execution_session_id = :sid",
        sid=kept_item["id"],
    ) == 1
    assert await _count(
        "select count(*) from insight.llm_call where run_id = :rid", rid=kept["run_id"]
    ) == 1
    assert await _count(
        "select count(*) from agent.checkpoints where thread_id = :t",
        t=f"sess-{kept_item['id']}",
    ) > 0

    # 幂等：没有墓碑时不再返回工作
    assert await session_purge_service.purge_one() is None


async def test_purge_waits_for_running_turn(
    api_client, admin_headers: dict[str, str], monkeypatch
) -> None:
    _, session_id = await _one_preview_session(api_client, admin_headers, monkeypatch)
    await _execute(
        "update execution.execution_session set deleted_at = now(), "
        "status = 'BUSY', busy_since = now() where id = :sid",
        sid=session_id,
    )
    assert await session_purge_service.purge_one() is None, "执行中的会话不得被抽走内容"

    await _execute(
        "update execution.execution_session "
        "set busy_since = now() - interval '10 minutes' where id = :sid",
        sid=session_id,
    )
    assert await session_purge_service.purge_one() is not None
    assert await _count(
        "select count(*) from execution.execution_session where id = :sid", sid=session_id
    ) == 0


async def test_end_to_end_delete_then_recycle_removes_trace(
    api_client, admin_headers: dict[str, str], monkeypatch
) -> None:
    """完整链路：产生轮次 → 删除（同步不可见）→ 回收 → 追踪查询随之消失。"""
    use_model(monkeypatch, StaticModel())
    agent, model, prompt = await _agent_with_model(api_client, admin_headers)
    key = f"e2e-{suffix()}"
    run = await _preview(
        api_client,
        admin_headers,
        agent["id"],
        _payload(model["id"], prompt["id"], session_key=key, text_value="端到端"),
    )
    item = (await _sessions(api_client, admin_headers, agent["id"]))["items"][0]
    assert item["turn_count"] == 1

    trace_path = f"/api/v1/runs/{run['run_id']}/trace"
    assert (await api_client.get(trace_path, headers=admin_headers)).status_code == 200

    assert (await _delete(api_client, admin_headers, item["id"])).status_code == 204
    # 同步阶段：列表与历史立即不可见
    assert (await _sessions(api_client, admin_headers, agent["id"]))["total"] == 0
    assert (await _history(api_client, admin_headers, item["id"])).status_code == 404

    assert await session_purge_service.purge_one() is not None
    # 异步阶段完成后：运行记录随之消失，追踪查询不再返回该会话的运行
    assert (await api_client.get(trace_path, headers=admin_headers)).status_code == 404
    assert await _count(
        "select count(*) from execution.execution_session where id = :sid", sid=item["id"]
    ) == 0


async def test_purge_resumes_after_partial_cleanup(
    api_client, admin_headers: dict[str, str], monkeypatch
) -> None:
    """回收中途失败会留下半清理状态：会话行还在，下一轮必须能续上。"""
    use_model(monkeypatch, StaticModel())
    agent, model, prompt = await _agent_with_model(api_client, admin_headers)
    payload = _payload(model["id"], prompt["id"], session_key=f"partial-{suffix()}", text_value="半途")
    run = await _preview(api_client, admin_headers, agent["id"], payload)
    item = (await _sessions(api_client, admin_headers, agent["id"]))["items"][0]
    await _seed_checkpoints(f"sess-{item['id']}")
    assert (await _delete(api_client, admin_headers, item["id"])).status_code == 204

    # 模拟上一次回收已经删掉 checkpoint 与追踪、但没走到删会话行
    await _execute("delete from agent.checkpoints where thread_id = :t", t=f"sess-{item['id']}")
    await _execute("delete from insight.llm_call where run_id = :rid", rid=run["run_id"])

    assert await session_purge_service.purge_one() is not None
    assert await _count(
        "select count(*) from execution.execution_session where id = :sid", sid=item["id"]
    ) == 0
    assert await _count(
        "select count(*) from execution.run where execution_session_id = :sid", sid=item["id"]
    ) == 0
    assert await session_purge_service.purge_one() is None
