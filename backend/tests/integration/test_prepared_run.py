"""评估私有提交：固定发布绑定、原子 Outbox、普通 Worker 执行与调用回归。"""

from __future__ import annotations

import asyncio
import importlib
import uuid
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

import pytest
from sqlalchemy import select

from agent_platform.contexts.agent.domain.enums import Environment
from agent_platform.contexts.agent.infrastructure.repositories import AgentVersionRepository
from agent_platform.contexts.agent.infrastructure.tables import AgentRelease
from agent_platform.contexts.execution.application import invocation_service as invocation_module
from agent_platform.contexts.execution.application.invocation_service import invocation_service
from agent_platform.contexts.execution.domain.enums import CallerType, RunKind, RunStatus
from agent_platform.contexts.execution.infrastructure.repositories import (
    ExecutionEventRepository,
    RunRepository,
)
from agent_platform.contexts.execution.infrastructure.tables import Run
from agent_platform.contexts.execution.runtime.executor import RuntimeResult
from agent_platform.contexts.platform.application.api_key_service import api_key_service
from agent_platform.contexts.platform.infrastructure.tables import OutboxEvent
from agent_platform.shared.context import ActorContext
from agent_platform.shared.db import session_scope
from agent_platform.shared.errors import ResourceUnavailableError, ValidationFailedError
from tests.integration.agent_helpers import (
    add_prompt_version,
    create_agent,
    create_agent_version,
    create_model,
)
from tests.integration.conftest import OrgEnv
from tests.integration.test_async_run import StaticModel, _use_static_model


async def _all_runs(agent_id: uuid.UUID) -> list[Run]:
    async with session_scope() as session:
        return list(await session.scalars(select(Run).where(Run.agent_id == agent_id)))


async def _prepared(
    api_client: Any, headers: dict[str, str], org_env: OrgEnv
) -> tuple[
    dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any],
    ActorContext, dict[str, Any],
]:
    model = await create_model(api_client, headers)
    prompt_content = "Answer {{question}}"
    prompt_create = await api_client.post(
        "/api/v1/prompts", headers=headers,
        json={"code": f"eval-{uuid.uuid4().hex[:6]}", "name": "Evaluation",
              "messages": [{"role": "user", "content": prompt_content}],
              "variables": [{"name": "question", "type": "string", "required": True}]},
    )
    assert prompt_create.status_code == 201, prompt_create.text
    prompt = (await api_client.get(
        f"/api/v1/prompts/{prompt_create.json()['id']}/versions", headers=headers
    )).json()[0]
    assert prompt["messages"][0]["content"] == prompt_content
    agent = await create_agent(api_client, headers)
    version = await create_agent_version(
        api_client, headers, agent["id"], model_id=model["id"], prompt_version_id=prompt["id"]
    )
    publish = {"agent_version_id": version["id"], "env": "DEV"}
    release = await api_client.post(
        f"/api/v1/agents/{agent['id']}/releases", headers=headers, json=publish
    )
    assert release.status_code == 201, release.text
    async with session_scope() as session:
        stored = await AgentVersionRepository().by_id(
            session, version_id=uuid.UUID(version["id"])
        )
        assert stored is not None
        snapshot = deepcopy(stored.snapshot)
    return (
        agent, version, release.json(), snapshot,
        ActorContext(actor_type="USER", actor_id=org_env.user_id), publish,
    )


def _request(
    agent: dict[str, Any], version: dict[str, Any], release: dict[str, Any],
    snapshot: dict[str, Any], actor: ActorContext, *, owner_id: uuid.UUID | None = None,
    unit_id: uuid.UUID | None = None, values: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "actor": actor, "agent_id": uuid.UUID(agent["id"]),
        "agent_release_id": uuid.UUID(release["release_id"]),
        "agent_version_id": uuid.UUID(version["id"]), "env": Environment.DEV,
        "snapshot": snapshot,
        "values": values if values is not None else {"question": "hello"},
        "evaluation_owner_id": owner_id if owner_id is not None else uuid.uuid4(),
        "evaluation_unit_id": unit_id if unit_id is not None else uuid.uuid4(),
    }


async def session_events() -> list[OutboxEvent]:
    async with session_scope() as session:
        return list(await session.scalars(select(OutboxEvent).where(
            OutboxEvent.event_type == "run.dispatch"
        )))


async def _run_and_dispatch(
    run_id: uuid.UUID,
) -> tuple[Run, list[dict[str, Any]]]:
    run = await _status(run_id)
    return run, [
        event.payload for event in await session_events()
        if event.payload.get("payload", {}).get("run_id") == str(run.id)
    ]


