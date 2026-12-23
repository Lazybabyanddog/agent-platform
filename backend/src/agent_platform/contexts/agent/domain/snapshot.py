"""Agent 版本快照的组装与策略校验。

快照是"执行时可完全还原"的冻结物：模型参数、Prompt 正文、工具契约都在里面，
执行不依赖任何会变的当前值，因此历史版本回放结果稳定。
"""

from __future__ import annotations

import uuid
from typing import Any

from agent_platform.contexts.agent.domain.enums import BindingResourceType, BindingRole
from agent_platform.shared.errors import ValidationFailedError
from agent_platform.shared.hashing import config_hash

SNAPSHOT_SCHEMA_VERSION = 2
MAX_STEPS_LIMIT = 20
# 平台能提供的运行时事实；未在版本里声明的不会注入，避免无谓的 Prompt 噪音
RUNTIME_CONTEXT_ITEMS = ("now", "timezone")


def normalize_runtime_context(items: list[str] | None) -> list[str]:
    """把声明归一化成去重、有序的白名单项。

    只允许平台已支持的事实：声明未知项若被静默忽略，
    作者会以为模型拿到了数据，实际没有。
    """
    if not items:
        return []
    normalized: list[str] = []
    for raw in items:
        key = str(raw).strip()
        if not key:
            continue
        if key not in RUNTIME_CONTEXT_ITEMS:
            raise ValidationFailedError.for_field(
                "runtime_context",
                f"unsupported item {key!r}; supported: {list(RUNTIME_CONTEXT_ITEMS)}",
            )
        if key not in normalized:
            normalized.append(key)
    return normalized


def build_snapshot(
    *,
    agent_code: str,
    model: dict[str, Any],
    prompt: dict[str, Any],
    tools: list[dict[str, Any]],
    policy: dict[str, Any],
    runtime_context: list[str] | None = None,
    skills: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "snapshot_schema_version": SNAPSHOT_SCHEMA_VERSION,
        "agent_code": agent_code,
        "model": model,
        "prompt": prompt,
        "tools": tools,
        # Skill 正文与工具集一并固化；旧快照缺该段时按「未挂载任何 Skill」读取
        "skills": list(skills or []),
        "policy": policy,
        # 只存"需要哪些事实"，不存事实本身：回放要复现行为，不是复现时空
        "runtime_context": list(runtime_context or []),
    }


def normalize_policy(policy: dict[str, Any] | None, *, max_timeout_s: int) -> dict[str, Any]:
    policy = policy or {}
    max_steps = policy.get("max_steps", 6)
    if isinstance(max_steps, bool) or not isinstance(max_steps, int):
        raise ValidationFailedError.for_field("policy.max_steps", "must be an integer")
    if not 1 <= max_steps <= MAX_STEPS_LIMIT:
        raise ValidationFailedError.for_field(
            "policy.max_steps", f"must be within [1, {MAX_STEPS_LIMIT}]"
        )

    timeout_s = policy.get("timeout_s", 30)
    if isinstance(timeout_s, bool) or not isinstance(timeout_s, int | float):
        raise ValidationFailedError.for_field("policy.timeout_s", "must be a number")
    if not 0 < float(timeout_s) <= max_timeout_s:
        raise ValidationFailedError.for_field(
            "policy.timeout_s", f"must be within (0, {max_timeout_s}]"
        )

    token_budget = policy.get("token_budget", 8000)
    if isinstance(token_budget, bool) or not isinstance(token_budget, int):
        raise ValidationFailedError.for_field("policy.token_budget", "must be an integer")
    if token_budget < 1:
        raise ValidationFailedError.for_field("policy.token_budget", "must be positive")

    session_ttl_h = policy.get("session_ttl_h", 168)
    if isinstance(session_ttl_h, bool) or not isinstance(session_ttl_h, int):
        raise ValidationFailedError.for_field("policy.session_ttl_h", "must be an integer")
    if not 1 <= session_ttl_h <= 720:
        raise ValidationFailedError.for_field("policy.session_ttl_h", "must be within [1, 720]")

    history_token_limit = policy.get("history_token_limit", 4000)
    if isinstance(history_token_limit, bool) or not isinstance(history_token_limit, int):
        raise ValidationFailedError.for_field(
            "policy.history_token_limit", "must be an integer"
        )
    if not 256 <= history_token_limit <= 32000:
        raise ValidationFailedError.for_field(
            "policy.history_token_limit", "must be within [256, 32000]"
        )

    return {
        "max_steps": max_steps,
        "timeout_s": float(timeout_s),
        "token_budget": token_budget,
        "session_ttl_h": session_ttl_h,
        "history_token_limit": history_token_limit,
    }


