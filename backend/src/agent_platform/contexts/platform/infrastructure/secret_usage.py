"""凭据引用反查。

只读取 catalog 的表，不调用 catalog 的应用服务：反查是凭据视角的运维查询，
复用工具仓储会把两个上下文的职责搅在一起。catalog 的表定义不依赖 platform，
因此这里的表级引用不构成循环。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.contexts.catalog.infrastructure.tables import (
    ModelProvider,
    Tool,
    ToolVersion,
)
from agent_platform.contexts.platform.domain.enums import SecretCategory


@dataclass(frozen=True, slots=True)
class ProviderUsage:
    id: uuid.UUID
    name: str


@dataclass(frozen=True, slots=True)
class ToolVersionUsage:
    tool_id: uuid.UUID
    tool_code: str
    tool_name: str
    version_no: int
    is_latest: bool


@dataclass(frozen=True, slots=True)
class SecretUsage:
    providers: list[ProviderUsage]
    tool_versions: list[ToolVersionUsage]

    @property
    def total(self) -> int:
        return len(self.providers) + len(self.tool_versions)

    def conflicts_with(self, category: SecretCategory | None) -> list[dict[str, str]]:
        """改分类前的影响面检查：返回到目标分类不兼容的引用方。

        未分类（None）不设限，因此永远没有冲突。
        """
        if category is None:
            return []
        conflicts: list[dict[str, str]] = []
        if category != SecretCategory.LLM:
            conflicts.extend(
                {"type": "model_provider", "id": str(item.id), "name": item.name}
                for item in self.providers
            )
        if category != SecretCategory.MCP:
            conflicts.extend(
                {
                    "type": "tool_version",
                    "id": str(item.tool_id),
                    "name": item.tool_code,
                    "version_no": str(item.version_no),
                }
                for item in self.tool_versions
            )
        return conflicts


async def collect(
    session: AsyncSession, *, tenant_id: uuid.UUID, secret_id: uuid.UUID
) -> SecretUsage:
    provider_rows = (
        await session.execute(
            select(ModelProvider.id, ModelProvider.name)
            .where(
                or_(
                    ModelProvider.tenant_id == tenant_id,
                    ModelProvider.tenant_id.is_(None),
                ),
                ModelProvider.secret_ref_id == secret_id,
            )
            .order_by(ModelProvider.name)
        )
    ).all()

    version_rows = (
        await session.execute(
            select(ToolVersion.tool_id, Tool.code, Tool.name, ToolVersion.version_no)
            .join(Tool, Tool.id == ToolVersion.tool_id)
            .where(
                ToolVersion.tenant_id == tenant_id,
                ToolVersion.spec["auth"]["secret_ref_id"].astext == str(secret_id),
            )
            .order_by(Tool.code, ToolVersion.version_no)
        )
    ).all()

    latest: dict[uuid.UUID, int] = {}
    for tool_id, _code, _name, version_no in version_rows:
        latest[tool_id] = max(latest.get(tool_id, 0), version_no)

    return SecretUsage(
        providers=[ProviderUsage(id=row[0], name=row[1]) for row in provider_rows],
        tool_versions=[
            ToolVersionUsage(
                tool_id=tool_id,
                tool_code=code,
                tool_name=name,
                version_no=version_no,
                is_latest=latest.get(tool_id) == version_no,
            )
            for tool_id, code, name, version_no in version_rows
        ],
    )
