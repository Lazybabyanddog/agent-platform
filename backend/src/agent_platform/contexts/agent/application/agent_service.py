"""Agent 与版本快照。

建版本 = 解析引用 + 冻结内容 + 记录绑定 + 计算 hash，全部在同一个事务里完成，
所以拿到版本号时就一定拿到了一份自洽、可回放的配置。
"""

from __future__ import annotations

import builtins
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.exc import IntegrityError

from agent_platform.contexts.agent.domain.enums import (
    AgentStatus,
    AgentType,
    Environment,
    ListingSubjectType,
)
from agent_platform.contexts.agent.domain.snapshot import (
    SNAPSHOT_SCHEMA_VERSION,
    bindings_for_snapshot,
    build_snapshot,
    diff_snapshots,
    normalize_policy,
    normalize_runtime_context,
)
from agent_platform.contexts.agent.domain.status import ensure_transition
from agent_platform.contexts.agent.infrastructure.repositories import (
    AgentRepository,
    AgentVersionRepository,
    BindingRepository,
    ListingRepository,
    PointerRepository,
    ReleaseRepository,
)
from agent_platform.contexts.agent.infrastructure.tables import (
    Agent,
    AgentListing,
    AgentVersion,
)
from agent_platform.contexts.catalog.domain.enums import (
    ModelStatus,
    PromptStatus,
    ProviderStatus,
    SkillStatus,
    ToolStatus,
)
from agent_platform.contexts.catalog.domain.params import normalize_params
from agent_platform.contexts.catalog.domain.skill import (
    MAX_AGENT_SKILLS,
    validate_load_mode,
)
from agent_platform.contexts.catalog.infrastructure.repositories import (
    ModelRepository,
    PromptRepository,
    PromptVersionRepository,
    ProviderRepository,
    SkillGrantRepository,
    SkillRepository,
    SkillVersionRepository,
    ToolGrantRepository,
    ToolRepository,
    ToolVersionRepository,
)
from agent_platform.contexts.execution.infrastructure.repositories import RunRepository
from agent_platform.contexts.platform.application.audit_service import audit_service
from agent_platform.settings import get_settings
from agent_platform.shared.context import ActorContext
from agent_platform.shared.db import session_scope
from agent_platform.shared.errors import (
    ConflictError,
    NotFoundError,
    ResourceUnavailableError,
    ValidationFailedError,
)
from agent_platform.shared.hashing import config_hash


@dataclass(frozen=True, slots=True)
class AgentListItem:
    """列表/详情条目：身份、三环境生效状态与广场上架状态一起返回。"""

    agent: Agent
    environments: dict[str, dict[str, Any] | None]
    listing: AgentListing | None = None


@dataclass(frozen=True, slots=True)
class PlazaAgentItem:
    """广场卡片条目：展示身份、所属人、PROD 生效版本与上架时间。"""

    id: uuid.UUID
    code: str
    name: str
    description: str | None
    avatar_key: str | None
    tags: builtins.list[str]
    owner_id: uuid.UUID | None
    owner_name: str | None
    prod_version_no: int
    prod_released_at: datetime
    listed_at: datetime | None


@dataclass(frozen=True, slots=True)
class ListingAccessSubject:
    type: ListingSubjectType
    id: uuid.UUID


@dataclass(frozen=True, slots=True)
class AgentReadiness:
    agent_id: uuid.UUID
    agent_version_id: uuid.UUID
    version_no: int
    config_hash: str
    ready: bool
    bindings: builtins.list[dict[str, Any]]
    preview: dict[str, Any] | None


@dataclass(frozen=True, slots=True)
class AssembleResult:
    """装配结果：快照与不可用引用明细。

    保存版本与预览执行都只拿这一份结果，前者在无问题时才落库，后者直接执行，
    因此"预览能跑、保存报错"在结构上不会出现。
    """

    snapshot: dict[str, Any]
    config_hash: str
    problems: builtins.list[dict[str, Any]] = field(default_factory=list)

    @property
    def available(self) -> bool:
        return not self.problems