def snapshot_reference_ids(snapshot: dict[str, Any]) -> dict[str, list[uuid.UUID]]:
    """从快照里取出需要在发布前复检的资源 id。"""
    tools = [uuid.UUID(str(item["tool_version_id"])) for item in snapshot.get("tools", [])]
    skills = [
        uuid.UUID(str(item["skill_version_id"]))
        for item in snapshot.get("skills") or []
    ]
    return {
        "model": [uuid.UUID(str(snapshot["model"]["model_id"]))],
        "prompt": [uuid.UUID(str(snapshot["prompt"]["prompt_version_id"]))],
        "tool": tools,
        "skill": skills,
    }


def bindings_for_snapshot(
    *, agent_version_id: uuid.UUID, snapshot: dict[str, Any]
) -> list[dict[str, Any]]:
    """绑定行由快照推导，保存版本与复制版本共用同一套映射。"""
    model = snapshot["model"]
    prompt = snapshot["prompt"]
    bindings: list[dict[str, Any]] = [
        {
            "agent_version_id": agent_version_id,
            "role": BindingRole.MODEL,
            "resource_type": BindingResourceType.MODEL,
            "resource_id": uuid.UUID(str(model["model_id"])),
            "resource_version_id": None,
            "overrides": {"params": model.get("params") or {}},
        },
        {
            "agent_version_id": agent_version_id,
            "role": BindingRole.PROMPT,
            "resource_type": BindingResourceType.PROMPT_VERSION,
            "resource_id": uuid.UUID(str(prompt["prompt_id"])),
            "resource_version_id": uuid.UUID(str(prompt["prompt_version_id"])),
            "overrides": {},
        },
    ]
    for index, skill in enumerate(snapshot.get("skills") or []):
        bindings.append(
            {
                "agent_version_id": agent_version_id,
                "role": BindingRole.SKILL,
                "resource_type": BindingResourceType.SKILL_VERSION,
                "resource_id": uuid.UUID(str(skill["skill_id"])),
                "resource_version_id": uuid.UUID(str(skill["skill_version_id"])),
                "overrides": {
                    "load_mode": skill.get("load_mode") or "always",
                    "position": index,
                },
            }
        )
    for tool in snapshot.get("tools", []):
        sources = [str(item) for item in (tool.get("sources") or [])]
        overrides: dict[str, Any] = {}
        if sources:
            overrides["sources"] = sources
            skill_sources = [source for source in sources if source.startswith("skill:")]
            overrides["source"] = skill_sources[0] if skill_sources else sources[0]
        bindings.append(
            {
                "agent_version_id": agent_version_id,
                "role": BindingRole.TOOL,
                "resource_type": BindingResourceType.TOOL_VERSION,
                "resource_id": uuid.UUID(str(tool["tool_id"])),
                "resource_version_id": uuid.UUID(str(tool["tool_version_id"])),
                "overrides": overrides,
            }
        )
    return bindings


def _model_view(snapshot: dict[str, Any]) -> dict[str, Any]:
    model = snapshot.get("model") or {}
    return {
        "model_id": model.get("model_id"),
        "code": model.get("code"),
        "model_name": model.get("model_name"),
        "params": model.get("params") or {},
    }


def _prompt_view(snapshot: dict[str, Any]) -> dict[str, Any]:
    prompt = snapshot.get("prompt") or {}
    return {
        "prompt_id": prompt.get("prompt_id"),
        "prompt_version_id": prompt.get("prompt_version_id"),
        "version_no": prompt.get("version_no"),
    }


def _tool_view(tool: dict[str, Any]) -> dict[str, Any]:
    return {
        "tool_id": tool.get("tool_id"),
        "tool_code": tool.get("tool_code"),
        "tool_version_id": tool.get("tool_version_id"),
        "version_no": tool.get("version_no"),
        # 来源标记：explicit 与 skill:<code>，用于说明工具变化由谁带入
        "sources": list(tool.get("sources") or []),
    }


