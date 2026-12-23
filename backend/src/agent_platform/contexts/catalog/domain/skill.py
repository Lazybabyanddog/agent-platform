"""Skill 领域规则：正文约束、加载模式、工具引用归一化与风险聚合。

Skill 版本一经写入不可修改；正文与工具引用都要在保存前校验干净，
运行时只消费快照里固化的内容，不再回查当前版本。
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from agent_platform.contexts.catalog.domain.enums import RiskLevel, SkillLoadMode
from agent_platform.shared.errors import ValidationFailedError
from agent_platform.shared.hashing import config_hash

MAX_BODY_LENGTH = 16000
MAX_TOOL_REFS = 32
# 单个 Agent 可挂载的 Skill 数量上限，Agent 装配侧共用同一常量
MAX_AGENT_SKILLS = 8

_RISK_RANK: dict[RiskLevel, int] = {
    RiskLevel.READ_ONLY: 0,
    RiskLevel.WRITE: 1,
    RiskLevel.HIGH: 2,
}


def validate_description(description: str | None, *, field: str = "description") -> str:
    """触发描述必填且不得为空白：模型只能依据它判断何时使用该 Skill。"""
    text = (description or "").strip()
    if not text:
        raise ValidationFailedError.for_field(field, "trigger description is required")
    return text


def validate_body(body: object) -> str:
    """正文必须为非空纯文本且不超过长度上限；原样保留，不做裁剪。"""
    if not isinstance(body, str) or not body.strip():
        raise ValidationFailedError.for_field(
            "body", f"body must be non-empty and at most {MAX_BODY_LENGTH} characters"
        )
    if len(body) > MAX_BODY_LENGTH:
        raise ValidationFailedError.for_field(
            "body", f"body must be at most {MAX_BODY_LENGTH} characters"
        )
    return body


def validate_load_mode(mode: str | None) -> SkillLoadMode:
    """本期只接受全量加载；其他值拒绝保存，避免作者误以为按需加载已生效。"""
    if mode is None:
        return SkillLoadMode.ALWAYS
    try:
        return SkillLoadMode(str(mode))
    except ValueError as exc:
        supported = [item.value for item in SkillLoadMode]
        raise ValidationFailedError.for_field(
            "load_mode", f"unsupported load mode {mode!r}; supported: {supported}"
        ) from exc


def aggregate_risk_level(risk_levels: Iterable[RiskLevel | str]) -> RiskLevel:
    """聚合风险取所引用工具的最高风险；未引用任何工具按只读处理。"""
    highest = RiskLevel.READ_ONLY
    for item in risk_levels:
        level = item if isinstance(item, RiskLevel) else RiskLevel(str(item))
        if _RISK_RANK[level] > _RISK_RANK[highest]:
            highest = level
    return highest


def normalize_tool_refs(resolved: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """归一化工具引用：同一工具仅允许一个版本、重复引用去重、数量不超限。

    ``resolved`` 的每项至少包含 ``tool_id`` / ``tool_code`` / ``tool_version_id`` /
    ``version_no`` / ``risk_level``；返回同样结构且 ``risk_level`` 为字符串。
    """
    seen: dict[str, dict[str, Any]] = {}
    ordered: list[dict[str, Any]] = []
    for item in resolved:
        tool_id = str(item["tool_id"])
        tool_version_id = str(item["tool_version_id"])
        existing = seen.get(tool_id)
        if existing is not None:
            if existing["tool_version_id"] == tool_version_id:
                continue
            raise ValidationFailedError.for_field(
                "tool_version_ids",
                f"tool {item.get('tool_code') or tool_id} has multiple versions selected; "
                "each tool allows only one version",
            )
        normalized = {
            "tool_id": tool_id,
            "tool_code": str(item.get("tool_code") or ""),
            "tool_version_id": tool_version_id,
            "version_no": int(item["version_no"]),
            "risk_level": str(item["risk_level"]),
        }
        seen[tool_id] = normalized
        ordered.append(normalized)
        if len(ordered) > MAX_TOOL_REFS:
            raise ValidationFailedError.for_field(
                "tool_version_ids",
                f"at most {MAX_TOOL_REFS} tool references are allowed per skill version",
            )
    return ordered


def skill_config_hash(
    *, body: str, tool_refs: list[dict[str, Any]], load_mode: SkillLoadMode | str
) -> str:
    """版本配置摘要：正文、工具引用集合与加载模式。"""
    mode = load_mode.value if isinstance(load_mode, SkillLoadMode) else str(load_mode)
    refs = sorted(
        (
            {
                "tool_id": str(item["tool_id"]),
                "tool_version_id": str(item["tool_version_id"]),
            }
            for item in tool_refs
        ),
        key=lambda item: (item["tool_id"], item["tool_version_id"]),
    )
    return config_hash({"body": body, "tool_refs": refs, "load_mode": mode})


def render_skill_block(
    *, name: str, code: str, version_no: int, description: str, body: str
) -> str:
    """单个 Skill 注入模型上下文的文本块；注入预览与运行时共用同一格式。"""
    return (
        f"## Skill: {name} ({code} v{version_no})\n"
        f"{description}\n\n"
        f"{body}\n"
        "---"
    )
