"""执行链路层级：节点 span 落库、调用挂到节点、接口返回树状结构。"""

from __future__ import annotations

import json
import uuid

import pytest
from sqlalchemy import text

from agent_platform.contexts.execution.application.invocation_service import invocation_service
from agent_platform.contexts.execution.domain.enums import ModelErrorCode
from agent_platform.contexts.execution.domain.ports import (
    ModelPortError,
    ModelRequest,
    ModelResponse,
    ToolCall,
    ToolResult,
)
from agent_platform.contexts.insight.infrastructure.repositories import (
    LLMCallRepository,
    NodeSpanRepository,
    ToolCallRepository,
)
from agent_platform.shared.db import session_scope, system_session_scope
from tests.integration.agent_helpers import (
    create_agent,
    create_agent_version,
    create_model,
    create_prompt_version,
    create_tool_version,
)
from tests.integration.conftest import TenantEnv

SECRET = "sk-node-span-secret"


class ScriptedModel:
    """第一次请求发起带敏感参数的调用，第二次给出最终答案。"""

    def __init__(self, tool_code: str) -> None:
        self.tool_code = tool_code
        self.calls = 0

    async def chat(self, request: ModelRequest) -> ModelResponse:
        del request
        self.calls += 1
        if self.calls == 1:
            return ModelResponse(
                content="",
                tool_calls=(
                    ToolCall(
                        id="call-1",
                        name=self.tool_code,
                        arguments={"text": "hi", "api_key": SECRET},
                    ),
                ),
                input_tokens=5,
                output_tokens=2,
            )
        return ModelResponse(content="done", input_tokens=3, output_tokens=4)


class FailingModel:
    async def chat(self, request: ModelRequest) -> ModelResponse:
        del request
        raise ModelPortError(ModelErrorCode.RATE_LIMITED, "slow down")


class EchoTool:
    async def invoke(self, *, tool_code: str, tool_version_id: str, arguments):
        del tool_code, tool_version_id
        return ToolResult(ok=True, content=json.dumps({"ok": True, "echo": arguments["text"]}))


async def _published_agent(api_client, headers: dict[str, str], tool: dict | None):
    model = await create_model(api_client, headers)
    prompt = await create_prompt_version(api_client, headers)
    agent = await create_agent(api_client, headers)
    version = await create_agent_version(
        api_client,
        headers,
        agent["id"],
        model_id=model["id"],
        prompt_version_id=prompt["id"],
        tool_version_ids=[tool["id"]] if tool else [],
    )
    released = await api_client.post(
        f"/api/v1/agents/{agent['id']}/releases",
        headers=headers,
        json={"agent_version_id": version["id"], "env": "DEV"},
    )
    assert released.status_code == 201, released.text
    return agent


def _use_model(monkeypatch: pytest.MonkeyPatch, model) -> None:
    async def factory(actor, snapshot, timeout_s):
        return model

    monkeypatch.setattr(invocation_service, "_model_factory", factory)


def _use_tool(monkeypatch: pytest.MonkeyPatch, tool) -> None:
    monkeypatch.setattr(invocation_service, "_tool_factory", lambda actor: tool)


async def test_node_span_table_is_tenant_scoped() -> None:
    """node_span 迁移后：表存在且受行级安全约束。"""
    async with system_session_scope() as session:
        row = (
            await session.execute(
                text(
                    "select c.relrowsecurity from pg_class c "
                    "join pg_namespace n on n.oid = c.relnamespace "
                    "where n.nspname = 'insight' and c.relname = 'node_span'"
                )
            )
        ).first()
        policies = (
            await session.execute(
                text(
                    "select polname from pg_policy p "
                    "join pg_class c on c.oid = p.polrelid "
                    "join pg_namespace n on n.oid = c.relnamespace "
                    "where n.nspname = 'insight' and c.relname = 'node_span'"
                )
            )
        ).all()
    assert row is not None, "insight.node_span 不存在"
    assert row[0] is True, "node_span 未开启行级安全"
    assert policies, "node_span 缺少租户策略"


