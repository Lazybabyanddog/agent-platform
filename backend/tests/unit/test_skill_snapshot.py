"""Skill 快照：结构版本、绑定推导、配置摘要与版本对比。"""

from __future__ import annotations

import uuid
from typing import Any

from agent_platform.contexts.agent.domain.enums import BindingResourceType, BindingRole
from agent_platform.contexts.agent.domain.snapshot import (
    SNAPSHOT_SCHEMA_VERSION,
    bindings_for_snapshot,
    build_snapshot,
    diff_snapshots,
    snapshot_reference_ids,
)
from agent_platform.shared.hashing import config_hash

POLICY = {"max_steps": 6, "timeout_s": 5, "token_budget": 10000}
MODEL = {"model_id": str(uuid.uuid4()), "model_name": "mock", "params": {}}
PROMPT = {
    "prompt_id": str(uuid.uuid4()),
    "prompt_version_id": str(uuid.uuid4()),
    "version_no": 1,
}


def _tool(
    *,
    tool_id: str,
    tool_code: str,
    tool_version_id: str,
    version_no: int = 1,
    sources: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "tool_id": tool_id,
        "tool_code": tool_code,
        "tool_version_id": tool_version_id,
        "version_no": version_no,
        "risk_level": "READ_ONLY",
        "spec": {"description": tool_code},
        "sources": list(sources or []),
    }


def _skill(
    *,
    skill_id: str,
    skill_code: str,
    skill_version_id: str,
    version_no: int,
    body: str = "说明正文",
    load_mode: str = "always",
) -> dict[str, Any]:
    return {
        "skill_id": skill_id,
        "skill_code": skill_code,
        "skill_name": f"{skill_code} name",
        "skill_version_id": skill_version_id,
        "version_no": version_no,
        "load_mode": load_mode,
        "description": f"{skill_code} trigger",
        "body": body,
        "tools": [],
    }


def _snapshot(
    *, skills: list[dict[str, Any]] | None = None, tools: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    return build_snapshot(
        agent_code="agent-x",
        model=dict(MODEL),
        prompt=dict(PROMPT),
        tools=list(tools or []),
        skills=list(skills or []),
        policy=dict(POLICY),
    )


def test_build_snapshot_writes_schema_version_2_and_skills() -> None:
    skill = _skill(skill_id="s1", skill_code="weather", skill_version_id="sv1", version_no=1)
    snapshot = _snapshot(skills=[skill])
    assert SNAPSHOT_SCHEMA_VERSION == 2
    assert snapshot["snapshot_schema_version"] == 2
    assert snapshot["skills"] == [skill]


def test_snapshot_hash_is_stable_and_differs_with_skills() -> None:
    skill = _skill(skill_id="s1", skill_code="weather", skill_version_id="sv1", version_no=1)
    first = _snapshot(skills=[skill])
    second = _snapshot(skills=[skill])
    without = _snapshot()
    changed_body = _snapshot(
        skills=[{**skill, "body": "另一段正文"}]
    )

    assert config_hash(first) == config_hash(second)
    assert config_hash(first) != config_hash(without)
    assert config_hash(first) != config_hash(changed_body)


def test_snapshot_reference_ids_include_skill_versions() -> None:
    sv_id = str(uuid.uuid4())
    snapshot = _snapshot(
        skills=[
            _skill(skill_id=str(uuid.uuid4()), skill_code="weather", skill_version_id=sv_id, version_no=1)
        ]
    )
    ids = snapshot_reference_ids(snapshot)
    assert [str(item) for item in ids["skill"]] == [sv_id]
    assert len(ids["model"]) == 1
    assert len(ids["prompt"]) == 1


def test_bindings_include_skill_rows_and_tool_sources() -> None:
    skill = _skill(
        skill_id=str(uuid.uuid4()),
        skill_code="weather",
        skill_version_id=str(uuid.uuid4()),
        version_no=2,
    )
    explicit_tool = _tool(
        tool_id=str(uuid.uuid4()),
        tool_code="explicit",
        tool_version_id=str(uuid.uuid4()),
        sources=["explicit"],
    )
    skill_tool = _tool(
        tool_id=str(uuid.uuid4()),
        tool_code="from-skill",
        tool_version_id=str(uuid.uuid4()),
        sources=["skill:weather"],
    )
    snapshot = _snapshot(skills=[skill], tools=[explicit_tool, skill_tool])
    bindings = bindings_for_snapshot(agent_version_id=uuid.uuid4(), snapshot=snapshot)

    assert len(bindings) == 2 + 1 + 2
    skill_binding = next(item for item in bindings if item["role"] == BindingRole.SKILL)
    assert skill_binding["resource_type"] == BindingResourceType.SKILL_VERSION
    assert str(skill_binding["resource_id"]) == skill["skill_id"]
    assert str(skill_binding["resource_version_id"]) == skill["skill_version_id"]
    assert skill_binding["overrides"] == {"load_mode": "always", "position": 0}

    tool_bindings = [item for item in bindings if item["role"] == BindingRole.TOOL]
    by_code = {str(item["resource_id"]): item for item in tool_bindings}
    assert by_code[explicit_tool["tool_id"]]["overrides"] == {
        "sources": ["explicit"],
        "source": "explicit",
    }
    assert by_code[skill_tool["tool_id"]]["overrides"] == {
        "sources": ["skill:weather"],
        "source": "skill:weather",
    }


def test_diff_reports_skill_added_removed_changed_and_tool_sources() -> None:
    kept_id = str(uuid.uuid4())
    removed_id = str(uuid.uuid4())
    added_id = str(uuid.uuid4())
    base_skill = _skill(
        skill_id=kept_id, skill_code="alpha", skill_version_id=str(uuid.uuid4()), version_no=1
    )
    base_removed = _skill(
        skill_id=removed_id, skill_code="legacy", skill_version_id=str(uuid.uuid4()), version_no=1
    )
    target_skill = _skill(
        skill_id=kept_id, skill_code="alpha", skill_version_id=str(uuid.uuid4()), version_no=2
    )
    target_added = _skill(
        skill_id=added_id, skill_code="beta", skill_version_id=str(uuid.uuid4()), version_no=1
    )
    added_tool = _tool(
        tool_id=str(uuid.uuid4()),
        tool_code="search",
        tool_version_id=str(uuid.uuid4()),
        sources=["skill:beta"],
    )
    base = _snapshot(skills=[base_skill, base_removed])
    target = _snapshot(skills=[target_skill, target_added], tools=[added_tool])

    diff = diff_snapshots(base, target)
    assert diff["identical"] is False
    assert [item["skill_code"] for item in diff["skills"]["added"]] == ["beta"]
    assert [item["skill_code"] for item in diff["skills"]["removed"]] == ["legacy"]
    assert [item["skill_code"] for item in diff["skills"]["changed"]] == ["alpha"]
    changed = diff["skills"]["changed"][0]
    assert changed["base"]["version_no"] == 1
    assert changed["target"]["version_no"] == 2
    assert diff["tools"]["added"][0]["tool_code"] == "search"
    assert diff["tools"]["added"][0]["sources"] == ["skill:beta"]

    same = diff_snapshots(target, target)
    assert same["identical"] is True
    assert same["skills"] == {"added": [], "removed": [], "changed": []}
