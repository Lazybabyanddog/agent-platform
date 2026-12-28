from __future__ import annotations

import builtins
import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.contexts.catalog.infrastructure.tables import (
    McpServer,
    McpServerProbe,
    Model,
    ModelProbe,
    ModelProvider,
    Prompt,
    PromptVersion,
    Skill,
    SkillGrant,
    SkillVersion,
    Tool,
    ToolGrant,
    ToolVersion,
)


class ProviderRepository:
    async def by_id(
        self, session: AsyncSession, *, provider_id: uuid.UUID
    ) -> ModelProvider | None:
        return await session.scalar(select(ModelProvider).where(ModelProvider.id == provider_id))

    async def list(
        self, session: AsyncSession
    ) -> builtins.list[ModelProvider]:
        stmt = select(ModelProvider)
        return list(await session.scalars(stmt.order_by(ModelProvider.name)))

    async def create(
        self, session: AsyncSession, **values: Any
    ) -> ModelProvider:
        provider = ModelProvider(**values)
        session.add(provider)
        await session.flush()
        return provider


class ModelRepository:
    async def by_id(
        self, session: AsyncSession, *, model_id: uuid.UUID
    ) -> Model | None:
        return await session.scalar(
            select(Model).where(Model.id == model_id)
        )

    async def by_code(
        self, session: AsyncSession, *, code: str
    ) -> Model | None:
        return await session.scalar(
            select(Model).where(Model.code == code)
        )

    async def list(self, session: AsyncSession) -> builtins.list[Model]:
        return list(
            await session.scalars(
                select(Model).order_by(Model.code)
            )
        )

    async def create(self, session: AsyncSession, **values: Any) -> Model:
        model = Model(**values)
        session.add(model)
        await session.flush()
        return model


class ProbeRepository:
    """探测历史：供应商级与模型级共用一张表，按 model_id 是否为空区分。"""

    async def create(
        self, session: AsyncSession, **values: Any
    ) -> ModelProbe:
        probe = ModelProbe(**values)
        session.add(probe)
        await session.flush()
        return probe

    async def latest_by_provider(
        self,
        session: AsyncSession,
        *,
        provider_ids: builtins.list[uuid.UUID],
    ) -> dict[uuid.UUID, ModelProbe]:
        """供应商级探测的最新一条（model_id 为空）。"""
        if not provider_ids:
            return {}
        rows = await session.scalars(
            select(ModelProbe)
            .where(
                ModelProbe.provider_id.in_(provider_ids),
                ModelProbe.model_id.is_(None),
            )
            .order_by(ModelProbe.created_at.desc())
        )
        latest: dict[uuid.UUID, ModelProbe] = {}
        for row in rows:
            latest.setdefault(row.provider_id, row)
        return latest

    async def latest_for_model(
        self, session: AsyncSession, *, model_id: uuid.UUID
    ) -> ModelProbe | None:
        return await session.scalar(
            select(ModelProbe)
            .where(ModelProbe.model_id == model_id)
            .order_by(ModelProbe.created_at.desc())
            .limit(1)
        )

    async def list_for_provider(
        self,
        session: AsyncSession,
        *,
        provider_id: uuid.UUID,
        limit: int = 20,
    ) -> builtins.list[ModelProbe]:
        return list(
            await session.scalars(
                select(ModelProbe)
                .where(ModelProbe.provider_id == provider_id)
                .order_by(ModelProbe.created_at.desc())
                .limit(limit)
            )
        )

    async def list_for_model(
        self,
        session: AsyncSession,
        *,
        model_id: uuid.UUID,
        limit: int = 20,
    ) -> builtins.list[ModelProbe]:
        return list(
            await session.scalars(
                select(ModelProbe)
                .where(ModelProbe.model_id == model_id)
                .order_by(ModelProbe.created_at.desc())
                .limit(limit)
            )
        )