class AgentService:
    async def create(
        self,
        *,
        actor: ActorContext,
        code: str,
        name: str,
        description: str | None = None,
        tags: builtins.list[str] | None = None,
        agent_type: AgentType = AgentType.CHAT,
        model_id: uuid.UUID | None = None,
        prompt_version_id: uuid.UUID | None = None,
        tool_version_ids: builtins.list[uuid.UUID] | None = None,
        skills: builtins.list[dict[str, Any]] | None = None,
        params: dict[str, Any] | None = None,
        policy: dict[str, Any] | None = None,
        runtime_context: builtins.list[str] | None = None,
    ) -> Agent:
        """创建逻辑身份；提供初始配置时在同一事务内生成版本 1。

        装配失败会让整个事务回滚，租户下不会留下"有身份没配置"的半成品。
        """
        has_config = any(item is not None for item in (model_id, prompt_version_id))
        if has_config and (model_id is None or prompt_version_id is None):
            raise ValidationFailedError(
                "initial config requires both model_id and prompt_version_id",
                details=[{"field": "config", "reason": "model_id and prompt_version_id are required"}],
            )

        async with session_scope() as session:
            repo = AgentRepository()
            if await repo.by_code(session, code=code):
                raise ConflictError(f"agent code {code!r} already exists")
            agent = await repo.create(

                session,
                code=code,
                name=name,
                description=description,
                type=agent_type,
                owner_id=actor.actor_id,
                tags=tags or [],
                status=AgentStatus.DRAFT,
            )
            if model_id is not None and prompt_version_id is not None:
                assembled = await self.assemble_snapshot(
                    session,
                    agent_code=agent.code,
                    model_id=model_id,
                    prompt_version_id=prompt_version_id,
                    tool_version_ids=tool_version_ids or [],
                    skills=skills,
                    params=params,
                    policy=policy,
                    runtime_context=runtime_context,
                )
                if not assembled.available:
                    raise ResourceUnavailableError(
                        "referenced resources are not available", details=assembled.problems
                    )
                await self._persist_version(
                    session,
                    agent_id=agent.id,
                    assembled=assembled,
                    note="initial config",
                    created_by=actor.actor_id,
                )
            return agent

    async def copy(
        self,
        *,
        actor: ActorContext,
        agent_id: uuid.UUID,
        code: str,
        name: str | None = None,
    ) -> Agent:
        """复制身份与最新配置；不复制发布、指针与运行记录。"""
        async with session_scope() as session:
            repo = AgentRepository()
            source = await repo.by_id(session, agent_id=agent_id)
            if source is None:
                raise NotFoundError("agent not found")
            if source.status == AgentStatus.ARCHIVED:
                raise ConflictError("agent is archived", code="AGENT_ARCHIVED")
            if await repo.by_code(session, code=code):
                raise ConflictError(f"agent code {code!r} already exists")

            copied = await repo.create(
                session,
                code=code,
                name=name or f"{source.name} (copy)",
                description=source.description,
                type=source.type,
                owner_id=actor.actor_id,
                tags=list(source.tags),
                status=AgentStatus.DRAFT,
            )
            latest = await AgentVersionRepository().latest_for_agent(
                session, agent_id=source.id
            )
            if latest is not None:
                version = await AgentVersionRepository().create(
                    session,
                    agent_id=copied.id,
                    version_no=1,
                    snapshot_schema_version=latest.snapshot_schema_version,
                    snapshot=latest.snapshot,
                    config_hash=latest.config_hash,
                    note=f"copied from {source.code}#v{latest.version_no}",
                    created_by=actor.actor_id,
                )
                await BindingRepository().create_many(
                    session,
                    bindings=bindings_for_snapshot(
                        agent_version_id=version.id, snapshot=version.snapshot
                    ),
                )
            await audit_service.record(
                session,
                action="agent.copied",
                resource_type="agent",
                resource_id=copied.id,
                actor=actor,
                detail={
                    "source_agent_id": str(source.id),
                    "source_code": source.code,
                    "source_version_no": latest.version_no if latest else None,
                    "config_hash": latest.config_hash if latest else None,
                },
            )
            return copied

    async def _status_result(self, session, agent: Agent) -> AgentListItem:
        environments = await self._environments_map(session, agent_ids=[agent.id])
        listing = await ListingRepository().get(session, agent_id=agent.id)
        return AgentListItem(
            agent=agent, environments=environments[agent.id], listing=listing
        )

    async def activate(self, *, actor: ActorContext, agent_id: uuid.UUID) -> AgentListItem:
        """重新启用：只对发布过的 Agent 有效，且不改动发布指针。"""
        async with session_scope() as session:
            agent = await self._load(session, agent_id=agent_id)
            if agent.status == AgentStatus.ACTIVE:
                return await self._status_result(session, agent)
            ensure_transition(agent.status, AgentStatus.ACTIVE)
            if (
                await ReleaseRepository().count_for_agent(
                    session, agent_id=agent_id
                )
                == 0
            ):
                raise ConflictError(
                    "agent has never been published",
                    code="AGENT_NOT_PUBLISHED",
                    details=[
                        {
                            "field": "status",
                            "reason": "publish the agent at least once before activating it",
                        }
                    ],
                )
            previous = agent.status
            agent.status = AgentStatus.ACTIVE
            await audit_service.record(
                session,
                action="agent.activated",
                resource_type="agent",
                resource_id=agent.id,
                actor=actor,
                detail={"from": previous.value, "to": AgentStatus.ACTIVE.value},
            )
            await session.refresh(agent)
            return await self._status_result(session, agent)

    async def deactivate(self, *, actor: ActorContext, agent_id: uuid.UUID) -> AgentListItem:
        """停用：立即阻断新调用，发布记录与指针保持不变。"""
        async with session_scope() as session:
            agent = await self._load(session, agent_id=agent_id)
            if agent.status == AgentStatus.INACTIVE:
                return await self._status_result(session, agent)
            ensure_transition(agent.status, AgentStatus.INACTIVE)
            agent.status = AgentStatus.INACTIVE
            await audit_service.record(
                session,
                action="agent.deactivated",
                resource_type="agent",
                resource_id=agent.id,
                actor=actor,
                detail={"to": AgentStatus.INACTIVE.value},
            )
            await session.refresh(agent)
            return await self._status_result(session, agent)

    async def archive(self, *, actor: ActorContext, agent_id: uuid.UUID) -> AgentListItem:
        """归档：保留编码与全部历史，终态不可回退。"""
        async with session_scope() as session:
            agent = await self._load(session, agent_id=agent_id)
            if agent.status == AgentStatus.ARCHIVED:
                return await self._status_result(session, agent)
            ensure_transition(agent.status, AgentStatus.ARCHIVED)
            previous = agent.status
            agent.status = AgentStatus.ARCHIVED
            await audit_service.record(
                session,
                action="agent.archived",
                resource_type="agent",
                resource_id=agent.id,
                actor=actor,
                detail={"from": previous.value, "to": AgentStatus.ARCHIVED.value},
            )
            await session.refresh(agent)
            return await self._status_result(session, agent)

    async def delete(self, *, actor: ActorContext, agent_id: uuid.UUID) -> None:
        """软删除：读取路径全部消失、编码立即释放，版本与运行历史原样保留。

        不物理删除是为了让历史会话、审计与运行记录仍能回溯到当时的 Agent；
        调用侧由 `_resolve_release` 的 `AGENT_DELETED` 门禁明确拒绝。
        """
        async with session_scope() as session:
            agent = await self._load(session, agent_id=agent_id)
            counts = {
                "versions": await AgentVersionRepository().count_for_agent(
                    session, agent_id=agent_id
                ),
                "releases": await ReleaseRepository().count_for_agent(
                    session, agent_id=agent_id
                ),
                "runs": await RunRepository().count_for_agent(
                    session, agent_id=agent_id
                ),
            }
            agent.deleted_at = datetime.now(UTC)
            await audit_service.record(
                session,
                action="agent.deleted",
                resource_type="agent",
                resource_id=agent.id,
                actor=actor,
                detail={
                    "code": agent.code,
                    "status": agent.status.value,
                    "soft": True,
                    **{f"{key}_count": value for key, value in counts.items()},
                },
            )

    async def list(self, *, actor: ActorContext) -> builtins.list[Agent]:
        async with session_scope() as session:
            return await AgentRepository().list(session)

    async def list_page(
        self,
        *,
        actor: ActorContext,
        status: AgentStatus | None = None,
        agent_type: AgentType | None = None,
        tag: str | None = None,
        q: str | None = None,
        listed: bool | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[builtins.list[AgentListItem], int]:
        """一页 Agent 加三环境生效状态与上架状态，固定三次查询。"""
        async with session_scope() as session:
            repo = AgentRepository()
            offset = (page - 1) * page_size
            agents = await repo.list_page(
                session,
                status=status,
                agent_type=agent_type,
                tag=tag,
                q=q,
                listed=listed,
                limit=page_size,
                offset=offset,
            )
            total = await repo.count_page(
                session,
                status=status,
                agent_type=agent_type,
                tag=tag,
                q=q,
                listed=listed,
            )
            agent_ids = [item.id for item in agents]
            environments = await self._environments_map(session, agent_ids=agent_ids)
            listings = await ListingRepository().get_map(session, agent_ids=agent_ids)
            return (
                [
                    AgentListItem(
                        agent=item,
                        environments=environments[item.id],
                        listing=listings.get(item.id),
                    )
                    for item in agents
                ],
                total,
            )

    async def get(self, *, actor: ActorContext, agent_id: uuid.UUID) -> Agent:
        async with session_scope() as session:
            return await self._load(session, agent_id=agent_id)

    async def get_detail(self, *, actor: ActorContext, agent_id: uuid.UUID) -> AgentListItem:
        async with session_scope() as session:
            agent = await self._load(session, agent_id=agent_id)
            environments = await self._environments_map(
                session, agent_ids=[agent_id]
            )
            listing = await ListingRepository().get(session, agent_id=agent_id)
            return AgentListItem(
                agent=agent, environments=environments[agent_id], listing=listing
            )

    async def list_agent_plaza(
        self,
        *,
        actor: ActorContext,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[builtins.list[PlazaAgentItem], int]:
        """广场卡片：未删除 ∧ 已上架 ∧ PROD 指针存在 ∧ 非停用/归档 ∧ 可见范围命中。"""
        async with session_scope() as session:
            repo = ListingRepository()
            offset = (page - 1) * page_size
            rows = await repo.plaza_page(
                session,
                actor_type=actor.actor_type,
                actor_id=actor.actor_id,
                limit=page_size,
                offset=offset,
            )
            total = await repo.plaza_count(
                session, actor_type=actor.actor_type, actor_id=actor.actor_id
            )
            return (
                [
                    PlazaAgentItem(
                        id=agent.id,
                        code=agent.code,
                        name=agent.name,
                        description=agent.description,
                        avatar_key=agent.avatar_key,
                        tags=list(agent.tags),
                        owner_id=agent.owner_id,
                        owner_name=owner_name,
                        prod_version_no=version.version_no,
                        prod_released_at=release.released_at,
                        listed_at=listing.listed_at,
                    )
                    for agent, listing, release, version, owner_name in rows
                ],
                total,
            )

    async def set_avatar(
        self, *, actor: ActorContext, agent_id: uuid.UUID, avatar_key: str | None
    ) -> AgentListItem:
        """只替换展示头像，不改变发布时间、版本或上架状态。"""
        async with session_scope() as session:
            agent = await self._load(session, agent_id=agent_id)
            previous = agent.avatar_key
            agent.avatar_key = avatar_key
            if previous != avatar_key:
                await audit_service.record(
                    session,
                    action="agent.avatar_updated",
                    resource_type="agent",
                    resource_id=agent.id,
                    actor=actor,
                    detail={"from": previous, "to": avatar_key},
                )
                await session.refresh(agent)
            return await self._status_result(session, agent)

    async def set_listing(
        self, *, actor: ActorContext, agent_id: uuid.UUID, listed: bool
    ) -> AgentListing:
        """上架/下架：只改展示域状态，不触碰 AgentStatus、发布记录与指针。"""
        async with session_scope() as session:
            agent = await self._load(session, agent_id=agent_id)
            repo = ListingRepository()
            existing = await repo.get(session, agent_id=agent_id)
            now = datetime.now(UTC)
            if listed:
                pointer = await PointerRepository().get(
                    session, agent_id=agent_id, env=Environment.PROD
                )
                if pointer is None:
                    raise ConflictError(
                        "agent is not published in PROD",
                        code="AGENT_NOT_PUBLISHED_IN_PROD",
                        details=[
                            {
                                "field": "listing",
                                "reason": "publish the agent to PROD before listing it in the plaza",
                            }
                        ],
                    )
            if existing is not None and existing.listed == listed:
                return existing
            listed_at = now if listed else existing.listed_at if existing else None
            listed_by = actor.actor_id if listed else existing.listed_by if existing else None
            listing = await repo.save(
                session,
                agent_id=agent_id,
                listed=listed,
                listed_at=listed_at,
                listed_by=listed_by,
                updated_at=now,
            )
            await audit_service.record(
                session,
                action="agent.listed" if listed else "agent.unlisted",
                resource_type="agent",
                resource_id=agent.id,
                actor=actor,
                detail={"listed": listed, "listed_at": listed_at.isoformat() if listed_at else None},
            )
            return listing

    async def set_listing_access(
        self,
        *,
        actor: ActorContext,
        agent_id: uuid.UUID,
        subjects: builtins.list[ListingAccessSubject],
    ) -> builtins.list[ListingAccessSubject]:
        """整体替换可见范围；空列表表示恢复默认（对所有具备 agent:read 的成员可见）。"""
        async with session_scope() as session:
            agent = await self._load(session, agent_id=agent_id)
            repo = ListingRepository()
            listing = await repo.get(session, agent_id=agent_id)
            if listing is None:
                now = datetime.now(UTC)
                await repo.save(
                    session,
                    agent_id=agent_id,
                    listed=False,
                    listed_at=None,
                    listed_by=None,
                    updated_at=now,
                )
            rows = await repo.replace_access(
                session,
                agent_id=agent_id,
                subjects=[(item.type, item.id) for item in subjects],
            )
            await audit_service.record(
                session,
                action="agent.listing_access_updated",
                resource_type="agent",
                resource_id=agent.id,
                actor=actor,
                detail={"subjects": [{"type": item.type.value, "id": str(item.id)} for item in subjects]},
            )
            return [ListingAccessSubject(type=row.subject_type, id=row.subject_id) for row in rows]

    async def get_listing_access(
        self, *, actor: ActorContext, agent_id: uuid.UUID
    ) -> builtins.list[ListingAccessSubject]:
        async with session_scope() as session:
            await self._load(session, agent_id=agent_id)
            rows = await ListingRepository().list_access(session, agent_id=agent_id)
            return [ListingAccessSubject(type=row.subject_type, id=row.subject_id) for row in rows]

    async def _environments_map(
        self,
        session,
        *,
        agent_ids: builtins.list[uuid.UUID],
    ) -> dict[uuid.UUID, dict[str, dict[str, Any] | None]]:
        result: dict[uuid.UUID, dict[str, dict[str, Any] | None]] = {
            agent_id: {env.value: None for env in Environment} for agent_id in agent_ids
        }
        rows = await PointerRepository().list_with_release(
            session, agent_ids=agent_ids
        )
        for pointer, release, version in rows:
            result[pointer.agent_id][pointer.env.value] = {
                "agent_version_id": version.id,
                "version_no": version.version_no,
                "release_id": release.id,
                "released_at": release.released_at,
            }
        return result

    async def readiness(
        self, *, actor: ActorContext, agent_id: uuid.UUID, version_id: uuid.UUID
    ) -> AgentReadiness:
        """发布前体检：逐个绑定给可用性与原因，并附同摘要的最近预览。"""
        async with session_scope() as session:
            await self._load(session, agent_id=agent_id)
            version = await AgentVersionRepository().by_id(
                session, version_id=version_id
            )
            if version is None or version.agent_id != agent_id:
                raise NotFoundError("agent version not found")

            snapshot = version.snapshot
            _, model_problems = await self._resolve_model(
                session,
                model_id=uuid.UUID(str(snapshot["model"]["model_id"])),
                params=snapshot["model"].get("params"),
            )
            _, prompt_problems = await self._resolve_prompt(
                session,
                prompt_version_id=uuid.UUID(str(snapshot["prompt"]["prompt_version_id"])),
            )
            _, skill_problems = await self._resolve_skills(
                session,
                skills=[
                    {
                        "skill_version_id": item.get("skill_version_id"),
                        "mode": item.get("load_mode"),
                    }
                    for item in snapshot.get("skills") or []
                ],
            )
            skill_reasons = {
                problem["resource_id"]: problem["reason"] for problem in skill_problems
            }
            _, tool_problems = await self._resolve_tools(
                session,
                tool_version_ids=[
                    uuid.UUID(str(item["tool_version_id"]))
                    for item in snapshot.get("tools", [])
                ],
            )
            tool_reasons = {
                problem["resource_id"]: problem["reason"] for problem in tool_problems
            }

            bindings: builtins.list[dict[str, Any]] = [
                {
                    "role": "MODEL",
                    "resource_type": "MODEL",
                    "resource_id": snapshot["model"]["model_id"],
                    "resource_version_id": None,
                    "available": not model_problems,
                    "reason": model_problems[0]["reason"] if model_problems else None,
                },
                {
                    "role": "PROMPT",
                    "resource_type": "PROMPT_VERSION",
                    "resource_id": snapshot["prompt"]["prompt_id"],
                    "resource_version_id": snapshot["prompt"]["prompt_version_id"],
                    "available": not prompt_problems,
                    "reason": prompt_problems[0]["reason"] if prompt_problems else None,
                },
            ]
            for skill in snapshot.get("skills") or []:
                reason = skill_reasons.get(str(skill["skill_version_id"]))
                bindings.append(
                    {
                        "role": "SKILL",
                        "resource_type": "SKILL_VERSION",
                        "resource_id": skill["skill_id"],
                        "resource_version_id": skill["skill_version_id"],
                        "available": reason is None,
                        "reason": reason,
                    }
                )
            for tool in snapshot.get("tools", []):
                reason = tool_reasons.get(str(tool["tool_version_id"]))
                bindings.append(
                    {
                        "role": "TOOL",
                        "resource_type": "TOOL_VERSION",
                        "resource_id": tool["tool_id"],
                        "resource_version_id": tool["tool_version_id"],
                        "available": reason is None,
                        "reason": reason,
                    }
                )

            run = await RunRepository().latest_preview_for_config(
                session,
                agent_id=agent_id,
                config_hash=version.config_hash,
            )
            preview = (
                {
                    "run_id": run.id,
                    "status": run.status.value if hasattr(run.status, "value") else run.status,
                    "started_at": run.started_at,
                    "finished_at": run.finished_at,
                    "trace_id": run.trace_id,
                }
                if run is not None
                else None
            )
            return AgentReadiness(
                agent_id=agent_id,
                agent_version_id=version.id,
                version_no=version.version_no,
                config_hash=version.config_hash,
                ready=all(item["available"] for item in bindings),
                bindings=bindings,
                preview=preview,
            )

    async def list_versions(self, *, actor: ActorContext, agent_id: uuid.UUID) -> builtins.list[AgentVersion]:
        async with session_scope() as session:
            if await AgentRepository().by_id(
                session, agent_id=agent_id
            ) is None:
                raise NotFoundError("agent not found")
            return await AgentVersionRepository().list_for_agent(session, agent_id=agent_id)

    async def get_version(self, *, actor: ActorContext, version_id: uuid.UUID) -> AgentVersion:
        async with session_scope() as session:
            version = await AgentVersionRepository().by_id(
                session, version_id=version_id
            )
            if version is None:
                raise NotFoundError("agent version not found")
            return version

    async def diff_versions(
        self,
        *,
        actor: ActorContext,
        base_version_id: uuid.UUID,
        target_version_id: uuid.UUID,
    ) -> dict[str, Any]:
        """对比两个版本的资源绑定与运行策略，用于发布前确认变更范围。"""
        async with session_scope() as session:
            repo = AgentVersionRepository()
            base = await repo.by_id(session, version_id=base_version_id)
            target = await repo.by_id(
                session, version_id=target_version_id
            )
            if base is None or target is None:
                raise NotFoundError("agent version not found")
            if base.agent_id != target.agent_id:
                raise ValidationFailedError(
                    "versions belong to different agents",
                    details=[
                        {
                            "field": "target_version_id",
                            "reason": "must belong to the same agent as base_version_id",
                        }
                    ],
                )
            return {
                "base_version_no": base.version_no,
                "target_version_no": target.version_no,
                "config_hash_changed": base.config_hash != target.config_hash,
                **diff_snapshots(base.snapshot, target.snapshot),
            }

    async def create_version(
        self,
        *,
        actor: ActorContext,
        agent_id: uuid.UUID,
        model_id: uuid.UUID,
        prompt_version_id: uuid.UUID,
        tool_version_ids: builtins.list[uuid.UUID] | None = None,
        skills: builtins.list[dict[str, Any]] | None = None,
        params: dict[str, Any] | None = None,
        policy: dict[str, Any] | None = None,
        runtime_context: builtins.list[str] | None = None,
        note: str | None = None,
        base_version_id: uuid.UUID | None = None,
    ) -> AgentVersion:
        async with session_scope() as session:
            agent = await AgentRepository().by_id(
                session, agent_id=agent_id
            )
            if agent is None:
                raise NotFoundError("agent not found")
            if agent.status == AgentStatus.ARCHIVED:
                raise ConflictError("agent is archived", code="AGENT_ARCHIVED")

            assembled = await self.assemble_snapshot(
                session,
                agent_code=agent.code,
                model_id=model_id,
                prompt_version_id=prompt_version_id,
                tool_version_ids=tool_version_ids or [],
                skills=skills,
                params=params,
                policy=policy,
                runtime_context=runtime_context,
            )
            if not assembled.available:
                raise ResourceUnavailableError(
                    "referenced resources are not available", details=assembled.problems
                )

            latest = await AgentVersionRepository().latest_for_agent(
                session, agent_id=agent_id
            )
            if base_version_id is not None:
                base = await AgentVersionRepository().by_id(
                    session, version_id=base_version_id
                )
                if base is None or base.agent_id != agent_id:
                    raise ValidationFailedError.for_field(
                        "base_version_id", "not a version of this agent"
                    )
                if latest is None or latest.id != base.id:
                    details: dict[str, Any] = {
                        "field": "base_version_id",
                        "reason": "not the latest version",
                        "base_version_no": base.version_no,
                        "latest_version_no": latest.version_no if latest else None,
                        "latest_version_id": str(latest.id) if latest else None,
                    }
                    if latest is not None:
                        details["diff"] = diff_snapshots(base.snapshot, latest.snapshot)
                    raise ConflictError(
                        "agent has a newer version",
                        code="AGENT_VERSION_CONFLICT",
                        details=[details],
                    )

            return await self._persist_version(
                session,
                agent_id=agent_id,
                assembled=assembled,
                note=note,
                created_by=actor.actor_id,
            )

    async def assemble_snapshot(
        self,
        session,
        *,
        agent_code: str,
        model_id: uuid.UUID,
        prompt_version_id: uuid.UUID,
        tool_version_ids: builtins.list[uuid.UUID] | None = None,
        skills: builtins.list[dict[str, Any]] | None = None,
        params: dict[str, Any] | None = None,
        policy: dict[str, Any] | None = None,
        runtime_context: builtins.list[str] | None = None,
    ) -> AssembleResult:
        """解析引用并组装快照，不落库。

        保存版本与预览执行共用这一条管线：都走同一套可用性校验、参数归一化、
        策略校验与摘要计算，差异只在于调用方是否持久化。
        """
        settings = get_settings()
        normalized_policy = normalize_policy(policy, max_timeout_s=settings.sync_max_timeout_s)

        model_snapshot, problems = await self._resolve_model(
            session, model_id=model_id, params=params
        )
        prompt_snapshot, prompt_problems = await self._resolve_prompt(
            session, prompt_version_id=prompt_version_id
        )
        skill_snapshot, skill_problems = await self._resolve_skills(
            session, skills=skills or []
        )
        # 显式工具与 Skill 带入的工具走同一解析与授权校验，为每个工具记录来源
        tool_snapshot, tool_problems = await self._merge_tools(
            session,
            explicit_tool_version_ids=tool_version_ids or [],
            skills=skill_snapshot,
        )
        problems = [*problems, *prompt_problems, *skill_problems, *tool_problems]

        snapshot = build_snapshot(
            agent_code=agent_code,
            model=model_snapshot,
            prompt=prompt_snapshot,
            tools=tool_snapshot,
            policy=normalized_policy,
            runtime_context=normalize_runtime_context(runtime_context),
            skills=skill_snapshot,
        )
        return AssembleResult(
            snapshot=snapshot,
            config_hash=config_hash(snapshot),
            problems=problems,
        )

    async def _persist_version(
        self,
        session,
        *,
        agent_id: uuid.UUID,
        assembled: AssembleResult,
        note: str | None,
        created_by: uuid.UUID | None,
    ) -> AgentVersion:
        repo = AgentVersionRepository()
        version_no = await repo.next_version_no(session, agent_id=agent_id)
        try:
            async with session.begin_nested():
                version = await repo.create(
                    session,
                    agent_id=agent_id,
                    version_no=version_no,
                    snapshot_schema_version=SNAPSHOT_SCHEMA_VERSION,
                    snapshot=assembled.snapshot,
                    config_hash=assembled.config_hash,
                    note=note,
                    created_by=created_by,
                )
        except IntegrityError as exc:
            raise ConflictError("agent version conflict, retry the request") from exc

        await BindingRepository().create_many(
            session,
            bindings=bindings_for_snapshot(
                agent_version_id=version.id, snapshot=version.snapshot
            ),
        )
        return version

    # ------------------------------------------------------------------

    async def _load(self, session, *, agent_id: uuid.UUID) -> Agent:
        agent = await AgentRepository().by_id(
            session, agent_id=agent_id
        )
        if agent is None:
            raise NotFoundError("agent not found")
        return agent

    async def _resolve_model(
        self,
        session,
        *,
        model_id: uuid.UUID,
        params: dict[str, Any] | None,
    ) -> tuple[dict[str, Any], builtins.list[dict[str, Any]]]:
        model = await ModelRepository().by_id(session, model_id=model_id)
        if model is None:
            return {}, [{"field": "model_id", "resource_id": str(model_id), "reason": "not found"}]
        if model.status != ModelStatus.ACTIVE:
            return (
                {},
                [{"field": "model_id", "resource_id": str(model_id), "reason": "model is disabled"}],
            )
        # 供应商停用只拒绝新绑定与发布；已发布版本走执行层，不受此校验影响
        provider = await ProviderRepository().by_id(
            session, provider_id=model.provider_id
        )
        if provider is None:
            return (
                {},
                [
                    {
                        "field": "model_id",
                        "resource_id": str(model_id),
                        "reason": "model provider not found",
                    }
                ],
            )
        if provider.status != ProviderStatus.ACTIVE:
            return (
                {},
                [
                    {
                        "field": "model_id",
                        "resource_id": str(model_id),
                        "reason": f"model provider {provider.name} is disabled",
                    }
                ],
            )
        normalized = normalize_params(model.param_template, params)
        return (
            {
                "model_id": str(model.id),
                "code": model.code,
                "model_name": model.model_name,
                "ctx_window": model.ctx_window,
                "capabilities": model.capabilities,
                "param_template": model.param_template,
                "params": normalized,
            },
            [],
        )

    async def _resolve_prompt(
        self, session, *, prompt_version_id: uuid.UUID
    ) -> tuple[dict[str, Any], builtins.list[dict[str, Any]]]:
        version = await PromptVersionRepository().by_id(
            session, version_id=prompt_version_id
        )
        if version is None:
            return (
                {},
                [
                    {
                        "field": "prompt_version_id",
                        "resource_id": str(prompt_version_id),
                        "reason": "not found",
                    }
                ],
            )
        prompt = await PromptRepository().by_id(
            session, prompt_id=version.prompt_id
        )
        if prompt is None or prompt.status != PromptStatus.ACTIVE:
            return (
                {},
                [
                    {
                        "field": "prompt_version_id",
                        "resource_id": str(prompt_version_id),
                        "reason": "prompt is archived",
                    }
                ],
            )
        return (
            {
                "prompt_id": str(prompt.id),
                "prompt_code": prompt.code,
                "prompt_version_id": str(version.id),
                "version_no": version.version_no,
                "messages": version.messages,
                "variables": version.variables,
            },
            [],
        )

    async def _resolve_skills(
        self, session, *, skills: builtins.list[dict[str, Any]]
    ) -> tuple[builtins.list[dict[str, Any]], builtins.list[dict[str, Any]]]:
        """解析挂载的 Skill 版本：存在、启用、本租户已授权；正文与工具引用固化进快照。"""
        if not skills:
            return [], []
        if len(skills) > MAX_AGENT_SKILLS:
            raise ValidationFailedError.for_field(
                "skills", f"at most {MAX_AGENT_SKILLS} skills can be mounted on an agent"
            )
        entries: builtins.list[dict[str, Any]] = []
        problems: builtins.list[dict[str, Any]] = []
        seen_skill_ids: set[uuid.UUID] = set()
        for binding in skills:
            raw_id = binding.get("skill_version_id")
            try:
                skill_version_id = uuid.UUID(str(raw_id))
            except (TypeError, ValueError) as exc:
                raise ValidationFailedError.for_field(
                    "skills", "skill_version_id must be a uuid"
                ) from exc
            # 加载模式覆盖在装配期校验：非法值直接是请求错误
            mode = validate_load_mode(binding.get("mode"))

            version = await SkillVersionRepository().by_id(
                session, version_id=skill_version_id
            )
            if version is None:
                problems.append(
                    {
                        "field": "skills",
                        "resource_id": str(skill_version_id),
                        "reason": "skill version not found",
                    }
                )
                continue
            skill = await SkillRepository().by_id(
                session,
                skill_id=version.skill_id,
                include_deleted=True,
            )
            if skill is None:
                problems.append(
                    {
                        "field": "skills",
                        "resource_id": str(skill_version_id),
                        "reason": "skill not found",
                    }
                )
                continue
            if skill.deleted_at is not None:
                problems.append(
                    {
                        "field": "skills",
                        "resource_id": str(skill_version_id),
                        "skill_code": skill.code,
                        "reason": "skill is deleted",
                    }
                )
                continue
            if skill.status != SkillStatus.ACTIVE:
                problems.append(
                    {
                        "field": "skills",
                        "resource_id": str(skill_version_id),
                        "skill_code": skill.code,
                        "reason": "skill is disabled",
                    }
                )
                continue
            if (
                await SkillGrantRepository().get(
                    session, skill_id=skill.id
                )
                is None
            ):
                problems.append(
                    {
                        "field": "skills",
                        "resource_id": str(skill_version_id),
                        "skill_code": skill.code,
                        "reason": "skill is not granted",
                    }
                )
                continue
            if skill.id in seen_skill_ids:
                raise ValidationFailedError.for_field(
                    "skills", f"skill {skill.code} is mounted more than once"
                )
            seen_skill_ids.add(skill.id)
            entries.append(
                {
                    "skill_id": str(skill.id),
                    "skill_code": skill.code,
                    "skill_name": skill.name,
                    "skill_version_id": str(version.id),
                    "version_no": version.version_no,
                    "load_mode": mode.value,
                    "description": skill.description,
                    "body": version.body,
                    "tools": [
                        {
                            "tool_id": str(ref["tool_id"]),
                            "tool_code": str(ref.get("tool_code") or ""),
                            "tool_version_id": str(ref["tool_version_id"]),
                            "version_no": int(ref["version_no"]),
                        }
                        for ref in (version.tool_refs or [])
                    ],
                }
            )
        return entries, problems

    async def _merge_tools(
        self,
        session,
        *,
        explicit_tool_version_ids: builtins.list[uuid.UUID],
        skills: builtins.list[dict[str, Any]],
    ) -> tuple[builtins.list[dict[str, Any]], builtins.list[dict[str, Any]]]:
        """合并显式工具与 Skill 带入工具，记录来源并拒绝同工具多版本冲突。"""
        source_map: dict[str, builtins.list[str]] = {}
        order: builtins.list[str] = []

        def add_source(version_id: str, source: str) -> None:
            if version_id not in source_map:
                source_map[version_id] = []
                order.append(version_id)
            if source not in source_map[version_id]:
                source_map[version_id].append(source)

        for raw in explicit_tool_version_ids:
            add_source(str(raw), "explicit")
        for skill in skills:
            for ref in skill.get("tools") or []:
                add_source(str(ref["tool_version_id"]), f"skill:{skill['skill_code']}")

        resolved, problems = await self._resolve_tools(
            session,
            tool_version_ids=[uuid.UUID(item) for item in order],
            source_map=source_map,
        )
        try:
            _assert_no_tool_conflicts(resolved=resolved, skills=skills)
        except ValidationFailedError as exc:
            problems = [*problems, *exc.details]
        return resolved, problems

    async def _resolve_tools(
        self,
        session,
        *,
        tool_version_ids: builtins.list[uuid.UUID],
        source_map: dict[str, builtins.list[str]] | None = None,
    ) -> tuple[builtins.list[dict[str, Any]], builtins.list[dict[str, Any]]]:
        resolved: builtins.list[dict[str, Any]] = []
        problems: builtins.list[dict[str, Any]] = []
        for tool_version_id in tool_version_ids:
            sources = list((source_map or {}).get(str(tool_version_id), []))
            skill_code = next(
                (item.removeprefix("skill:") for item in sources if item.startswith("skill:")),
                None,
            )
            version = await ToolVersionRepository().by_id(
                session, version_id=tool_version_id
            )
            if version is None:
                problems.append(_tool_problem(tool_version_id, skill_code, "not found"))
                continue
            # 含墓碑一起取：已删除要给出可区分的原因，不能退化成"已停用/不存在"。
            tool = await ToolRepository().by_id(
                session,
                tool_id=version.tool_id,
                include_deleted=True,
            )
            if tool is None:
                problems.append(_tool_problem(tool_version_id, skill_code, "not found"))
                continue
            if tool.deleted_at is not None:
                problems.append(
                    _tool_problem(tool_version_id, skill_code, "tool is deleted", tool.code)
                )
                continue
            if tool.status != ToolStatus.ACTIVE:
                problems.append(
                    _tool_problem(tool_version_id, skill_code, "tool is disabled", tool.code)
                )
                continue
            if (
                await ToolGrantRepository().get(session, tool_id=tool.id)
                is None
            ):
                problems.append(
                    _tool_problem(
                        tool_version_id, skill_code, "tool is not granted", tool.code
                    )
                )
                continue
            spec = dict(version.spec or {})
            if not str(spec.get("description") or "").strip():
                # 历史版本没有版本级描述：用工具级描述补齐，使快照自解释、回放不依赖工具表
                spec["description"] = (tool.description or "").strip()
            entry: dict[str, Any] = {
                "tool_id": str(tool.id),
                "tool_code": tool.code,
                "tool_version_id": str(version.id),
                "version_no": version.version_no,
                "risk_level": version.risk_level.value,
                "spec": spec,
            }
            if source_map is not None:
                entry["sources"] = sources
            resolved.append(entry)
        return resolved, problems


def _tool_problem(
    tool_version_id: uuid.UUID,
    skill_code: str | None,
    reason: str,
    tool_code: str | None = None,
) -> dict[str, Any]:
    detail: dict[str, Any] = {
        "field": "tool_version_ids",
        "resource_id": str(tool_version_id),
        "reason": reason,
    }
    if tool_code is not None:
        detail["tool_code"] = tool_code
    if skill_code is not None:
        detail["skill_code"] = skill_code
    return detail


def _assert_no_tool_conflicts(
    *, resolved: builtins.list[dict[str, Any]], skills: builtins.list[dict[str, Any]]
) -> None:
    """同一工具出现不同版本（无论来自显式选择还是不同 Skill）即拒绝装配。

    冲突不会被静默取其一：调用方把 details 并入 problems，使装配结果不可用。
    """
    versions_by_tool: dict[str, dict[str, str]] = {}

    def note(tool_id: str, tool_version_id: str, tool_code: str) -> None:
        bucket = versions_by_tool.setdefault(tool_id, {})
        bucket.setdefault(tool_version_id, tool_code)

    for item in resolved:
        note(str(item["tool_id"]), str(item["tool_version_id"]), str(item.get("tool_code") or ""))
    for skill in skills:
        for ref in skill.get("tools") or []:
            note(
                str(ref["tool_id"]),
                str(ref["tool_version_id"]),
                str(ref.get("tool_code") or ""),
            )
    conflicts: builtins.list[dict[str, Any]] = []
    for tool_id, bucket in versions_by_tool.items():
        if len(bucket) <= 1:
            continue
        tool_code = next(iter(bucket.values()))
        conflicts.append(
            {
                "field": "tool_version_ids",
                "resource_id": tool_id,
                "tool_code": tool_code,
                "reason": (
                    f"tool {tool_code or tool_id} has conflicting versions selected: "
                    + ", ".join(sorted(bucket))
                ),
            }
        )
    if conflicts:
        raise ValidationFailedError("conflicting tool versions", details=conflicts)


agent_service = AgentService()
