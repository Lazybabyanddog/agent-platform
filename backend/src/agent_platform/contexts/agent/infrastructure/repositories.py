from __future__ import annotations

import builtins
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, exists, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.contexts.agent.domain.enums import (
    AgentStatus,
    AgentType,
    Environment,
    ListingSubjectType,
)
from agent_platform.contexts.agent.infrastructure.tables import (
    Agent,
    AgentListing,
    AgentListingAccess,
    AgentRelease,
    AgentReleasePointer,
    AgentVersion,
    AgentVersionBinding,
)
from agent_platform.contexts.platform.infrastructure.tables import UserAccount, UserRole


class AgentRepository:
    """未删除（`deleted_at is null`）是默认可见范围，读取路径一律按它过滤。

    需要触达已删除行的地方（如调用门禁要区分"不存在"与"已删除"）显式使用
    `by_id_including_deleted`，避免"软删除"被某个分支悄悄绕过。
    """

    async def by_id(
        self, session: AsyncSession, *, agent_id: uuid.UUID
    ) -> Agent | None:
        return await session.scalar(
            select(Agent).where(
                Agent.id == agent_id,
                Agent.deleted_at.is_(None),
            )
        )

    async def by_id_including_deleted(
        self, session: AsyncSession, *, agent_id: uuid.UUID
    ) -> Agent | None:
        return await session.scalar(
            select(Agent).where(Agent.id == agent_id)
        )

    async def by_code(
        self, session: AsyncSession, *, code: str
    ) -> Agent | None:
        return await session.scalar(
            select(Agent).where(
                Agent.code == code,
                Agent.deleted_at.is_(None),
            )
        )

    async def list(self, session: AsyncSession) -> builtins.list[Agent]:
        return list(
            await session.scalars(
                select(Agent)
                .where(Agent.deleted_at.is_(None))
                .order_by(Agent.code)
            )
        )

    @staticmethod
    def _filters(
        *,
        status: AgentStatus | None,
        agent_type: AgentType | None,
        tag: str | None,
        q: str | None,
        listed: bool | None = None,
    ) -> builtins.list[Any]:
        conditions: builtins.list[Any] = [Agent.deleted_at.is_(None)]
        if status is not None:
            conditions.append(Agent.status == status)
        if agent_type is not None:
            conditions.append(Agent.type == agent_type)
        if tag:
            conditions.append(Agent.tags.contains([tag]))
        if q:
            pattern = f"%{q.strip()}%"
            conditions.append(or_(Agent.code.ilike(pattern), Agent.name.ilike(pattern)))
        if listed is not None:
            listing_exists = exists(
                select(AgentListing.agent_id).where(
                    AgentListing.agent_id == Agent.id,
                    AgentListing.listed.is_(listed),
                )
            )
            conditions.append(listing_exists)
        return conditions

    async def list_page(
        self,
        session: AsyncSession,
        *,
        status: AgentStatus | None = None,
        agent_type: AgentType | None = None,
        tag: str | None = None,
        q: str | None = None,
        listed: bool | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> builtins.list[Agent]:
        statement = (
            select(Agent)
            .where(
                *self._filters(
                    status=status, agent_type=agent_type, tag=tag, q=q, listed=listed
                )
            )
            .order_by(Agent.updated_at.desc(), Agent.id.desc())
            .limit(limit)
            .offset(offset)
        )
        return list(await session.scalars(statement))

    async def count_page(
        self,
        session: AsyncSession,
        *,
        status: AgentStatus | None = None,
        agent_type: AgentType | None = None,
        tag: str | None = None,
        q: str | None = None,
        listed: bool | None = None,
    ) -> int:
        statement = select(func.count()).select_from(Agent).where(
            *self._filters(
                status=status, agent_type=agent_type, tag=tag, q=q, listed=listed
            )
        )
        return int(await session.scalar(statement) or 0)

    async def create(self, session: AsyncSession, **values: Any) -> Agent:
        agent = Agent(**values)
        session.add(agent)
        await session.flush()
        return agent


class AgentVersionRepository:
    async def by_id(
        self, session: AsyncSession, *, version_id: uuid.UUID
    ) -> AgentVersion | None:
        return await session.scalar(
            select(AgentVersion).where(
                AgentVersion.id == version_id
            )
        )

    async def list_for_agent(
        self, session: AsyncSession, *, agent_id: uuid.UUID
    ) -> builtins.list[AgentVersion]:
        return list(
            await session.scalars(
                select(AgentVersion)
                .where(AgentVersion.agent_id == agent_id)
                .order_by(AgentVersion.version_no.desc())
            )
        )

    async def latest_for_agent(
        self, session: AsyncSession, *, agent_id: uuid.UUID
    ) -> AgentVersion | None:
        return await session.scalar(
            select(AgentVersion)
            .where(AgentVersion.agent_id == agent_id)
            .order_by(AgentVersion.version_no.desc())
            .limit(1)
        )

    async def count_for_agent(self, session: AsyncSession, *, agent_id: uuid.UUID) -> int:
        return int(
            await session.scalar(
                select(func.count()).select_from(AgentVersion).where(
                    AgentVersion.agent_id == agent_id
                )
            )
            or 0
        )

    async def next_version_no(self, session: AsyncSession, *, agent_id: uuid.UUID) -> int:
        current = await session.scalar(
            select(func.max(AgentVersion.version_no)).where(AgentVersion.agent_id == agent_id)
        )
        return int(current or 0) + 1

    async def create(
        self, session: AsyncSession, **values: Any
    ) -> AgentVersion:
        version = AgentVersion(**values)
        session.add(version)
        await session.flush()
        return version


class BindingRepository:
    async def create_many(
        self, session: AsyncSession, *, bindings: builtins.list[dict[str, Any]]
    ) -> None:
        for binding in bindings:
            session.add(AgentVersionBinding(**binding))
        await session.flush()

    async def list_for_version(
        self, session: AsyncSession, *, agent_version_id: uuid.UUID
    ) -> builtins.list[AgentVersionBinding]:
        return list(
            await session.scalars(
                select(AgentVersionBinding).where(
                    AgentVersionBinding.agent_version_id == agent_version_id
                )
            )
        )


class ReleaseRepository:
    async def by_id(
        self, session: AsyncSession, *, release_id: uuid.UUID
    ) -> AgentRelease | None:
        return await session.scalar(
            select(AgentRelease).where(
                AgentRelease.id == release_id
            )
        )

    async def list_for_agent(
        self,
        session: AsyncSession,
        *,
        agent_id: uuid.UUID,
        env: Environment | None = None,
    ) -> builtins.list[AgentRelease]:
        stmt = select(AgentRelease).where(
            AgentRelease.agent_id == agent_id
        )
        if env is not None:
            stmt = stmt.where(AgentRelease.env == env)
        stmt = stmt.order_by(AgentRelease.released_at.desc())
        return list(await session.scalars(stmt))

    async def list_with_version(
        self,
        session: AsyncSession,
        *,
        agent_id: uuid.UUID,
        env: Environment | None = None,
    ) -> builtins.list[tuple[AgentRelease, AgentVersion]]:
        stmt = (
            select(AgentRelease, AgentVersion)
            .join(AgentVersion, AgentVersion.id == AgentRelease.agent_version_id)
            .where(AgentRelease.agent_id == agent_id)
        )
        if env is not None:
            stmt = stmt.where(AgentRelease.env == env)
        stmt = stmt.order_by(AgentRelease.released_at.desc())
        rows = await session.execute(stmt)
        return [(release, version) for release, version in rows.all()]

    async def count_for_agent(
        self, session: AsyncSession, *, agent_id: uuid.UUID
    ) -> int:
        return int(
            await session.scalar(
                select(func.count())
                .select_from(AgentRelease)
                .where(AgentRelease.agent_id == agent_id)
            )
            or 0
        )

    async def find(
        self,
        session: AsyncSession,
        *,
        agent_id: uuid.UUID,
        env: Environment,
        agent_version_id: uuid.UUID,
    ) -> AgentRelease | None:
        return await session.scalar(
            select(AgentRelease).where(
                AgentRelease.agent_id == agent_id,
                AgentRelease.env == env,
                AgentRelease.agent_version_id == agent_version_id,
            )
        )

    async def create(
        self, session: AsyncSession, **values: Any
    ) -> AgentRelease:
        release = AgentRelease(**values)
        session.add(release)
        await session.flush()
        return release


class PointerRepository:
    async def get(
        self,
        session: AsyncSession,
        *,
        agent_id: uuid.UUID,
        env: Environment,
    ) -> AgentReleasePointer | None:
        return await session.scalar(
            select(AgentReleasePointer).where(
                AgentReleasePointer.agent_id == agent_id,
                AgentReleasePointer.env == env,
            )
        )

    async def get_with_release(
        self,
        session: AsyncSession,
        *,
        agent_id: uuid.UUID,
        env: Environment,
    ) -> tuple[AgentReleasePointer, AgentRelease, AgentVersion] | None:
        stmt = (
            select(AgentReleasePointer, AgentRelease, AgentVersion)
            .join(AgentRelease, AgentRelease.id == AgentReleasePointer.release_id)
            .join(AgentVersion, AgentVersion.id == AgentRelease.agent_version_id)
            .where(
                AgentReleasePointer.agent_id == agent_id,
                AgentReleasePointer.env == env,
            )
        )
        row = (await session.execute(stmt)).first()
        return (row[0], row[1], row[2]) if row else None

    async def list_with_release(
        self,
        session: AsyncSession,
        *,
        agent_ids: builtins.list[uuid.UUID],
    ) -> builtins.list[tuple[AgentReleasePointer, AgentRelease, AgentVersion]]:
        """批量取指针与版本，列表页固定两次查询而非逐行加载。"""
        if not agent_ids:
            return []
        stmt = (
            select(AgentReleasePointer, AgentRelease, AgentVersion)
            .join(AgentRelease, AgentRelease.id == AgentReleasePointer.release_id)
            .join(AgentVersion, AgentVersion.id == AgentRelease.agent_version_id)
            .where(
                AgentReleasePointer.agent_id.in_(agent_ids),
            )
        )
        rows = (await session.execute(stmt)).all()
        return [(row[0], row[1], row[2]) for row in rows]

    async def upsert(
        self,
        session: AsyncSession,
        *,
        agent_id: uuid.UUID,
        env: Environment,
        release_id: uuid.UUID,
    ) -> None:
        now = datetime.now(UTC)
        statement = insert(AgentReleasePointer).values(
            agent_id=agent_id,
            env=env,
            release_id=release_id,
            created_at=now,
            updated_at=now,
        )
        statement = statement.on_conflict_do_update(
            index_elements=[
                AgentReleasePointer.agent_id,
                AgentReleasePointer.env,
            ],
            set_={"release_id": release_id, "updated_at": now},
        )
        await session.execute(statement)


def _subject_hits(matches: builtins.list[Any]) -> builtins.list[Any]:
    """每个命中主体一个 EXISTS，避免 OR 内多列引用触发的隐式关联。"""
    return [
        exists(
            select(AgentListingAccess.listing_agent_id).where(
                AgentListingAccess.listing_agent_id == AgentListing.agent_id,
                match,
            ).correlate_except(AgentListingAccess)
        )
        for match in matches
    ]



class ListingRepository:
    """广场上架状态与可见范围。

    广场查询把「未删除 + 已上架 + PROD 指针存在 + 可见范围命中」压进同一条
    数据库语句，避免前端拉全量再筛导致分页与权限失真。
    """

    async def get(
        self, session: AsyncSession, *, agent_id: uuid.UUID
    ) -> AgentListing | None:
        return await session.get(AgentListing, agent_id)

    async def get_map(
        self, session: AsyncSession, *, agent_ids: builtins.list[uuid.UUID]
    ) -> dict[uuid.UUID, AgentListing]:
        if not agent_ids:
            return {}
        rows = await session.scalars(
            select(AgentListing).where(AgentListing.agent_id.in_(agent_ids))
        )
        return {row.agent_id: row for row in rows}

    async def save(
        self,
        session: AsyncSession,
        *,
        agent_id: uuid.UUID,
        listed: bool,
        listed_at: datetime | None,
        listed_by: uuid.UUID | None,
        updated_at: datetime,
    ) -> AgentListing:
        listing = await session.get(AgentListing, agent_id)
        if listing is None:
            listing = AgentListing(
                agent_id=agent_id,
                listed=listed,
                listed_at=listed_at,
                listed_by=listed_by,
                updated_at=updated_at,
            )
            session.add(listing)
        else:
            listing.listed = listed
            listing.listed_at = listed_at
            listing.listed_by = listed_by
            listing.updated_at = updated_at
        await session.flush()
        return listing

    async def list_access(
        self, session: AsyncSession, *, agent_id: uuid.UUID
    ) -> builtins.list[AgentListingAccess]:
        rows = await session.scalars(
            select(AgentListingAccess)
            .where(AgentListingAccess.listing_agent_id == agent_id)
            .order_by(AgentListingAccess.subject_type, AgentListingAccess.subject_id)
        )
        return list(rows)

    async def replace_access(
        self,
        session: AsyncSession,
        *,
        agent_id: uuid.UUID,
        subjects: builtins.list[tuple[ListingSubjectType, uuid.UUID]],
    ) -> builtins.list[AgentListingAccess]:
        await session.execute(
            delete(AgentListingAccess).where(
                AgentListingAccess.listing_agent_id == agent_id
            )
        )
        for subject_type, subject_id in dict.fromkeys(subjects):
            session.add(
                AgentListingAccess(
                    listing_agent_id=agent_id,
                    subject_type=subject_type,
                    subject_id=subject_id,
                )
            )
        await session.flush()
        return await self.list_access(session, agent_id=agent_id)

    @staticmethod
    def _plaza_filters(
        *,
        actor_id: uuid.UUID | None,
        department_id: uuid.UUID | None,
        role_ids: builtins.list[uuid.UUID],
    ) -> builtins.list[Any]:
        prod_pointer = exists(
            select(AgentReleasePointer.agent_id).where(
                AgentReleasePointer.agent_id == Agent.id,
                AgentReleasePointer.env == Environment.PROD,
            )
        ).correlate_except(AgentReleasePointer)
        any_access = exists(
            select(AgentListingAccess.listing_agent_id).where(
                AgentListingAccess.listing_agent_id == AgentListing.agent_id
            ).correlate_except(AgentListingAccess)
        )
        matches: builtins.list[Any] = []
        if actor_id is not None:
            matches.append(
                (AgentListingAccess.subject_type == ListingSubjectType.USER)
                & (AgentListingAccess.subject_id == actor_id)
            )
        if department_id is not None:
            matches.append(
                (AgentListingAccess.subject_type == ListingSubjectType.DEPARTMENT)
                & (AgentListingAccess.subject_id == department_id)
            )
        if role_ids:
            matches.append(
                (AgentListingAccess.subject_type == ListingSubjectType.ROLE)
                & (AgentListingAccess.subject_id.in_(role_ids))
            )
        scope = (
            or_(~any_access, *_subject_hits(matches)) if matches else ~any_access
        )
        return [
            Agent.deleted_at.is_(None),
            Agent.status.not_in([AgentStatus.INACTIVE, AgentStatus.ARCHIVED]),
            AgentListing.listed.is_(True),
            prod_pointer,
            scope,
        ]

    async def plaza_page(
        self,
        session: AsyncSession,
        *,
        actor_type: str,
        actor_id: uuid.UUID,
        limit: int,
        offset: int,
    ) -> builtins.list[tuple[Agent, AgentListing, AgentRelease, AgentVersion, str | None]]:
        """一页广场卡片：Agent、上架记录、PROD 当前生效发布与版本、所属人名称。"""
        subject_id: uuid.UUID | None = actor_id if actor_type == "USER" else None
        department_id: uuid.UUID | None = None
        role_ids: builtins.list[uuid.UUID] = []
        if subject_id is not None:
            department_id = await session.scalar(
                select(UserAccount.department_id).where(UserAccount.id == subject_id)
            )
            role_ids = list(
                await session.scalars(
                    select(UserRole.role_id).where(UserRole.user_id == subject_id)
                )
            )
        statement = (
            select(Agent, AgentListing, AgentRelease, AgentVersion, UserAccount.display_name)
            .join(AgentListing, AgentListing.agent_id == Agent.id)
            .join(
                AgentReleasePointer,
                (AgentReleasePointer.agent_id == Agent.id)
                & (AgentReleasePointer.env == Environment.PROD),
            )
            .join(AgentRelease, AgentRelease.id == AgentReleasePointer.release_id)
            .join(AgentVersion, AgentVersion.id == AgentRelease.agent_version_id)
            .outerjoin(UserAccount, UserAccount.id == Agent.owner_id)
            .where(
                *self._plaza_filters(
                    actor_id=subject_id, department_id=department_id, role_ids=role_ids
                )
            )
            .order_by(
                AgentListing.listed_at.desc().nullslast(),
                Agent.updated_at.desc(),
                Agent.id.desc(),
            )
            .limit(limit)
            .offset(offset)
        )
        rows = await session.execute(statement)
        return [
            (agent, listing, release, version, owner_name)
            for agent, listing, release, version, owner_name in rows.all()
        ]

    async def plaza_count(
        self,
        session: AsyncSession,
        *,
        actor_type: str,
        actor_id: uuid.UUID,
    ) -> int:
        subject_id: uuid.UUID | None = actor_id if actor_type == "USER" else None
        department_id: uuid.UUID | None = None
        role_ids: builtins.list[uuid.UUID] = []
        if subject_id is not None:
            department_id = await session.scalar(
                select(UserAccount.department_id).where(UserAccount.id == subject_id)
            )
            role_ids = list(
                await session.scalars(
                    select(UserRole.role_id).where(UserRole.user_id == subject_id)
                )
            )
        statement = (
            select(func.count())
            .select_from(Agent)
            .join(AgentListing, AgentListing.agent_id == Agent.id)
            .join(
                AgentReleasePointer,
                (AgentReleasePointer.agent_id == Agent.id)
                & (AgentReleasePointer.env == Environment.PROD),
            )
            .where(
                *self._plaza_filters(
                    actor_id=subject_id, department_id=department_id, role_ids=role_ids
                )
            )
        )
        return int(await session.scalar(statement) or 0)