class PromptRepository:
    async def by_id(
        self, session: AsyncSession, *, prompt_id: uuid.UUID
    ) -> Prompt | None:
        return await session.scalar(
            select(Prompt).where(Prompt.id == prompt_id)
        )

    async def by_code(
        self, session: AsyncSession, *, code: str
    ) -> Prompt | None:
        return await session.scalar(
            select(Prompt).where(Prompt.code == code)
        )

    async def list(self, session: AsyncSession) -> builtins.list[Prompt]:
        return list(
            await session.scalars(
                select(Prompt).order_by(Prompt.code)
            )
        )

    async def create(self, session: AsyncSession, **values: Any) -> Prompt:
        prompt = Prompt(**values)
        session.add(prompt)
        await session.flush()
        return prompt

    async def count_agent_version_references(
        self, session: AsyncSession, *, prompt_id: uuid.UUID
    ) -> int:
        """引用关系记在 agent 上下文的绑定表里，这里只读计数。

        函数内导入，避免 catalog 与 agent 在模块加载期互相牵连。
        已软删除的 Agent 不算占用：它的版本不会再被执行，否则删掉的 Agent 会永久
        阻塞 Prompt 删除。
        """
        from agent_platform.contexts.agent.domain.enums import BindingResourceType
        from agent_platform.contexts.agent.infrastructure.tables import (
            Agent,
            AgentVersion,
            AgentVersionBinding,
        )

        total = await session.scalar(
            select(func.count())
            .select_from(AgentVersionBinding)
            .join(AgentVersion, AgentVersion.id == AgentVersionBinding.agent_version_id)
            .join(Agent, Agent.id == AgentVersion.agent_id)
            .where(
                AgentVersionBinding.resource_type == BindingResourceType.PROMPT_VERSION,
                AgentVersionBinding.resource_id == prompt_id,
                Agent.deleted_at.is_(None),
            )
        )
        return int(total or 0)

    async def delete(self, session: AsyncSession, *, prompt: Prompt) -> None:
        """删除 Prompt 行；版本由外键级联清除。"""
        await session.delete(prompt)


class PromptVersionRepository:
    async def by_id(
        self, session: AsyncSession, *, version_id: uuid.UUID
    ) -> PromptVersion | None:
        return await session.scalar(
            select(PromptVersion).where(
                PromptVersion.id == version_id
            )
        )

    async def by_no(
        self, session: AsyncSession, *, prompt_id: uuid.UUID, version_no: int
    ) -> PromptVersion | None:
        return await session.scalar(
            select(PromptVersion).where(
                PromptVersion.prompt_id == prompt_id, PromptVersion.version_no == version_no
            )
        )

    async def list_for_prompt(
        self, session: AsyncSession, *, prompt_id: uuid.UUID
    ) -> builtins.list[PromptVersion]:
        return list(
            await session.scalars(
                select(PromptVersion)
                .where(PromptVersion.prompt_id == prompt_id)
                .order_by(PromptVersion.version_no.desc())
            )
        )

    async def latest(self, session: AsyncSession, *, prompt_id: uuid.UUID) -> PromptVersion | None:
        return await session.scalar(
            select(PromptVersion)
            .where(PromptVersion.prompt_id == prompt_id)
            .order_by(PromptVersion.version_no.desc())
            .limit(1)
        )

    async def next_version_no(self, session: AsyncSession, *, prompt_id: uuid.UUID) -> int:
        current = await session.scalar(
            select(func.max(PromptVersion.version_no)).where(PromptVersion.prompt_id == prompt_id)
        )
        return int(current or 0) + 1

    async def create(
        self, session: AsyncSession, **values: Any
    ) -> PromptVersion:
        version = PromptVersion(**values)
        session.add(version)
        await session.flush()
        return version