async def test_invoke_records_node_spans_and_parent_links(
    api_client,
    tenant_env: TenantEnv,
    admin_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tool = await create_tool_version(api_client, admin_headers)
    agent = await _published_agent(api_client, admin_headers, tool)
    _use_model(monkeypatch, ScriptedModel(tool["tool_code"]))
    _use_tool(monkeypatch, EchoTool())

    invoked = await api_client.post(
        f"/api/v1/agents/{agent['id']}/invoke",
        headers={**admin_headers, "X-Trace-Id": "trace-node-1"},
        json={"env": "DEV", "input": {}},
    )
    assert invoked.status_code == 200, invoked.text
    assert invoked.json()["status"] == "SUCCESS"
    run_id = uuid.UUID(invoked.json()["run_id"])

    async with session_scope(tenant_env.tenant_id) as session:
        spans = await NodeSpanRepository().list_for_run(
            session, tenant_id=tenant_env.tenant_id, run_id=run_id
        )
        llm_calls = await LLMCallRepository().list_for_run(
            session, tenant_id=tenant_env.tenant_id, run_id=run_id
        )
        tool_calls = await ToolCallRepository().list_for_run(
            session, tenant_id=tenant_env.tenant_id, run_id=run_id
        )

    # render → llm → tools → llm：每次进入各一条，节点平级
    assert [span.node_name for span in spans] == ["render", "llm", "tools", "llm"]
    assert [span.seq for span in spans] == [1, 2, 3, 4]
    assert {span.parent_span_id for span in spans} == {spans[0].parent_span_id}
    assert all(span.status.value == "SUCCESS" for span in spans)
    assert all(span.latency_ms is not None for span in spans)
    # 循环回到 llm 时记录进入次数，便于区分重试与循环
    assert [span.retry_no for span in spans if span.node_name == "llm"] == [0, 1]

    node_by_span = {span.span_id: span.node_name for span in spans}
    assert {node_by_span[call.parent_span_id] for call in llm_calls} == {"llm"}
    assert {node_by_span[call.parent_span_id] for call in tool_calls} == {"tools"}
    assert all(call.trace_id == "trace-node-1" for call in [*llm_calls, *tool_calls, *spans])

    # 敏感工具参数在节点摘要里必须掩码
    tools_span = next(span for span in spans if span.node_name == "tools")
    summary_text = json.dumps(tools_span.io_summary, ensure_ascii=False)
    assert SECRET not in summary_text
    assert "***" in summary_text


async def test_trace_returns_node_topology(
    api_client,
    tenant_env: TenantEnv,
    admin_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tool = await create_tool_version(api_client, admin_headers)
    agent = await _published_agent(api_client, admin_headers, tool)
    _use_model(monkeypatch, ScriptedModel(tool["tool_code"]))
    _use_tool(monkeypatch, EchoTool())

    invoked = await api_client.post(
        f"/api/v1/agents/{agent['id']}/invoke",
        headers=admin_headers,
        json={"env": "DEV", "input": {}},
    )
    assert invoked.status_code == 200, invoked.text

    trace = await api_client.get(
        f"/api/v1/runs/{invoked.json()['run_id']}/trace", headers=admin_headers
    )
    assert trace.status_code == 200, trace.text
    body = trace.json()

    assert [node["node_name"] for node in body["nodes"]] == ["render", "llm", "tools", "llm"]
    assert {node["parent_span_id"] for node in body["nodes"]} == {body["root_span_id"]}
    assert body["unattributed"] == []
    assert all(node["latency_ms"] is not None for node in body["nodes"])
    assert all("digest" in node["io_summary"] for node in body["nodes"])
    assert len([node for node in body["nodes"] if node["is_slowest"]]) == 1

    calls_by_node = [
        [call["type"] for call in node["calls"]] for node in body["nodes"]
    ]
    assert calls_by_node == [[], ["LLM_CALL"], ["TOOL_CALL"], ["LLM_CALL"]]
    node_span_ids = {node["span_id"] for node in body["nodes"]}
    assert all(
        call["parent_span_id"] in node_span_ids
        for node in body["nodes"]
        for call in node["calls"]
    )
    # 平铺列表保留，最耗时标记不变
    assert [entry["type"] for entry in body["entries"]] == [
        "LLM_CALL",
        "TOOL_CALL",
        "LLM_CALL",
    ]
    flagged = [entry for entry in body["entries"] if entry["is_slowest"]]
    assert len(flagged) == 1
    assert flagged[0]["span_id"] == body["slowest_span_id"]
    # 节点摘要脱敏后不得出现敏感明文（正文留存走既有权限与脱敏策略）
    summary_text = json.dumps(
        [node["io_summary"] for node in body["nodes"]], ensure_ascii=False
    )
    assert SECRET not in summary_text
    assert "***" in summary_text


async def test_calls_without_node_spans_are_unattributed(
    api_client,
    tenant_env: TenantEnv,
    admin_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """历史运行的调用没有节点归属，归入 unattributed 而不是丢失。"""
    agent = await _published_agent(api_client, admin_headers, None)
    _use_model(monkeypatch, FailingModel())

    invoked = await api_client.post(
        f"/api/v1/agents/{agent['id']}/invoke",
        headers=admin_headers,
        json={"env": "DEV", "input": {}},
    )
    assert invoked.status_code == 200, invoked.text
    run_id = uuid.UUID(invoked.json()["run_id"])

    # 模拟未采集节点的历史数据：删掉节点 span，保留调用记录
    async with session_scope(tenant_env.tenant_id) as session:
        await session.execute(
            text("delete from insight.node_span where run_id = :rid"), {"rid": run_id}
        )

    trace = await api_client.get(f"/api/v1/runs/{run_id}/trace", headers=admin_headers)
    assert trace.status_code == 200, trace.text
    body = trace.json()
    assert body["nodes"] == []
    assert body["root_span_id"] is None
    assert [entry["type"] for entry in body["unattributed"]] == ["LLM_CALL"]
    assert body["unattributed"][0]["parent_span_id"] is not None
    assert len(body["entries"]) == 1