async def _claim(run_id: uuid.UUID, worker_id: str) -> bool:
    now = datetime.now(UTC)
    async with session_scope() as session:
        return await RunRepository().claim(
            session, run_id=run_id, worker_id=worker_id,
            now=now, lease_expires_at=now + timedelta(seconds=60),
        )


async def _status(run_id: uuid.UUID) -> Run:
    async with session_scope() as session:
        run = await RunRepository().by_id(session, run_id=run_id)
        assert run is not None
        return run


async def test_prepared_is_private_and_shared_worker_executes_idempotently(
    api_client, admin_headers, org_env: OrgEnv, monkeypatch: pytest.MonkeyPatch
):
    prepared = await _prepared(api_client, admin_headers, org_env)
    agent, version, release, snapshot, actor, _publish = prepared
    request = _request(agent, version, release, snapshot, actor)
    paths = (await api_client.get("/openapi.json")).json()["paths"]
    assert not any("submit_prepared" in path for path in paths)
    accepted = await invocation_service.submit_prepared(**request)
    run, dispatch = await _run_and_dispatch(accepted.run_id)
    assert len(dispatch) == 1
    assert dispatch[0]["event_type"] == "run.dispatch"
    assert dispatch[0]["payload"] == {"run_id": str(run.id), "trace_id": run.trace_id}
    assert dispatch[0]["trace_id"] == run.trace_id
    assert run.id == accepted.run_id and run.status == RunStatus.PENDING
    assert run.attempt_no == 0 and run.kind == RunKind.INVOKE
    assert (run.agent_release_id, run.agent_version_id) == (
        request["agent_release_id"], request["agent_version_id"]
    )
    assert run.config_hash is not None
    assert (run.evaluation_owner_id, run.evaluation_unit_id) == (
        request["evaluation_owner_id"], request["evaluation_unit_id"]
    )
    assert run.execution_session_id is None
    assert await _claim(run.id, "prepared-1")
    assert not await _claim(run.id, "prepared-2")
    _use_static_model(monkeypatch)
    await invocation_service.execute_pending_run(run_id=run.id)
    assert not await invocation_service._finish_fenced(
        run_id=run.id, worker_id="prepared-1", attempt_no=1, status=RunStatus.FAILED,
    )
    await invocation_service.execute_pending_run(run_id=run.id)
    run = await _status(accepted.run_id)
    assert (run.status, run.attempt_no, run.worker_id) == (RunStatus.SUCCESS, 1, "prepared-1")
    assert run.finished_at is not None
    async with session_scope() as session:
        events = await ExecutionEventRepository().list_for_run(session, run_id=run.id)
    assert [(event.type, event.payload["output"]) for event in events] == [("run.completed", "async hello")]