class McpServerRepository:
    """接入点登记行。未删除（`deleted_at is null`）是默认可见范围。"""

    async def by_id(
        self,
        session: AsyncSession,
        *,
        server_id: uuid.UUID,
        include_deleted: bool = False,
    ) -> McpServer | None:
        conditions = [McpServer.id == server_id]
        if not include_deleted:
            conditions.append(McpServer.deleted_at.is_(None))
        return await session.scalar(select(McpServer).where(*conditions))

    async def by_code(
        self, session: AsyncSession, *, code: str
    ) -> McpServer | None:
        return await session.scalar(
            select(McpServer).where(
                McpServer.code == code,
                McpServer.deleted_at.is_(None),
            )
        )

    async def list(self, session: AsyncSession) -> builtins.list[McpServer]:
        return list(
            await session.scalars(
                select(McpServer)
                .where(McpServer.deleted_at.is_(None))
                .order_by(McpServer.code)
            )
        )

    async def create(
        self, session: AsyncSession, **values: Any
    ) -> McpServer:
        server = McpServer(**values)
        session.add(server)
        await session.flush()
        return server

    async def soft_delete(self, session: AsyncSession, *, server: McpServer, now: Any) -> None:
        """墓碑：只写 deleted_at，不删行、不改 status，探活记录继续可查。"""
        server.deleted_at = now
        await session.flush()

    async def set_status(self, session: AsyncSession, *, server: McpServer, status: Any) -> McpServer:
        server.status = status
        await session.flush()
        return server


class McpServerProbeRepository:
    """探活历史：只追加；列表与详情取最近一条。"""

    async def append(
        self, session: AsyncSession, **values: Any
    ) -> McpServerProbe:
        probe = McpServerProbe(**values)
        session.add(probe)
        await session.flush()
        return probe

    async def latest_by_server(
        self, session: AsyncSession, *, server_ids: builtins.list[uuid.UUID]
    ) -> dict[uuid.UUID, McpServerProbe]:
        """批量取每个接入点的最近一条结论，一次查询完成。"""
        if not server_ids:
            return {}
        rows = await session.scalars(
            select(McpServerProbe)
            .where(
                McpServerProbe.server_id.in_(server_ids),
            )
            .order_by(McpServerProbe.created_at.desc())
        )
        latest: dict[uuid.UUID, McpServerProbe] = {}
        for row in rows:
            latest.setdefault(row.server_id, row)
        return latest

    async def latest_for_server(
        self, session: AsyncSession, *, server_id: uuid.UUID
    ) -> McpServerProbe | None:
        return await session.scalar(
            select(McpServerProbe)
            .where(
                McpServerProbe.server_id == server_id
            )
            .order_by(McpServerProbe.created_at.desc())
            .limit(1)
        )

    async def list_for_server(
        self,
        session: AsyncSession,
        *,
        server_id: uuid.UUID,
        limit: int = 20,
    ) -> builtins.list[McpServerProbe]:
        return list(
            await session.scalars(
                select(McpServerProbe)
                .where(
                    McpServerProbe.server_id == server_id
                )
                .order_by(McpServerProbe.created_at.desc())
                .limit(limit)
            )
        )


class ToolRepository:
    """未删除（`deleted_at is null`）是默认可见范围，读取路径一律按它过滤。

    发布复检与 Agent 版本解析需要区分「已删除」与「已停用/不存在」，
    因此 `by_id` 显式提供 `include_deleted=True`；其余调用方不得绕过默认过滤。
    """

    async def by_id(
        self,
        session: AsyncSession,
        *,
        tool_id: uuid.UUID,
        include_deleted: bool = False,
    ) -> Tool | None:
        conditions = [Tool.id == tool_id]
        if not include_deleted:
            conditions.append(Tool.deleted_at.is_(None))
        return await session.scalar(select(Tool).where(*conditions))

    async def by_code(
        self, session: AsyncSession, *, code: str
    ) -> Tool | None:
        return await session.scalar(
            select(Tool).where(
                Tool.code == code,
                Tool.deleted_at.is_(None),
            )
        )

    async def list(self, session: AsyncSession) -> builtins.list[Tool]:
        return list(
            await session.scalars(
                select(Tool)
                .where(Tool.deleted_at.is_(None))
                .order_by(Tool.code)
            )
        )

    async def create(self, session: AsyncSession, **values: Any) -> Tool:
        tool = Tool(**values)
        session.add(tool)
        await session.flush()
        return tool

    async def existing_codes(
        self, session: AsyncSession, *, codes: builtins.list[str]
    ) -> set[str]:
        """导入前的幂等判定：一次查出本租户已占用的编码集合。"""
        if not codes:
            return set()
        rows = await session.scalars(
            select(Tool.code).where(
                Tool.code.in_(codes),
                Tool.deleted_at.is_(None),
            )
        )
        return set(rows)

    async def list_by_mcp_server(
        self, session: AsyncSession, *, server_id: uuid.UUID
    ) -> builtins.list[Tool]:
        return list(
            await session.scalars(
                select(Tool)
                .where(
                    Tool.mcp_server_id == server_id,
                    Tool.deleted_at.is_(None),
                )
                .order_by(Tool.code)
            )
        )

    async def count_by_mcp_server(
        self, session: AsyncSession, *, server_ids: builtins.list[uuid.UUID]
    ) -> dict[uuid.UUID, int]:
        """每个接入点的关联工具数；一次分组查询，避免逐接入点计数。"""
        if not server_ids:
            return {}
        rows = await session.execute(
            select(Tool.mcp_server_id, func.count())
            .where(
                Tool.mcp_server_id.in_(server_ids),
                Tool.deleted_at.is_(None),
            )
            .group_by(Tool.mcp_server_id)
        )
        return {
            server_id: int(total)
            for server_id, total in rows
            if server_id is not None
        }


