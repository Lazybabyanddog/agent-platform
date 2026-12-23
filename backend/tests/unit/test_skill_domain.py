"""Skill 领域规则、权限枚举与请求 schema。"""

from __future__ import annotations

import uuid

import pytest
from pydantic import ValidationError

from agent_platform.contexts.agent.api.schemas import AgentConfigRequest
from agent_platform.contexts.agent.domain.enums import BindingResourceType, BindingRole
from agent_platform.contexts.catalog.api.schemas import SkillCreateRequest
from agent_platform.contexts.catalog.domain.enums import RiskLevel, SkillLoadMode, SkillStatus
from agent_platform.contexts.catalog.domain.skill import (
    MAX_BODY_LENGTH,
    MAX_TOOL_REFS,
    aggregate_risk_level,
    normalize_tool_refs,
    render_skill_block,
    skill_config_hash,
    validate_body,
    validate_description,
    validate_load_mode,
)
from agent_platform.contexts.platform.domain.permissions import Permission
from agent_platform.shared.errors import ValidationFailedError


def _ref(
    *,
    tool_id: str | None = None,
    tool_code: str = "echo",
    tool_version_id: str | None = None,
    version_no: int = 1,
    risk_level: str = "READ_ONLY",
) -> dict:
    return {
        "tool_id": tool_id or str(uuid.uuid4()),
        "tool_code": tool_code,
        "tool_version_id": tool_version_id or str(uuid.uuid4()),
        "version_no": version_no,
        "risk_level": risk_level,
    }


def test_permission_enum_contains_skill_permissions() -> None:
    assert Permission.SKILL_READ.value == "skill:read"
    assert Permission.SKILL_MANAGE.value == "skill:manage"


def test_binding_enums_cover_skill() -> None:
    assert BindingRole.SKILL.value == "skill"
    assert BindingResourceType.SKILL_VERSION.value == "skill_version"
    assert SkillStatus.DRAFT.value == "DRAFT"
    assert SkillStatus.ACTIVE.value == "ACTIVE"
    assert SkillLoadMode.ALWAYS.value == "always"


def test_validate_description_requires_non_blank() -> None:
    assert validate_description("  查天气时使用  ") == "查天气时使用"
    for raw in (None, "", "   "):
        with pytest.raises(ValidationFailedError) as excinfo:
            validate_description(raw)
        assert excinfo.value.details[0]["field"] == "description"


def test_validate_body_rejects_empty_and_oversized() -> None:
    assert validate_body("  body  ") == "  body  "
    for raw in ("", "   "):
        with pytest.raises(ValidationFailedError) as excinfo:
            validate_body(raw)
        assert excinfo.value.details[0]["field"] == "body"
        assert str(MAX_BODY_LENGTH) in excinfo.value.details[0]["reason"]

    with pytest.raises(ValidationFailedError) as excinfo:
        validate_body("x" * (MAX_BODY_LENGTH + 1))
    assert excinfo.value.details[0]["field"] == "body"
    assert str(MAX_BODY_LENGTH) in excinfo.value.details[0]["reason"]


def test_validate_load_mode_defaults_to_always_and_rejects_unsupported() -> None:
    assert validate_load_mode(None) is SkillLoadMode.ALWAYS
    assert validate_load_mode("always") is SkillLoadMode.ALWAYS
    with pytest.raises(ValidationFailedError) as excinfo:
        validate_load_mode("on_demand")
    detail = excinfo.value.details[0]
    assert detail["field"] == "load_mode"
    assert "always" in detail["reason"]


def test_aggregate_risk_level_takes_maximum_and_defaults_read_only() -> None:
    assert aggregate_risk_level([]) is RiskLevel.READ_ONLY
    assert aggregate_risk_level([RiskLevel.READ_ONLY, RiskLevel.HIGH, RiskLevel.WRITE]) is RiskLevel.HIGH
    assert aggregate_risk_level(["WRITE", "READ_ONLY"]) is RiskLevel.WRITE


