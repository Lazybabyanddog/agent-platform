"""评估执行通道：冻结快照提交、归属列持久化、运行期模型停用与指标隔离。"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from agent_platform.contexts.agent.application.agent_service import agent_service
from agent_platform.contexts.agent.domain.enums import Environment
from agent_platform.contexts.execution.application.invocation_service import invocation_service
from agent_platform.contexts.execution.domain.enums import RunKind, RunStatus
from agent_platform.contexts.execution.domain.ports import ModelRequest, ModelResponse
from agent_platform.contexts.execution.infrastructure.repositories import (
    ExecutionEventRepository,
    RunRepository,
)
from agent_platform.contexts.execution.infrastructure.tables import Run
from agent_platform.shared.context import ActorContext
from agent_platform.shared.db import session_scope
from tests.integration.agent_helpers import create_agent, create_model
from tests.integration.conftest import OrgEnv


class StaticModel:
    def __init__(self, content: str = "eval snapshot ok") -> None:
        self.content = content

    async def chat(self, request: ModelRequest) -> ModelResponse:
        return ModelResponse(content=self.content, input_tokens=12, output_tokens=6)


@pytest.fixture()
def static_model(monkeypatch: pytest.MonkeyPatch):
    async def factory(actor, snapshot, timeout_s):
        return StaticModel()

    monkeypatch.setattr(invocation_service, "_model_factory", factory)


async def _prompt_with_var(api_client, headers: dict[str, str], name: str = "question") -> str:
    created = await api_client.post(
        "/api/v1/prompts",
        headers=headers,
        json={
            "code": f"eval-prompt-{uuid.uuid4().hex[:8]}",
            "name": "Eval Prompt",
            "messages": [{"role": "user", "content": f"研究 {{{{{name}}}}}"}],
            "variables": [{"name": name, "type": "string", "required": True}],
        },
    )
    assert created.status_code == 201, created.text
    prompt_id = created.json()["id"]
    versions = await api_client.get(f"/api/v1/prompts/{prompt_id}/versions", headers=headers)
    assert versions.status_code == 200
    return versions.json()[0]["id"]


async def test_evaluation_snapshot_channel_executes_isolated(
    api_client, admin_headers, org_env: OrgEnv, static_model
) -> None:
    model = await create_model(api_client, admin_headers)
    prompt_version_id = await _prompt_with_var(api_client, admin_headers)
    agent = await create_agent(api_client, admin_headers)
    actor = ActorContext(actor_type="USER", actor_id=org_env.user_id)

    async with session_scope() as session:
        assembled = await agent_service.assemble_snapshot(
            session,
            agent_code=agent["code"],
            model_id=uuid.UUID(model["id"]),
            prompt_version_id=uuid.UUID(prompt_version_id),
        )
        assert assembled.available, assembled.problems

    eval_owner_id = uuid.uuid4()
    eval_unit_id = uuid.uuid4()
    run_id = await invocation_service.submit_evaluation_snapshot(
        actor=actor,
        agent_id=uuid.UUID(agent["id"]),
        env=Environment.DEV,
        snapshot=assembled.snapshot,
        config_hash=assembled.config_hash,
        values={"question": "NVDA"},
        evaluation_owner_id=eval_owner_id,
        evaluation_unit_id=eval_unit_id,
    )

    # 未公开任何绕过发布校验的 HTTP 快照提交入口
    spec = await api_client.get("/openapi.json")
    paths = spec.json()["paths"]
    for path, methods in paths.items():
        for method, op in methods.items():
            if path.startswith("/api/v1/evaluation"):
                assert "preview_snapshot" not in str(op.get("requestBody", {})), (path, method)

    # 受理后停用模型：已冻结的快照 Run 仍按原配置执行完成
    disabled = await api_client.patch(
        f"/api/v1/models/{model['id']}/status",
        headers=admin_headers,
        json={"status": "DISABLED"},
    )
    assert disabled.status_code == 200, disabled.text

    async with session_scope() as session:
        run = await session.get(Run, run_id)
        assert run is not None
        assert run.status == RunStatus.PENDING
        assert run.kind == RunKind.PREVIEW
        assert run.agent_version_id is None
        assert run.agent_release_id is None
        assert run.evaluation_owner_id == eval_owner_id
        assert run.evaluation_unit_id == eval_unit_id
        # 普通正式 Run 归属列为空
        assert (
            await session.scalar(select(Run.id).where(Run.evaluation_owner_id.is_not(None), Run.id != run_id))
            is None
        )
        claimed = await RunRepository().claim(
            session,
            run_id=run_id,
            worker_id="eval-test-worker",
            now=datetime.now(UTC),
            lease_expires_at=datetime.now(UTC) + timedelta(seconds=60),
        )
        assert claimed is True

    await invocation_service.execute_pending_run(run_id=run_id)

    async with session_scope() as session:
        finished = await session.get(Run, run_id)
        assert finished is not None and finished.status == RunStatus.SUCCESS
        output = await ExecutionEventRepository().completed_output(session, run_id=run_id)
        assert output == "eval snapshot ok"

    # 默认运行指标不计入评估归属 Run
    default_metrics = await api_client.get(
        "/api/v1/metrics/runs", headers=admin_headers, params={"agent_id": agent["id"]}
    )
    assert default_metrics.status_code == 200
    assert default_metrics.json()["total"] == 0

    # 运行管理列表：默认 API 行为不变；exclude_evaluation=true 时排除评估执行
    listed_all = await api_client.get("/api/v1/runs", headers=admin_headers, params={"agent_id": agent["id"]})
    assert listed_all.json()["total"] == 1
    listed_filtered = await api_client.get(
        "/api/v1/runs",
        headers=admin_headers,
        params={"agent_id": agent["id"], "exclude_evaluation": "true"},
    )
    assert listed_filtered.status_code == 200
    assert listed_filtered.json()["total"] == 0