class ToolVersionRepository:
    async def by_id(
        self, session: AsyncSession, *, version_id: uuid.UUID
    ) -> ToolVersion | None:
        return await session.scalar(
            select(ToolVersion).where(
                ToolVersion.id == version_id
            )
        )

    async def by_no(
        self, session: AsyncSession, *, tool_id: uuid.UUID, version_no: int
    ) -> ToolVersion | None:
        return await session.scalar(
            select(ToolVersion).where(
                ToolVersion.tool_id == tool_id, ToolVersion.version_no == version_no
            )
        )

    async def latest(self, session: AsyncSession, *, tool_id: uuid.UUID) -> ToolVersion | None:
        return await session.scalar(
            select(ToolVersion)
            .where(ToolVersion.tool_id == tool_id)
            .order_by(ToolVersion.version_no.desc())
            .limit(1)
        )

    async def latest_for_tools(
        self, session: AsyncSession, *, tool_ids: builtins.list[uuid.UUID]
    ) -> dict[uuid.UUID, ToolVersion]:
        """批量取每个工具的最高版本；一次查询完成，避免逐工具 N+1。"""
        if not tool_ids:
            return {}
        stmt = (
            select(ToolVersion)
            .where(ToolVersion.tool_id.in_(tool_ids))
            .order_by(ToolVersion.tool_id, ToolVersion.version_no.desc())
            .distinct(ToolVersion.tool_id)
        )
        versions = await session.scalars(stmt)
        return {version.tool_id: version for version in versions}

    async def list_for_tool(
        self, session: AsyncSession, *, tool_id: uuid.UUID
    ) -> builtins.list[ToolVersion]:
        return list(
            await session.scalars(
                select(ToolVersion)
                .where(ToolVersion.tool_id == tool_id)
                .order_by(ToolVersion.version_no.desc())
            )
        )

    async def next_version_no(self, session: AsyncSession, *, tool_id: uuid.UUID) -> int:
        current = await session.scalar(
            select(func.max(ToolVersion.version_no)).where(ToolVersion.tool_id == tool_id)
        )
        return int(current or 0) + 1

    async def create(
        self, session: AsyncSession, **values: Any
    ) -> ToolVersion:
        version = ToolVersion(**values)
        session.add(version)
        await session.flush()
        return version


class ToolGrantRepository:
    async def get(
        self, session: AsyncSession, *, tool_id: uuid.UUID
    ) -> ToolGrant | None:
        return await session.scalar(
            select(ToolGrant).where(ToolGrant.tool_id == tool_id)
        )

    async def list(
        self, session: AsyncSession
    ) -> builtins.list[ToolGrant]:
        return list(
            await session.scalars(
                select(ToolGrant).order_by(ToolGrant.created_at)
            )
        )

    async def create(
        self, session: AsyncSession, *, tool_id: uuid.UUID, granted_by: uuid.UUID | None
    ) -> ToolGrant:
        grant = ToolGrant(tool_id=tool_id, granted_by=granted_by)
        session.add(grant)
        await session.flush()
        return grant

    async def delete(self, session: AsyncSession, *, tool_id: uuid.UUID) -> int:
        grant = await self.get(session, tool_id=tool_id)
        if grant is None:
            return 0
        await session.delete(grant)
        return 1


