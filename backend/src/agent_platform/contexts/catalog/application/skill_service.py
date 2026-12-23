"""Skill 注册表：逻辑身份、不可变版本、租户授权、引用方与注入预览。

版本一经写入不可修改；保存新版本前校验正文、工具引用（存在、启用、已授权）
与同工具单选，并以配置摘要拒绝与最新版本完全相同的重复保存。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.exc import IntegrityError

from agent_platform.contexts.catalog.domain.enums import (
    RiskLevel,
    SkillStatus,
    ToolStatus,
)
from agent_platform.contexts.catalog.domain.skill import (
    aggregate_risk_level,
    normalize_tool_refs,
    render_skill_block,
    skill_config_hash,
    validate_body,
    validate_description,
    validate_load_mode,
)
from agent_platform.contexts.catalog.infrastructure.repositories import (
    SkillGrantRepository,
    SkillRepository,
    SkillVersionRepository,
    ToolGrantRepository,
    ToolRepository,
    ToolVersionRepository,
)
from agent_platform.contexts.catalog.infrastructure.tables import Skill, SkillVersion
from agent_platform.contexts.platform.application.audit_service import audit_service
from agent_platform.shared.context import ActorContext
from agent_platform.shared.db import session_scope
from agent_platform.shared.errors import (
    ConflictError,
    NotFoundError,
    ValidationFailedError,
)


@dataclass(frozen=True, slots=True)
class SkillView:
    """列表/详情的聚合视图：基础标识 + 最新版本摘要 + 授权与引用数。"""

    id: uuid.UUID
    code: str
    name: str
    description: str
    owner_id: uuid.UUID | None
    tags: list[str]
    status: SkillStatus
    risk_level: RiskLevel | None
    latest_version_no: int | None
    granted: bool
    reference_count: int
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class SkillGrantView:
    granted: bool
    granted_at: datetime | None
    granted_by: uuid.UUID | None


@dataclass(frozen=True, slots=True)
class SkillReferences:
    items: list[dict[str, Any]] = field(default_factory=list)

    @property
    def affected_environments(self) -> list[str]:
        environments: list[str] = []
        for item in self.items:
            for env in item.get("environments") or []:
                if env not in environments:
                    environments.append(env)
        return sorted(environments)


@dataclass(frozen=True, slots=True)
class SkillVersionDiff:
    base_version_no: int
    target_version_no: int
    identical: bool
    body_changed: bool
    body_base: str
    body_target: str
    tools_added: list[dict[str, Any]]
    tools_removed: list[dict[str, Any]]
    tools_changed: list[dict[str, Any]]
    risk_level: dict[str, Any]


@dataclass(frozen=True, slots=True)
class SkillInjectionPreview:
    skill_id: uuid.UUID
    skill_code: str
    skill_name: str
    skill_version_id: uuid.UUID
    version_no: int
    available: bool
    text: str | None
    char_count: int
    tools: list[dict[str, Any]]
    problems: list[dict[str, Any]]


def _to_view(
    skill: Skill,
    version: SkillVersion | None,
    *,
    granted: bool,
    reference_count: int,
) -> SkillView:
    return SkillView(
        id=skill.id,
        code=skill.code,
        name=skill.name,
        description=skill.description,
        owner_id=skill.owner_id,
        tags=list(skill.tags or []),
        status=skill.status,
        risk_level=version.risk_level if version is not None else None,
        latest_version_no=version.version_no if version is not None else None,
        granted=granted,
        reference_count=reference_count,
        created_at=skill.created_at,
        updated_at=skill.updated_at,
    )


def _tool_ref_view(ref: dict[str, Any]) -> dict[str, Any]:
    return {
        "tool_id": ref.get("tool_id"),
        "tool_code": ref.get("tool_code"),
        "tool_version_id": ref.get("tool_version_id"),
        "version_no": ref.get("version_no"),
        "risk_level": ref.get("risk_level"),
    }


class SkillService:
    async def create(
        self,
        *,
        actor: ActorContext,
        code: str,
        name: str,
        description: str,
        owner_id: uuid.UUID | None = None,
        tags: list[str] | None = None,
    ) -> SkillView:
        description = validate_description(description)
        async with session_scope(actor.tenant_id) as session:
            repo = SkillRepository()
            if await repo.by_code(session, tenant_id=actor.tenant_id, code=code):
                raise ConflictError(f"skill code {code!r} already exists")
            skill = await repo.create(
                session,
                tenant_id=actor.tenant_id,
                code=code,
                name=name,
                description=description,
                owner_id=owner_id,
                tags=tags or [],
                status=SkillStatus.DRAFT,
            )
            await audit_service.record(
                session,
                tenant_id=actor.tenant_id,
                action="skill.created",
                resource_type="skill",
                resource_id=skill.id,
                actor=actor,
                detail={"code": skill.code, "name": skill.name},
            )
            return _to_view(skill, None, granted=False, reference_count=0)

    async def list_skills(self, *, actor: ActorContext) -> list[SkillView]:
        async with session_scope(actor.tenant_id) as session:
            repo = SkillRepository()
            skills = await repo.list_skills(session, tenant_id=actor.tenant_id)
            versions = await SkillVersionRepository().latest_for_skills(
                session, skill_ids=[skill.id for skill in skills]
            )
            grants = await SkillGrantRepository().list_grants(session, tenant_id=actor.tenant_id)
            granted_skill_ids = {grant.skill_id for grant in grants}
            views: list[SkillView] = []
            for skill in skills:
                count = await repo.count_agent_version_references(
                    session, tenant_id=actor.tenant_id, skill_id=skill.id
                )
                views.append(
                    _to_view(
                        skill,
                        versions.get(skill.id),
                        granted=skill.id in granted_skill_ids,
                        reference_count=count,
                    )
                )
            return views

    async def get(self, *, actor: ActorContext, skill_id: uuid.UUID) -> SkillView:
        async with session_scope(actor.tenant_id) as session:
            repo = SkillRepository()
            skill = await repo.by_id(session, tenant_id=actor.tenant_id, skill_id=skill_id)
            if skill is None:
                raise NotFoundError("skill not found")
            version = await SkillVersionRepository().latest(session, skill_id=skill.id)
            granted = (
                await SkillGrantRepository().get(
                    session, tenant_id=actor.tenant_id, skill_id=skill.id
                )
                is not None
            )
            count = await repo.count_agent_version_references(
                session, tenant_id=actor.tenant_id, skill_id=skill.id
            )
            return _to_view(skill, version, granted=granted, reference_count=count)

    async def set_status(
        self, *, actor: ActorContext, skill_id: uuid.UUID, status: SkillStatus
    ) -> SkillView:
        if status == SkillStatus.DRAFT:
            raise ValidationFailedError.for_field("status", "cannot change status back to DRAFT")
        async with session_scope(actor.tenant_id) as session:
            repo = SkillRepository()
            skill = await repo.by_id(session, tenant_id=actor.tenant_id, skill_id=skill_id)
            if skill is None:
                raise NotFoundError("skill not found")
            if skill.status != status:
                previous = skill.status
                skill.status = status
                skill.updated_at = datetime.now(UTC)
                await session.flush()
                await audit_service.record(
                    session,
                    tenant_id=actor.tenant_id,
                    action="skill.status_changed",
                    resource_type="skill",
                    resource_id=skill.id,
                    actor=actor,
                    detail={"from": previous.value, "to": status.value},
                )
            version = await SkillVersionRepository().latest(session, skill_id=skill.id)
            granted = (
                await SkillGrantRepository().get(
                    session, tenant_id=actor.tenant_id, skill_id=skill.id
                )
                is not None
            )
            count = await repo.count_agent_version_references(
                session, tenant_id=actor.tenant_id, skill_id=skill.id
            )
            return _to_view(skill, version, granted=granted, reference_count=count)

    # ---------------------------------------------------------- 版本

    async def list_versions(
        self, *, actor: ActorContext, skill_id: uuid.UUID
    ) -> list[SkillVersion]:
        async with session_scope(actor.tenant_id) as session:
            if (
                await SkillRepository().by_id(
                    session, tenant_id=actor.tenant_id, skill_id=skill_id
                )
                is None
            ):
                raise NotFoundError("skill not found")
            return await SkillVersionRepository().list_for_skill(session, skill_id=skill_id)

    async def get_version(
        self, *, actor: ActorContext, version_id: uuid.UUID
    ) -> SkillVersion:
        async with session_scope(actor.tenant_id) as session:
            version = await SkillVersionRepository().by_id(
                session, tenant_id=actor.tenant_id, version_id=version_id
            )
            if version is None:
                raise NotFoundError("skill version not found")
            return version

    async def add_version(
        self,
        *,
        actor: ActorContext,
        skill_id: uuid.UUID,
        body: str,
        tool_version_ids: list[uuid.UUID],
        load_mode: str | None = None,
        note: str | None = None,
    ) -> SkillVersion:
        body_text = validate_body(body)
        mode = validate_load_mode(load_mode)
        async with session_scope(actor.tenant_id) as session:
            skill = await SkillRepository().by_id(
                session, tenant_id=actor.tenant_id, skill_id=skill_id
            )
            if skill is None:
                raise NotFoundError("skill not found")

            resolved = await self._resolve_tool_refs(
                session,
                tenant_id=actor.tenant_id,
                tool_version_ids=tool_version_ids,
            )
            refs = normalize_tool_refs(resolved)
            risk_level = aggregate_risk_level(ref["risk_level"] for ref in refs)
            digest = skill_config_hash(body=body_text, tool_refs=refs, load_mode=mode)

            repo = SkillVersionRepository()
            latest = await repo.latest(session, skill_id=skill_id)
            if latest is not None and latest.config_hash == digest:
                raise ConflictError(
                    "skill version has no changes from the latest version",
                    code="SKILL_VERSION_UNCHANGED",
                    details=[
                        {
                            "field": "body",
                            "reason": "configuration is identical to the latest version",
                            "latest_version_no": latest.version_no,
                        }
                    ],
                )
            version_no = await repo.next_version_no(session, skill_id=skill_id)
            try:
                async with session.begin_nested():
                    version = await repo.create(
                        session,
                        tenant_id=actor.tenant_id,
                        skill_id=skill_id,
                        version_no=version_no,
                        body=body_text,
                        tool_refs=refs,
                        load_mode=mode.value,
                        risk_level=risk_level,
                        config_hash=digest,
                        note=note,
                        created_by=actor.actor_id,
                    )
            except IntegrityError as exc:
                raise ConflictError("skill version conflict, retry the request") from exc

            if skill.status == SkillStatus.DRAFT:
                skill.status = SkillStatus.ACTIVE
                skill.updated_at = datetime.now(UTC)
                await session.flush()
            await audit_service.record(
                session,
                tenant_id=actor.tenant_id,
                action="skill.version_created",
                resource_type="skill",
                resource_id=skill.id,
                actor=actor,
                detail={"version_no": version.version_no, "config_hash": digest},
            )
            return version

    async def _resolve_tool_refs(
        self,
        session,
        *,
        tenant_id: uuid.UUID,
        tool_version_ids: list[uuid.UUID],
    ) -> list[dict[str, Any]]:
        """校验被引用工具版本存在、未删除、启用且本租户已授权。"""
        seen: set[uuid.UUID] = set()
        resolved: list[dict[str, Any]] = []
        for tool_version_id in tool_version_ids:
            if tool_version_id in seen:
                continue
            seen.add(tool_version_id)
            version = await ToolVersionRepository().by_id(
                session, tenant_id=tenant_id, version_id=tool_version_id
            )
            if version is None:
                raise ValidationFailedError(
                    "referenced tool version is not available",
                    details=[
                        {
                            "field": "tool_version_ids",
                            "resource_id": str(tool_version_id),
                            "reason": "not found",
                        }
                    ],
                )
            tool = await ToolRepository().by_id(
                session,
                tenant_id=tenant_id,
                tool_id=version.tool_id,
                include_deleted=True,
            )
            if tool is None:
                raise ValidationFailedError(
                    "referenced tool is not available",
                    details=[
                        {
                            "field": "tool_version_ids",
                            "resource_id": str(tool_version_id),
                            "reason": "not found",
                        }
                    ],
                )
            if tool.deleted_at is not None:
                raise ValidationFailedError(
                    "referenced tool is not available",
                    details=[
                        {
                            "field": "tool_version_ids",
                            "resource_id": str(tool_version_id),
                            "tool_code": tool.code,
                            "reason": "tool is deleted",
                        }
                    ],
                )
            if tool.status != ToolStatus.ACTIVE:
                raise ValidationFailedError(
                    "referenced tool is not available",
                    details=[
                        {
                            "field": "tool_version_ids",
                            "resource_id": str(tool_version_id),
                            "tool_code": tool.code,
                            "reason": "tool is disabled",
                        }
                    ],
                )
            if (
                await ToolGrantRepository().get(
                    session, tenant_id=tenant_id, tool_id=tool.id
                )
                is None
            ):
                raise ValidationFailedError(
                    "referenced tool is not granted",
                    details=[
                        {
                            "field": "tool_version_ids",
                            "resource_id": str(tool_version_id),
                            "tool_code": tool.code,
                            "reason": "tool is not granted",
                        }
                    ],
                )
            resolved.append(
                {
                    "tool_id": str(tool.id),
                    "tool_code": tool.code,
                    "tool_version_id": str(version.id),
                    "version_no": version.version_no,
                    "risk_level": version.risk_level.value,
                }
            )
        return resolved

    # ---------------------------------------------------------- 差异与预览

    async def diff(
        self,
        *,
        actor: ActorContext,
        base_version_id: uuid.UUID,
        target_version_id: uuid.UUID,
    ) -> SkillVersionDiff:
        async with session_scope(actor.tenant_id) as session:
            repo = SkillVersionRepository()
            base = await repo.by_id(
                session, tenant_id=actor.tenant_id, version_id=base_version_id
            )
            target = await repo.by_id(
                session, tenant_id=actor.tenant_id, version_id=target_version_id
            )
            if base is None or target is None:
                raise NotFoundError("skill version not found")
            if base.skill_id != target.skill_id:
                raise ValidationFailedError(
                    "versions belong to different skills",
                    details=[
                        {
                            "field": "target_version_id",
                            "reason": "must belong to the same skill as base_version_id",
                        }
                    ],
                )
            return _diff_versions(base, target)

    async def preview_version(
        self, *, actor: ActorContext, skill_id: uuid.UUID, version_id: uuid.UUID
    ) -> SkillInjectionPreview:
        """注入预览：只读，不发起执行、不产生运行记录。"""
        async with session_scope(actor.tenant_id) as session:
            skill = await SkillRepository().by_id(
                session, tenant_id=actor.tenant_id, skill_id=skill_id
            )
            if skill is None:
                raise NotFoundError("skill not found")
            version = await SkillVersionRepository().by_id(
                session, tenant_id=actor.tenant_id, version_id=version_id
            )
            if version is None or version.skill_id != skill_id:
                raise NotFoundError("skill version not found")

            problems: list[dict[str, Any]] = []
            try:
                validate_body(version.body)
            except ValidationFailedError as exc:
                problems.extend(exc.details)

            tools: list[dict[str, Any]] = []
            for ref in version.tool_refs or []:
                tool_version_id = uuid.UUID(str(ref["tool_version_id"]))
                failure = await self._tool_ref_problem(
                    session,
                    tenant_id=actor.tenant_id,
                    tool_id=uuid.UUID(str(ref["tool_id"])),
                    tool_version_id=tool_version_id,
                )
                if failure is not None:
                    problems.append(
                        {
                            "field": "tool_version_ids",
                            "resource_id": str(tool_version_id),
                            "tool_code": ref.get("tool_code"),
                            "reason": failure,
                        }
                    )
                tools.append(
                    {
                        **ref,
                        "available": failure is None,
                        "reason": failure,
                        "source": f"skill:{skill.code}",
                    }
                )
            if problems:
                return SkillInjectionPreview(
                    skill_id=skill.id,
                    skill_code=skill.code,
                    skill_name=skill.name,
                    skill_version_id=version.id,
                    version_no=version.version_no,
                    available=False,
                    text=None,
                    char_count=0,
                    tools=[],
                    problems=problems,
                )
            text = render_skill_block(
                name=skill.name,
                code=skill.code,
                version_no=version.version_no,
                description=skill.description,
                body=version.body,
            )
            return SkillInjectionPreview(
                skill_id=skill.id,
                skill_code=skill.code,
                skill_name=skill.name,
                skill_version_id=version.id,
                version_no=version.version_no,
                available=True,
                text=text,
                char_count=len(text),
                tools=tools,
                problems=[],
            )

    async def _tool_ref_problem(
        self,
        session,
        *,
        tenant_id: uuid.UUID,
        tool_id: uuid.UUID,
        tool_version_id: uuid.UUID,
    ) -> str | None:
        version = await ToolVersionRepository().by_id(
            session, tenant_id=tenant_id, version_id=tool_version_id
        )
        if version is None:
            return "not found"
        tool = await ToolRepository().by_id(
            session, tenant_id=tenant_id, tool_id=tool_id, include_deleted=True
        )
        if tool is None:
            return "not found"
        if tool.deleted_at is not None:
            return "tool is deleted"
        if tool.status != ToolStatus.ACTIVE:
            return "tool is disabled"
        if (
            await ToolGrantRepository().get(session, tenant_id=tenant_id, tool_id=tool.id)
            is None
        ):
            return "tool is not granted"
        return None

    # ---------------------------------------------------------- 授权与引用方

    async def get_grant(self, *, actor: ActorContext, skill_id: uuid.UUID) -> SkillGrantView:
        async with session_scope(actor.tenant_id) as session:
            if (
                await SkillRepository().by_id(
                    session, tenant_id=actor.tenant_id, skill_id=skill_id
                )
                is None
            ):
                raise NotFoundError("skill not found")
            grant = await SkillGrantRepository().get(
                session, tenant_id=actor.tenant_id, skill_id=skill_id
            )
            if grant is None:
                return SkillGrantView(granted=False, granted_at=None, granted_by=None)
            return SkillGrantView(
                granted=True, granted_at=grant.created_at, granted_by=grant.granted_by
            )

    async def grant(self, *, actor: ActorContext, skill_id: uuid.UUID) -> None:
        async with session_scope(actor.tenant_id) as session:
            if (
                await SkillRepository().by_id(
                    session, tenant_id=actor.tenant_id, skill_id=skill_id
                )
                is None
            ):
                raise NotFoundError("skill not found")
            repo = SkillGrantRepository()
            if await repo.get(session, tenant_id=actor.tenant_id, skill_id=skill_id) is not None:
                raise ConflictError("skill is already granted to this tenant")
            await repo.create(
                session, tenant_id=actor.tenant_id, skill_id=skill_id, granted_by=actor.actor_id
            )

    async def revoke(self, *, actor: ActorContext, skill_id: uuid.UUID) -> None:
        async with session_scope(actor.tenant_id) as session:
            if (
                await SkillRepository().by_id(
                    session, tenant_id=actor.tenant_id, skill_id=skill_id
                )
                is None
            ):
                raise NotFoundError("skill not found")
            deleted = await SkillGrantRepository().delete(
                session, tenant_id=actor.tenant_id, skill_id=skill_id
            )
            if deleted == 0:
                raise NotFoundError("skill grant not found")

    async def references(
        self,
        *,
        actor: ActorContext,
        skill_id: uuid.UUID,
        version_id: uuid.UUID | None = None,
    ) -> SkillReferences:
        async with session_scope(actor.tenant_id) as session:
            if (
                await SkillRepository().by_id(
                    session, tenant_id=actor.tenant_id, skill_id=skill_id
                )
                is None
            ):
                raise NotFoundError("skill not found")
            items = await SkillRepository().list_references(
                session,
                tenant_id=actor.tenant_id,
                skill_id=skill_id,
                version_id=version_id,
            )
            return SkillReferences(items=items)


def _diff_versions(base: SkillVersion, target: SkillVersion) -> SkillVersionDiff:
    base_by_code = {str(item["tool_code"]): item for item in base.tool_refs or []}
    target_by_code = {str(item["tool_code"]): item for item in target.tool_refs or []}

    added = [
        _tool_ref_view(ref)
        for code, ref in target_by_code.items()
        if code not in base_by_code
    ]
    removed = [
        _tool_ref_view(ref)
        for code, ref in base_by_code.items()
        if code not in target_by_code
    ]
    changed = [
        {
            "tool_code": code,
            "base": _tool_ref_view(base_by_code[code]),
            "target": _tool_ref_view(target_by_code[code]),
        }
        for code in sorted(set(base_by_code) & set(target_by_code))
        if base_by_code[code].get("tool_version_id") != target_by_code[code].get("tool_version_id")
    ]
    return SkillVersionDiff(
        base_version_no=base.version_no,
        target_version_no=target.version_no,
        identical=base.config_hash == target.config_hash,
        body_changed=base.body != target.body,
        body_base=base.body,
        body_target=target.body,
        tools_added=added,
        tools_removed=removed,
        tools_changed=changed,
        risk_level={
            "changed": base.risk_level != target.risk_level,
            "base": base.risk_level.value,
            "target": target.risk_level.value,
        },
    )


skill_service = SkillService()