def test_normalize_tool_refs_deduplicates_same_tool_version() -> None:
    first = _ref(tool_id="t1", tool_version_id="v1", version_no=1)
    duplicate = dict(first)
    second = _ref(tool_id="t2", tool_code="search", tool_version_id="v2", version_no=2)
    normalized = normalize_tool_refs([first, duplicate, second])
    assert [item["tool_version_id"] for item in normalized] == ["v1", "v2"]
    assert [item["tool_id"] for item in normalized] == ["t1", "t2"]


def test_normalize_tool_refs_rejects_same_tool_multiple_versions() -> None:
    with pytest.raises(ValidationFailedError) as excinfo:
        normalize_tool_refs(
            [
                _ref(tool_id="t1", tool_version_id="v1", version_no=1),
                _ref(tool_id="t1", tool_version_id="v2", version_no=2),
            ]
        )
    detail = excinfo.value.details[0]
    assert detail["field"] == "tool_version_ids"
    assert "echo" in detail["reason"]


def test_normalize_tool_refs_rejects_more_than_limit() -> None:
    refs = [_ref(tool_id=f"t{i}", tool_version_id=f"v{i}") for i in range(MAX_TOOL_REFS + 1)]
    with pytest.raises(ValidationFailedError) as excinfo:
        normalize_tool_refs(refs)
    detail = excinfo.value.details[0]
    assert detail["field"] == "tool_version_ids"
    assert str(MAX_TOOL_REFS) in detail["reason"]


def test_skill_config_hash_is_stable_and_based_on_content() -> None:
    ref_a = _ref(tool_id="t1", tool_version_id="v1")
    ref_b = _ref(tool_id="t2", tool_version_id="v2")
    base = skill_config_hash(body="body", tool_refs=[ref_a, ref_b], load_mode="always")
    assert base == skill_config_hash(body="body", tool_refs=[ref_b, ref_a], load_mode="always")
    assert base != skill_config_hash(body="body2", tool_refs=[ref_a, ref_b], load_mode="always")
    assert base != skill_config_hash(body="body", tool_refs=[ref_a], load_mode="always")


def test_render_skill_block_matches_runtime_and_preview_format() -> None:
    block = render_skill_block(
        name="天气助手",
        code="weather",
        version_no=3,
        description="查询天气时使用",
        body="先确认城市\n再调用工具",
    )
    assert block == (
        "## Skill: 天气助手 (weather v3)\n"
        "查询天气时使用\n\n"
        "先确认城市\n再调用工具\n"
        "---"
    )


def test_skill_create_schema_validates_code_and_description() -> None:
    payload = SkillCreateRequest(
        code="weather.helper-1",
        name="天气助手",
        description="查询天气时使用",
    )
    assert payload.code == "weather.helper-1"
    with pytest.raises(ValidationError):
        SkillCreateRequest(code="bad code", name="x", description="y")
    with pytest.raises(ValidationError):
        SkillCreateRequest(code="good", name="x", description="")


def test_agent_config_schema_defaults_skills_to_empty_and_forbids_unknown_fields() -> None:
    model_id = uuid.uuid4()
    prompt_version_id = uuid.uuid4()
    parsed = AgentConfigRequest(model_id=model_id, prompt_version_id=prompt_version_id)
    assert parsed.skills == []

    binding_id = uuid.uuid4()
    second_binding_id = uuid.uuid4()
    with_skills = AgentConfigRequest.model_validate(
        {
            "model_id": str(model_id),
            "prompt_version_id": str(prompt_version_id),
            "skills": [
                {"skill_version_id": str(binding_id)},
                {"skill_version_id": str(second_binding_id), "mode": "always"},
            ],
        }
    )
    assert [item.skill_version_id for item in with_skills.skills] == [
        binding_id,
        second_binding_id,
    ]
    assert with_skills.skills[0].mode is None
    assert with_skills.skills[1].mode == "always"

    with pytest.raises(ValidationError):
        AgentConfigRequest.model_validate(
            {"model_id": str(model_id), "prompt_version_id": str(prompt_version_id), "unknown": 1}
        )
    with pytest.raises(ValidationError):
        AgentConfigRequest.model_validate(
            {
                "model_id": str(model_id),
                "prompt_version_id": str(prompt_version_id),
                "skills": [{"skill_version_id": str(binding_id), "unknown": 1}],
            }
        )