class SkillRepository:
    """未删除（`deleted_at is null`）是默认可见范围；发布复检可显式包含墓碑。"""

    async def by_id(
        self,
        session: AsyncSession,
        *,
        skill_id: uuid.UUID,
        include_deleted: bool = False,
    ) -> Skill | None:
        conditions = [Skill.id == skill_id]
        if not include_deleted:
            conditions.append(Skill.deleted_at.is_(None))
        return await session.scalar(select(Skill).where(*conditions))

    async def by_code(
        self, session: AsyncSession, *, code: str
    ) -> Skill | None:
        return await session.scalar(
            select(Skill).where(
                Skill.code == code,
                Skill.deleted_at.is_(None),
            )
        )

    async def list_skills(self, session: AsyncSession) -> builtins.list[Skill]:
        return list(
            await session.scalars(
                select(Skill)
                .where(Skill.deleted_at.is_(None))
                .order_by(Skill.code)
            )
        )

    async def create(self, session: AsyncSession, **values: Any) -> Skill:
        skill = Skill(**values)
        session.add(skill)
        await session.flush()
        return skill

    async def count_agent_version_references(
        self, session: AsyncSession, *, skill_id: uuid.UUID
    ) -> int:
        """引用关系记在 agent 上下文的绑定表里，这里只读计数。"""
        from agent_platform.contexts.agent.domain.enums import BindingResourceType
        from agent_platform.contexts.agent.infrastructure.tables import (
            Agent,
            AgentVersion,
            AgentVersionBinding,
        )

        total = await session.scalar(
            select(func.count(func.distinct(AgentVersionBinding.agent_version_id)))
            .select_from(AgentVersionBinding)
            .join(AgentVersion, AgentVersion.id == AgentVersionBinding.agent_version_id)
            .join(Agent, Agent.id == AgentVersion.agent_id)
            .where(
                AgentVersionBinding.resource_type == BindingResourceType.SKILL_VERSION,
                AgentVersionBinding.resource_id == skill_id,
                Agent.deleted_at.is_(None),
            )
        )
        return int(total or 0)

    async def list_references(
        self,
        session: AsyncSession,
        *,
        skill_id: uuid.UUID,
        version_id: uuid.UUID | None = None,
    ) -> builtins.list[dict[str, Any]]:
        """引用该 Skill（或指定版本）的 Agent 版本，及其处于发布状态的环境。"""
        from agent_platform.contexts.agent.domain.enums import BindingResourceType
        from agent_platform.contexts.agent.infrastructure.tables import (
            Agent,
            AgentRelease,
            AgentReleasePointer,
            AgentVersion,
            AgentVersionBinding,
        )

        conditions = [
            AgentVersionBinding.resource_type == BindingResourceType.SKILL_VERSION,
            AgentVersionBinding.resource_id == skill_id,
            Agent.deleted_at.is_(None),
        ]
        if version_id is not None:
            conditions.append(AgentVersionBinding.resource_version_id == version_id)
        rows = (
            await session.execute(
                select(
                    AgentVersionBinding.agent_version_id,
                    AgentVersionBinding.resource_version_id,
                    Agent.id,
                    Agent.code,
                    Agent.name,
                    AgentVersion.version_no,
                )
                .select_from(AgentVersionBinding)
                .join(AgentVersion, AgentVersion.id == AgentVersionBinding.agent_version_id)
                .join(Agent, Agent.id == AgentVersion.agent_id)
                .where(*conditions)
                .order_by(Agent.code, AgentVersion.version_no)
            )
        ).all()
        if not rows:
            return []
        version_ids = {row[0] for row in rows}
        pointer_rows = (
            await session.execute(
                select(
                    AgentRelease.agent_id,
                    AgentRelease.agent_version_id,
                    AgentReleasePointer.env,
                )
                .select_from(AgentReleasePointer)
                .join(AgentRelease, AgentRelease.id == AgentReleasePointer.release_id)
                .where(
                    AgentRelease.agent_version_id.in_(version_ids),
                )
            )
        ).all()
        environments: dict[uuid.UUID, builtins.list[str]] = {}
        for _agent_id, agent_version_id, env in pointer_rows:
            label = env.value if hasattr(env, "value") else str(env)
            bucket = environments.setdefault(agent_version_id, [])
            if label not in bucket:
                bucket.append(label)
        items: builtins.list[dict[str, Any]] = []
        for (
            agent_version_id,
            skill_version_id,
            agent_id,
            agent_code,
            agent_name,
            agent_version_no,
        ) in rows:
            items.append(
                {
                    "skill_version_id": skill_version_id,
                    "agent_id": agent_id,
                    "agent_code": agent_code,
                    "agent_name": agent_name,
                    "agent_version_id": agent_version_id,
                    "agent_version_no": agent_version_no,
                    "environments": sorted(environments.get(agent_version_id, [])),
                }
            )
        return items