async def test_prepared_outbox_failure_rolls_back_and_ordinary_submit_stays_unowned(
    api_client, admin_headers, org_env: OrgEnv, monkeypatch: pytest.MonkeyPatch
):
    agent, version, release, snapshot, actor, _publish = await _prepared(
        api_client, admin_headers, org_env
    )
    request = _request(agent, version, release, snapshot, actor)
    application = importlib.import_module(
        "agent_platform.contexts.execution.application.invocation_service"
    )
    original = application.record_event
    calls = 0

    async def fail_once(session, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("outbox write failed")
        return await original(session, **kwargs)

    monkeypatch.setattr(application, "record_event", fail_once)
    with pytest.raises(RuntimeError, match="outbox write failed"):
        await invocation_service.submit_prepared(**request)
    async with session_scope() as session:
        assert list(await session.scalars(select(Run.id).where(
            Run.agent_id == request["agent_id"]
        ))) == []
        assert list(await session.scalars(select(OutboxEvent.id).where(
            OutboxEvent.event_type == "run.dispatch"
        ))) == []
    accepted = await invocation_service.submit_prepared(**request)
    run, dispatch = await _run_and_dispatch(accepted.run_id)
    assert len(dispatch) == 1 and calls == 2

    response = await api_client.post(
        f"/api/v1/agents/{request['agent_id']}/runs", headers=admin_headers,
        json={"env": "DEV", "input": {"question": "ordinary"}},
    )
    assert response.status_code == 200, response.text
    ordinary, ordinary_dispatch = await _run_and_dispatch(uuid.UUID(response.json()["run_id"]))
    assert ordinary.caller_id == org_env.user_id
    assert ordinary.evaluation_owner_id is None and ordinary.evaluation_unit_id is None
    assert ordinary.execution_session_id is None and len(ordinary_dispatch) == 1


@pytest.mark.parametrize("mutation", ["snapshot", "release-version", "release-agent", "wrong-version"])
async def test_prepared_rejects_inconsistent_bindings(
    api_client, admin_headers, org_env: OrgEnv, mutation: str
):
    agent, version, release, snapshot, actor, _publish = await _prepared(
        api_client, admin_headers, org_env
    )
    request = _request(agent, version, release, snapshot, actor)
    if mutation == "snapshot":
        request["snapshot"] = {**snapshot, "policy": {"timeout_s": 7}}
    elif mutation in {"wrong-version", "release-version"}:
        if mutation == "wrong-version":
            wrong = await add_prompt_version(api_client, admin_headers, snapshot["prompt"]["prompt_id"])
            assert wrong["messages"][0]["content"] != snapshot["prompt"]["messages"][0]["content"]
            wrong_version = await create_agent_version(
                api_client, admin_headers, agent["id"], model_id=snapshot["model"]["model_id"],
                prompt_version_id=wrong["id"],
            )
            actual_version_id = uuid.UUID(wrong_version["id"])
        else:
            other_prompt = await add_prompt_version(
                api_client, admin_headers, snapshot["prompt"]["prompt_id"]
            )
            other_version = await create_agent_version(
                api_client, admin_headers, agent["id"], model_id=snapshot["model"]["model_id"],
                prompt_version_id=other_prompt["id"],
            )
            actual_version_id = uuid.UUID(other_version["id"])
        async with session_scope() as session:
            row = await session.get(AgentRelease, request["agent_release_id"])
            assert row is not None
            row.agent_version_id = actual_version_id
        if mutation == "wrong-version":
            request["agent_version_id"] = actual_version_id
    else:
        other_agent = await create_agent(api_client, admin_headers)
        other_version = await create_agent_version(
            api_client, admin_headers, other_agent["id"],
            model_id=snapshot["model"]["model_id"], prompt_version_id=snapshot["prompt"]["prompt_version_id"],
        )
        async with session_scope() as session:
            row = await session.get(AgentRelease, request["agent_release_id"])
            assert row is not None
            row.agent_id = uuid.UUID(other_agent["id"])
            row.agent_version_id = uuid.UUID(other_version["id"])
    with pytest.raises(ResourceUnavailableError) as failed:
        await invocation_service.submit_prepared(**request)
    assert failed.value.code == "EVALUATION_BINDING_UNAVAILABLE"
    async with session_scope() as session:
        assert list(await session.scalars(select(Run.id).where(Run.agent_id == uuid.UUID(agent["id"])))) == []
        assert list(await session.scalars(select(OutboxEvent.id).where(
            OutboxEvent.event_type == "run.dispatch"
        ))) == []


async def test_prepared_rejects_input_and_owner_changes_before_writing(
    api_client, admin_headers, org_env: OrgEnv, monkeypatch: pytest.MonkeyPatch,
):
    model = await create_model(api_client, admin_headers)
    prompt_create = await api_client.post(
        "/api/v1/prompts", headers=admin_headers,
        json={"code": f"eval-{uuid.uuid4().hex[:6]}", "name": "Evaluation",
              "messages": [{"role": "user", "content": "Answer {{question}}"}],
              "variables": [{"name": "question", "type": "string", "required": True}]},
    )
    assert prompt_create.status_code == 201, prompt_create.text
    prompt = (await api_client.get(
        f"/api/v1/prompts/{prompt_create.json()['id']}/versions", headers=admin_headers
    )).json()[0]
    agent = await create_agent(api_client, admin_headers)
    version = await create_agent_version(
        api_client, admin_headers, agent["id"], model_id=model["id"], prompt_version_id=prompt["id"]
    )
    release = await api_client.post(
        f"/api/v1/agents/{agent['id']}/releases", headers=admin_headers,
        json={"agent_version_id": version["id"], "env": "DEV"},
    )
    assert release.status_code == 201, release.text
    async with session_scope() as session:
        stored = await AgentVersionRepository().by_id(session, version_id=uuid.UUID(version["id"]))
        assert stored is not None
        snapshot = deepcopy(stored.snapshot)
    actor = ActorContext(actor_type="USER", actor_id=org_env.user_id)
    for values in ({}, {"question": ["not-a-string"]}):
        with pytest.raises(ValidationFailedError):
            await invocation_service.submit_prepared(**_request(
                agent, version, release.json(), snapshot, actor, values=values,
            ))

    for key, value in (
        ("evaluation_owner_id", None), ("evaluation_unit_id", None),
        ("evaluation_owner_id", str(uuid.uuid4())), ("evaluation_unit_id", str(uuid.uuid4())),
    ):
        with pytest.raises(ValueError):
            await invocation_service.submit_prepared(**{
                **_request(agent, version, release.json(), snapshot, actor), key: value,
            })
    for actor_type in ("SYSTEM", "GUEST"):
        with pytest.raises(ValueError):
            await invocation_service.submit_prepared(**_request(
                agent, version, release.json(), snapshot,
                ActorContext(actor_type=actor_type, actor_id=actor.actor_id),
            ))
    async with session_scope() as session:
        assert list(await session.scalars(select(Run.id).where(
            Run.agent_id == uuid.UUID(agent["id"])
        ))) == []
        assert list(await session.scalars(select(OutboxEvent.id).where(
            OutboxEvent.event_type == "run.dispatch"
        ))) == []


async def test_prepared_continues_on_pinned_binding_after_registry_and_model_disable(
    api_client, admin_headers, org_env: OrgEnv, monkeypatch: pytest.MonkeyPatch,
):
    agent, version, release, snapshot, actor, publish = await _prepared(
        api_client, admin_headers, org_env
    )
    request = _request(agent, version, release, snapshot, actor)
    accepted = await invocation_service.submit_prepared(**request)
    assert await _claim(accepted.run_id, "prepared-owner")
    second_prompt = await add_prompt_version(api_client, admin_headers, snapshot["prompt"]["prompt_id"])
    second_version = await create_agent_version(
        api_client, admin_headers, agent["id"], model_id=snapshot["model"]["model_id"],
        prompt_version_id=second_prompt["id"],
    )
    publish["agent_version_id"] = second_version["id"]
    published = await api_client.post(
        f"/api/v1/agents/{agent['id']}/releases", headers=admin_headers, json=publish
    )
    assert published.status_code == 201, published.text
    disabled = await api_client.post(
        f"/api/v1/agents/{agent['id']}/deactivate", headers=admin_headers
    )
    assert disabled.status_code == 200, disabled.text
    model_disabled = await api_client.patch(
        f"/api/v1/models/{snapshot['model']['model_id']}/status", headers=admin_headers,
        json={"status": "DISABLED"},
    )
    assert model_disabled.status_code == 200, model_disabled.text
    rejected = await api_client.post(
        f"/api/v1/agents/{agent['id']}/runs", headers=admin_headers,
        json={"env": "DEV", "input": {}},
    )
    assert rejected.status_code == 409, rejected.text
    assert rejected.json()["error"]["code"] == "AGENT_INACTIVE"

    used: list[dict[str, Any]] = []

    async def factory(_actor: ActorContext, used_snapshot: dict[str, Any], _timeout_s: Any):
        used.append(used_snapshot)
        return StaticModel(content="pinned")

    monkeypatch.setattr(invocation_service, "_model_factory", factory)
    await invocation_service.execute_pending_run(run_id=accepted.run_id)
    run = await _status(accepted.run_id)
    assert (run.status, run.attempt_no, run.agent_version_id) == (
        RunStatus.SUCCESS, 1, request["agent_version_id"]
    )
    assert used == [snapshot]


async def test_normal_call_keeps_release_and_session_contract(
    api_client, admin_headers, org_env: OrgEnv, monkeypatch: pytest.MonkeyPatch,
):
    agent, version, release, snapshot, actor, _publish = await _prepared(
        api_client, admin_headers, org_env
    )
    _use_static_model(monkeypatch)
    first = await api_client.post(
        f"/api/v1/agents/{agent['id']}/runs", headers=admin_headers,
        json={
            "env": "DEV", "input": {"question": "first"},
            "session_id": f"eval-session-{uuid.uuid4().hex[:6]}",
        },
    )
    assert first.status_code == 200, first.text
    first_run, dispatch = await _run_and_dispatch(uuid.UUID(first.json()["run_id"]))
    assert (first_run.kind, first_run.evaluation_owner_id, first_run.evaluation_unit_id) == (
        RunKind.INVOKE, None, None
    )
    assert (str(first_run.agent_release_id), str(first_run.agent_version_id)) == (
        release["release_id"], version["id"]
    )
    first_session_id = first_run.execution_session_id
    assert first_session_id is not None and len(dispatch) == 1
    assert await _claim(first_run.id, "normal-1")
    await invocation_service.execute_pending_run(run_id=first_run.id)
    second = await api_client.post(
        f"/api/v1/agents/{agent['id']}/runs", headers=admin_headers,
        json={"env": "DEV", "input": {"question": "second"}, "session_id": first.json()["session_id"]},
    )
    assert second.status_code == 200, second.text
    runs = await _all_runs(uuid.UUID(agent["id"]))
    assert len(runs) == 2
    second_run = next(run for run in runs if run.id == uuid.UUID(second.json()["run_id"]))
    second_dispatch = [
        event.payload for event in await session_events()
        if event.payload.get("payload", {}).get("run_id") == str(second_run.id)
    ]
    assert second_run.id is not None
    assert second_run.execution_session_id == first_session_id
    assert second_run.evaluation_owner_id is None and second_run.evaluation_unit_id is None
    assert len(second_dispatch) == 1
    cancelled = await api_client.post(f"/api/v1/runs/{second_run.id}/cancel", headers=admin_headers)
    assert cancelled.status_code == 200 and cancelled.json()["status"] == "CANCELLED"
    resumed = await api_client.post(
        f"/api/v1/runs/{second_run.id}/resume", headers=admin_headers,
        json={"resume_value": {"action": "approve"}},
    )
    assert resumed.status_code == 409, resumed.text


async def test_prepared_api_key_and_in_flight_owner_is_fenced(
    api_client, admin_headers, org_env: OrgEnv, monkeypatch: pytest.MonkeyPatch,
):
    response = await api_client.post(
        "/api/v1/api-keys", headers=admin_headers,
        json={"name": f"eval-{uuid.uuid4().hex[:6]}", "scopes": ["agent:invoke"]},
    )
    assert response.status_code == 201, response.text
    key_actor = await api_key_service.authenticate(response.json()["secret"])
    agent, version, release, snapshot, _actor, _publish = await _prepared(
        api_client, admin_headers, org_env
    )
    request = _request(agent, version, release, snapshot, key_actor)
    accepted = await invocation_service.submit_prepared(**request)
    run, dispatch = await _run_and_dispatch(accepted.run_id)
    assert (run.caller_type, run.caller_id) == (CallerType.API_KEY, key_actor.actor_id)
    assert len(dispatch) == 1
    assert await _claim(run.id, "held-owner")
    entered, release_owner = asyncio.Event(), asyncio.Event()
    finished = RuntimeResult(output="resumed-output", used_steps=1, used_tokens=2)
    owner: Literal["held-owner"] = "held-owner"

    async def executor(*, snapshot, model, tools, **kwargs):
        assert snapshot == request["snapshot"]
        assert (kwargs["thread_id"], kwargs["input_values"]) == (
            str(accepted.run_id), request["values"],
        )
        assert (type(model).__name__, type(tools).__name__) == (
            "TracingModelPort", "TracingToolPort",
        )
        entered.set()
        if not release_owner.is_set():
            await asyncio.wait_for(release_owner.wait(), timeout=5)
            return RuntimeResult(output="stale-output", used_steps=1, used_tokens=2)
        return finished

    monkeypatch.setattr(invocation_module, "execute_snapshot", executor)
    task = asyncio.create_task(invocation_service.execute_pending_run(run_id=accepted.run_id))
    await asyncio.wait_for(entered.wait(), timeout=5)
    owned = await _status(accepted.run_id)
    assert owned.status == RunStatus.RUNNING
    requested = await api_client.post(
        f"/api/v1/runs/{accepted.run_id}/cancel", headers=admin_headers
    )
    assert requested.status_code == 200 and requested.json()["status"] == "RUNNING"
    run = await _status(accepted.run_id)
    assert run.status == RunStatus.RUNNING and run.attempt_no == 1
    release_owner.set()
    await asyncio.wait_for(task, timeout=5)
    run = await _status(accepted.run_id)
    assert run.cancel_requested_at is not None
    assert run.status == RunStatus.CANCELLED
    assert run.finished_at is not None and run.finished_at != owned.finished_at
    assert run.attempt_no == 1
    assert run.worker_id == owner
    async with session_scope() as session:
        events = await ExecutionEventRepository().list_for_run(session, run_id=run.id)
    assert not [
        event for event in events
        if event.type in {"run.completed", "run.failed"}
        and event.payload.get("output") == finished.output
    ]
    assert run.worker_id == "held-owner"
    assert not await _claim(run.id, "next-worker")
