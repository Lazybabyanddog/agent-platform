"""运行时 Skill 注入：顺序、逐字保留、多轮不累积与旧快照兼容。"""

from __future__ import annotations

import uuid
from typing import Any

from agent_platform.contexts.execution.domain.budget import ExecutionBudget
from agent_platform.contexts.execution.domain.ports import ModelRequest, ModelResponse, ToolResult
from agent_platform.contexts.execution.runtime.context import (
    build_context_message,
    build_skill_message,
    with_context,
)
from agent_platform.contexts.execution.runtime.executor import execute_snapshot
from agent_platform.contexts.execution.runtime.nodes import build_nodes

POLICY = {"max_steps": 4, "timeout_s": 5, "token_budget": 10000}


def _skill(
    *, code: str = "weather", version_no: int = 1, body: str = "先确认城市，再查询天气。"
) -> dict[str, Any]:
    return {
        "skill_id": str(uuid.uuid4()),
        "skill_code": code,
        "skill_name": f"{code} 名称",
        "skill_version_id": str(uuid.uuid4()),
        "version_no": version_no,
        "load_mode": "always",
        "description": "查询天气时使用",
        "body": body,
        "tools": [],
    }


def _snapshot(*, schema_version: int = 2, skills: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return {
        "snapshot_schema_version": schema_version,
        "model": {"model_id": "m", "model_name": "mock", "params": {}},
        "prompt": {
            "prompt_id": "p",
            "prompt_version_id": "pv",
            "version_no": 1,
            "messages": [{"role": "system", "content": "你是助手"}],
            "variables": [{"name": "q", "type": "string", "required": True}],
        },
        "tools": [],
        "policy": dict(POLICY),
        "runtime_context": [],
        **({"skills": skills} if skills is not None else {}),
    }


class RecordingModel:
    def __init__(self) -> None:
        self.requests: list[ModelRequest] = []

    async def chat(self, request: ModelRequest) -> ModelResponse:
        self.requests.append(request)
        return ModelResponse(content="done", input_tokens=1, output_tokens=1)


class NoopTools:
    async def invoke(self, *, tool_code, tool_version_id, arguments) -> ToolResult:
        raise AssertionError("tools are not bound in these cases")


def _state(input_values: dict[str, Any], history: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return {
        "input": input_values,
        "messages": [],
        "history": list(history or []),
        "used_steps": 0,
        "used_tokens": 0,
        "output": "",
    }


def test_build_skill_message_returns_none_when_empty() -> None:
    assert build_skill_message([]) is None
    assert build_skill_message(None) is None


def test_build_skill_message_preserves_order_and_body() -> None:
    body = "第一行\n  缩进与 **Markdown** 原样保留\n最后一行"
    first = _skill(code="alpha", version_no=1, body=body)
    second = _skill(code="beta", version_no=2, body="B 正文")
    message = build_skill_message([first, second])
    assert message is not None
    assert message["role"] == "system"
    content = message["content"]
    assert content.index("## Skill: alpha 名称 (alpha v1)") < content.index(
        "## Skill: beta 名称 (beta v2)"
    )
    assert body in content
    assert content.count("## Skill:") == 2


def test_with_context_orders_system_skill_context_history() -> None:
    skill = {"role": "system", "content": "skill"}
    context = {"role": "system", "content": "context"}
    messages = [
        {"role": "system", "content": "提示词"},
        {"role": "user", "content": "历史"},
    ]
    assert with_context(messages, context, skill=skill) == [
        messages[0],
        skill,
        context,
        messages[1],
    ]
    assert with_context(messages, None, skill=skill) == [messages[0], skill, messages[1]]
    assert with_context(messages, None, skill=None) is messages


async def test_three_rounds_do_not_accumulate_skill_messages() -> None:
    snapshot = _snapshot(skills=[_skill()])
    model = RecordingModel()
    nodes = build_nodes(
        snapshot=snapshot,
        model=model,
        tools=NoopTools(),
        budget=ExecutionBudget(max_steps=4, token_budget=10000, timeout_s=5),
    )

    thread: list[dict[str, Any]] = []
    for round_no in range(1, 4):
        state = _state({"q": f"第{round_no}问"}, history=thread)
        rendered = await nodes.render(state)
        merged = {**state, **rendered}
        await nodes.llm(merged)

        sent = model.requests[-1].messages
        system_messages = [item for item in sent if item.role == "system"]
        assert len(system_messages) == 2
        skill_texts = [item.content for item in system_messages if "## Skill:" in item.content]
        assert len(skill_texts) == 1
        assert skill_texts[0].count("## Skill: weather 名称 (weather v1)") == 1
        assert sent[1].role == "system"
        thread = [*rendered["messages"], {"role": "assistant", "content": "done"}]


async def test_context_and_skill_are_inserted_between_system_and_history() -> None:
    snapshot = _snapshot(skills=[_skill()])
    snapshot["runtime_context"] = ["now"]
    model = RecordingModel()
    nodes = build_nodes(
        snapshot=snapshot,
        model=model,
        tools=NoopTools(),
        budget=ExecutionBudget(max_steps=3, token_budget=10000, timeout_s=5),
    )
    state = _state(
        {"q": "本轮"},
        history=[
            {"role": "user", "content": "上一轮"},
            {"role": "assistant", "content": "上一轮回答"},
        ],
    )
    rendered = await nodes.render(state)
    await nodes.llm({**state, **rendered})

    sent = model.requests[-1].messages
    roles = [item.role for item in sent]
    assert roles == ["system", "system", "system", "user", "assistant", "user"]
    assert "## Skill:" in sent[1].content
    assert "当前时间" in sent[2].content
    assert sent[3].content == "上一轮"
    assert sent[-1].content == "本轮"


async def test_schema_one_snapshot_without_skills_executes_unchanged() -> None:
    snapshot = _snapshot(schema_version=1)
    assert "skills" not in snapshot
    model = RecordingModel()
    result = await execute_snapshot(
        snapshot=snapshot,
        model=model,
        tools=NoopTools(),
        input_values={"q": "你好"},
    )
    assert result.output == "done"
    sent = model.requests[0].messages
    assert [item.role for item in sent] == ["system", "user"]
    assert all("## Skill:" not in item.content for item in sent)
    assert build_context_message(snapshot.get("runtime_context")) is None