class SkillVersionRepository:
    async def by_id(
        self, session: AsyncSession, *, version_id: uuid.UUID
    ) -> SkillVersion | None:
        return await session.scalar(
            select(SkillVersion).where(
                SkillVersion.id == version_id
            )
        )

    async def list_for_skill(
        self, session: AsyncSession, *, skill_id: uuid.UUID
    ) -> builtins.list[SkillVersion]:
        return list(
            await session.scalars(
                select(SkillVersion)
                .where(SkillVersion.skill_id == skill_id)
                .order_by(SkillVersion.version_no.desc())
            )
        )

    async def latest(self, session: AsyncSession, *, skill_id: uuid.UUID) -> SkillVersion | None:
        return await session.scalar(
            select(SkillVersion)
            .where(SkillVersion.skill_id == skill_id)
            .order_by(SkillVersion.version_no.desc())
            .limit(1)
        )

    async def latest_for_skills(
        self, session: AsyncSession, *, skill_ids: builtins.list[uuid.UUID]
    ) -> dict[uuid.UUID, SkillVersion]:
        if not skill_ids:
            return {}
        stmt = (
            select(SkillVersion)
            .where(SkillVersion.skill_id.in_(skill_ids))
            .order_by(SkillVersion.skill_id, SkillVersion.version_no.desc())
            .distinct(SkillVersion.skill_id)
        )
        versions = await session.scalars(stmt)
        return {version.skill_id: version for version in versions}

    async def next_version_no(self, session: AsyncSession, *, skill_id: uuid.UUID) -> int:
        current = await session.scalar(
            select(func.max(SkillVersion.version_no)).where(SkillVersion.skill_id == skill_id)
        )
        return int(current or 0) + 1

    async def create(
        self, session: AsyncSession, **values: Any
    ) -> SkillVersion:
        version = SkillVersion(**values)
        session.add(version)
        await session.flush()
        return version


class SkillGrantRepository:
    async def get(
        self, session: AsyncSession, *, skill_id: uuid.UUID
    ) -> SkillGrant | None:
        return await session.scalar(
            select(SkillGrant).where(
                SkillGrant.skill_id == skill_id
            )
        )

    async def list_grants(
        self, session: AsyncSession
    ) -> builtins.list[SkillGrant]:
        return list(
            await session.scalars(
                select(SkillGrant)
                .order_by(SkillGrant.created_at)
            )
        )

    async def create(
        self,
        session: AsyncSession,
        *,
        skill_id: uuid.UUID,
        granted_by: uuid.UUID | None,
    ) -> SkillGrant:
        grant = SkillGrant(skill_id=skill_id, granted_by=granted_by)
        session.add(grant)
        await session.flush()
        return grant

    async def delete(self, session: AsyncSession, *, skill_id: uuid.UUID) -> int:
        grant = await self.get(session, skill_id=skill_id)
        if grant is None:
            return 0
        await session.delete(grant)
        return 1