def _skill_view(skill: dict[str, Any]) -> dict[str, Any]:
    return {
        "skill_id": skill.get("skill_id"),
        "skill_code": skill.get("skill_code"),
        "skill_version_id": skill.get("skill_version_id"),
        "version_no": skill.get("version_no"),
        "load_mode": skill.get("load_mode"),
    }


def _diff_skills(base: dict[str, Any], target: dict[str, Any]) -> dict[str, Any]:
    base_skills = {
        str(skill.get("skill_code")): skill for skill in base.get("skills") or []
    }
    target_skills = {
        str(skill.get("skill_code")): skill for skill in target.get("skills") or []
    }
    added = [
        _skill_view(skill)
        for code, skill in target_skills.items()
        if code not in base_skills
    ]
    removed = [
        _skill_view(skill)
        for code, skill in base_skills.items()
        if code not in target_skills
    ]
    changed = [
        {
            "skill_code": code,
            "base": _skill_view(base_skills[code]),
            "target": _skill_view(target_skills[code]),
        }
        for code in sorted(set(base_skills) & set(target_skills))
        if base_skills[code] != target_skills[code]
    ]
    return {"added": added, "removed": removed, "changed": changed}


def _skill_hash_view(snapshot: dict[str, Any]) -> list[dict[str, Any]]:
    return sorted(
        (
            {
                "skill_code": skill.get("skill_code"),
                "skill_version_id": skill.get("skill_version_id"),
                "load_mode": skill.get("load_mode"),
            }
            for skill in snapshot.get("skills") or []
        ),
        key=lambda item: str(item.get("skill_code")),
    )


def diff_snapshots(
    base: dict[str, Any], target: dict[str, Any]
) -> dict[str, Any]:
    """对比两个快照的资源绑定与运行策略，结果可直接对外返回。"""
    target_by_code = {str(item.get("tool_code")): item for item in target.get("tools", [])}
    base_by_code = {str(item.get("tool_code")): item for item in base.get("tools", [])}
    base_tool_ids = sorted(str(item.get("tool_version_id")) for item in base.get("tools", []))
    target_tool_ids = sorted(str(item.get("tool_version_id")) for item in target.get("tools", []))

    added = [
        _tool_view(tool)
        for code, tool in target_by_code.items()
        if code not in base_by_code
    ]
    removed = [
        _tool_view(tool)
        for code, tool in base_by_code.items()
        if code not in target_by_code
    ]
    changed = []
    for code in sorted(set(base_by_code) & set(target_by_code)):
        base_tool = base_by_code[code]
        target_tool = target_by_code[code]
        if base_tool.get("tool_version_id") != target_tool.get("tool_version_id"):
            changed.append(
                {
                    "tool_code": code,
                    "base": _tool_view(base_tool),
                    "target": _tool_view(target_tool),
                }
            )

    base_policy = base.get("policy") or {}
    target_policy = target.get("policy") or {}
    policy_changes = {
        key: {"base": base_policy.get(key), "target": target_policy.get(key)}
        for key in sorted(set(base_policy) | set(target_policy))
        if base_policy.get(key) != target_policy.get(key)
    }

    model_base = _model_view(base)
    model_target = _model_view(target)
    prompt_base = _prompt_view(base)
    prompt_target = _prompt_view(target)
    context_base = [str(item) for item in base.get("runtime_context") or []]
    context_target = [str(item) for item in target.get("runtime_context") or []]
    baseline = {
        "model": model_base,
        "prompt": prompt_base,
        "tools": base_tool_ids,
        "skills": _skill_hash_view(base),
        "policy": base_policy,
        "runtime_context": context_base,
    }
    candidate = {
        "model": model_target,
        "prompt": prompt_target,
        "tools": target_tool_ids,
        "skills": _skill_hash_view(target),
        "policy": target_policy,
        "runtime_context": context_target,
    }
    return {
        "identical": config_hash(baseline) == config_hash(candidate),
        "model": {
            "changed": model_base != model_target,
            "base": model_base,
            "target": model_target,
        },
        "prompt": {
            "changed": prompt_base != prompt_target,
            "base": prompt_base,
            "target": prompt_target,
        },
        "tools": {
            "added": added,
            "removed": removed,
            "changed": changed,
        },
        "skills": _diff_skills(base, target),
        "policy": policy_changes,
        "runtime_context": {
            "changed": context_base != context_target,
            "base": context_base,
            "target": context_target,
        },
    }
