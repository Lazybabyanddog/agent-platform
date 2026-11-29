"""MCP 接入点：登记、探活与批量导入。

接入点是**登记锚点**而不是执行依赖：导入产生的工具版本仍把连接配置与远端契约
固化进自己的 `spec`（design D1），执行链路完全不知道接入点的存在。因此本模块
只在登记与导入两个时刻读取接入点行。

连接字段的解析与校验全部复用工具侧入口（`normalize_auth_reference` /
`validate_mcp_endpoint`），避免「接入点登记能过、工具保存被拒」这类漂移。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.contexts.catalog.application.mcp_probe_service import mcp_probe_service
from agent_platform.contexts.catalog.application.tool_service import normalize_auth_reference
from agent_platform.contexts.catalog.domain.enums import (
    McpProbeVerdict,
    McpServerStatus,
    RiskLevel,
    ToolType,
)
from agent_platform.contexts.catalog.domain.mcp_server import validate_server_spec
from agent_platform.contexts.catalog.domain.tool import MAX_DESCRIPTION_LENGTH, validate_spec
from agent_platform.contexts.catalog.infrastructure.mcp_client import McpToolDescriptor
from agent_platform.contexts.catalog.infrastructure.repositories import (
    McpServerProbeRepository,
    McpServerRepository,
    ToolGrantRepository,
    ToolRepository,
    ToolVersionRepository,
)
from agent_platform.contexts.catalog.infrastructure.tables import McpServer, McpServerProbe
from agent_platform.shared.context import ActorContext
from agent_platform.shared.db import session_scope
from agent_platform.shared.errors import (
    ConflictError,
    NotFoundError,
    ResourceUnavailableError,
    ValidationFailedError,
)
from agent_platform.shared.hashing import config_hash

# 单批上限：超限整批拒绝，不做「截断前 N 个」的静默降级。
MAX_IMPORT_TOOLS = 50
_ERROR_SUMMARY_LIMIT = 200
_MAX_TOOL_NAME_LENGTH = 160

IMPORT_CREATED = "created"
IMPORT_SKIPPED = "skipped"
IMPORT_FAILED = "failed"


@dataclass(frozen=True, slots=True)
class McpProbeSummaryView:
    verdict: str
    created_at: datetime
    latency_ms: int
    tool_count: int


@dataclass(frozen=True, slots=True)
class McpServerView:
    id: uuid.UUID
    code: str
    name: str
    description: str | None
    transport: str
    url: str
    # 只回编码与引用标识，凭据值永不出这一层
    auth: dict[str, Any]
    headers: dict[str, Any]
    timeout_s: float
    status: McpServerStatus
    created_by: uuid.UUID | None
    created_at: datetime
    updated_at: datetime
    latest_probe: McpProbeSummaryView | None
    tool_count: int


@dataclass(frozen=True, slots=True)
class McpServerProbeView:
    verdict: McpProbeVerdict
    latency_ms: int
    tool_count: int
    error_summary: str | None
    created_at: datetime


@dataclass(frozen=True, slots=True)
class McpServerToolView:
    id: uuid.UUID
    code: str
    name: str
    remote_name: str | None
    risk_level: RiskLevel | None
    granted: bool
    latest_version_no: int | None
    latest_version_at: datetime | None
    url_drift: bool


@dataclass(frozen=True, slots=True)
class McpImportItemResult:
    remote_name: str
    code: str
    status: str
    reason: str | None = None
    tool_id: uuid.UUID | None = None


def _probe_summary(probe: McpServerProbe | None) -> McpProbeSummaryView | None:
    if probe is None:
        return None
    return McpProbeSummaryView(
        verdict=str(probe.verdict),
        created_at=probe.created_at,
        latency_ms=probe.latency_ms,
        tool_count=probe.tool_count,
    )


def _to_view(
    server: McpServer,
    *,
    latest_probe: McpServerProbe | None = None,
    tool_count: int = 0,
) -> McpServerView:
    return McpServerView(
        id=server.id,
        code=server.code,
        name=server.name,
        description=server.description,
        transport=server.transport,
        url=server.url,
        auth=dict(server.auth or {}),
        headers=dict(server.headers or {}),
        timeout_s=server.timeout_s,
        status=server.status,
        created_by=server.created_by,
        created_at=server.created_at,
        updated_at=server.updated_at,
        latest_probe=_probe_summary(latest_probe),
        tool_count=tool_count,
    )


def _endpoint_of(server: McpServer) -> dict[str, Any]:
    """接入点行上的连接字段与 MCP 工具 spec 同构，可直接交给探测用例。"""
    return {
        "transport": server.transport,
        "url": server.url,
        "auth": dict(server.auth or {"type": "none"}),
        "headers": dict(server.headers or {}),
        "timeout_s": server.timeout_s,
    }


def _truncate(text: str | None, limit: int) -> str | None:
    if text is None:
        return None
    return text if len(text) <= limit else text[:limit]


def _build_spec(
    *, endpoint: dict[str, Any], server_name: str, descriptor: McpToolDescriptor
) -> dict[str, Any]:
    """把接入点的连接字段与远端声明拼成自足的 MCP 工具契约。"""
    description = (descriptor.description or "").strip()
    if not description:
        description = f"{server_name} 提供的工具 {descriptor.name}"
    spec = {
        **endpoint,
        "tool_name": descriptor.name,
        "description": _truncate(description, MAX_DESCRIPTION_LENGTH),
        "input_schema": descriptor.input_schema,
    }
    return validate_spec(spec, ToolType.MCP)


class McpServerService:
    async def create(self, *, actor: ActorContext, payload: dict[str, Any]) -> McpServerView:
        normalized = validate_server_spec(await self._with_resolved_auth(actor, payload))
        async with session_scope(actor.tenant_id) as session:
            repo = McpServerRepository()
            if await repo.by_code(session, tenant_id=actor.tenant_id, code=normalized["code"]):
                raise ConflictError(
                    f"mcp server code {normalized['code']!r} already exists",
                    details=[{"field": "code", "reason": "already exists"}],
                )
            server = await repo.create(
                session, tenant_id=actor.tenant_id, created_by=actor.actor_id, **normalized
            )
            return _to_view(server)

    async def list(self, *, actor: ActorContext) -> list[McpServerView]:
        async with session_scope(actor.tenant_id) as session:
            servers = await McpServerRepository().list(session, tenant_id=actor.tenant_id)
            server_ids = [server.id for server in servers]
            probes = await McpServerProbeRepository().latest_by_server(
                session, tenant_id=actor.tenant_id, server_ids=server_ids
            )
            counts = await ToolRepository().count_by_mcp_server(
                session, tenant_id=actor.tenant_id, server_ids=server_ids
            )
            return [
                _to_view(
                    server,
                    latest_probe=probes.get(server.id),
                    tool_count=counts.get(server.id, 0),
                )
                for server in servers
            ]

    async def get(self, *, actor: ActorContext, server_id: uuid.UUID) -> McpServerView:
        async with session_scope(actor.tenant_id) as session:
            server = await self._require(session, actor=actor, server_id=server_id)
            latest = await McpServerProbeRepository().latest_for_server(
                session, tenant_id=actor.tenant_id, server_id=server_id
            )
            counts = await ToolRepository().count_by_mcp_server(
                session, tenant_id=actor.tenant_id, server_ids=[server.id]
            )
            return _to_view(server, latest_probe=latest, tool_count=counts.get(server.id, 0))

    async def update(
        self, *, actor: ActorContext, server_id: uuid.UUID, changes: dict[str, Any]
    ) -> McpServerView:
        """部分更新：未出现的字段保持不变，出现的字段按完整规则重新校验。"""
        async with session_scope(actor.tenant_id) as session:
            repo = McpServerRepository()
            server = await self._require(session, actor=actor, server_id=server_id)

            merged = {
                "code": changes.get("code", server.code),
                "name": changes.get("name", server.name),
                "description": changes.get("description", server.description),
                "transport": changes.get("transport", server.transport),
                "url": changes.get("url", server.url),
                "auth": changes.get("auth", server.auth),
                "headers": changes.get("headers", server.headers),
                "timeout_s": changes.get("timeout_s", server.timeout_s),
            }
            normalized = validate_server_spec(await self._with_resolved_auth(actor, merged))

            if normalized["code"] != server.code and await repo.by_code(
                session, tenant_id=actor.tenant_id, code=normalized["code"]
            ):
                raise ConflictError(
                    f"mcp server code {normalized['code']!r} already exists",
                    details=[{"field": "code", "reason": "already exists"}],
                )
            for field, value in normalized.items():
                setattr(server, field, value)
            if "status" in changes:
                server.status = changes["status"]
            await session.flush()

            latest = await McpServerProbeRepository().latest_for_server(
                session, tenant_id=actor.tenant_id, server_id=server_id
            )
            counts = await ToolRepository().count_by_mcp_server(
                session, tenant_id=actor.tenant_id, server_ids=[server.id]
            )
            return _to_view(server, latest_probe=latest, tool_count=counts.get(server.id, 0))

    async def delete(self, *, actor: ActorContext, server_id: uuid.UUID) -> None:
        """墓碑：编码立即释放，探活记录保留，已导入工具不受影响。"""
        async with session_scope(actor.tenant_id) as session:
            server = await self._require(session, actor=actor, server_id=server_id)
            await McpServerRepository().soft_delete(
                session, server=server, now=datetime.now(UTC)
            )

    async def probe(self, *, actor: ActorContext, server_id: uuid.UUID) -> McpServerProbeView:
        """连远端取清单并留一条只追加的结论；失败不改接入点状态，也不建工具。"""
        async with session_scope(actor.tenant_id) as session:
            server = await self._require(session, actor=actor, server_id=server_id)
            endpoint = _endpoint_of(server)

        # 远端调用在数据库事务之外完成：不让网络耗时占住连接
        result = await mcp_probe_service.probe(actor=actor, spec=endpoint)

        async with session_scope(actor.tenant_id) as session:
            record = await McpServerProbeRepository().append(
                session,
                tenant_id=actor.tenant_id,
                server_id=server_id,
                verdict=result.verdict,
                latency_ms=result.latency_ms,
                tool_count=len(result.tools),
                error_summary=_truncate(result.error_summary, _ERROR_SUMMARY_LIMIT),
                created_by=actor.actor_id,
            )
            return McpServerProbeView(
                verdict=record.verdict,
                latency_ms=record.latency_ms,
                tool_count=record.tool_count,
                error_summary=record.error_summary,
                created_at=record.created_at,
            )

    # ------------------------------------------------------------ 批量导入

    async def import_tools(
        self,
        *,
        actor: ActorContext,
        server_id: uuid.UUID,
        tools: list[dict[str, str]],
        risk_level: RiskLevel,
    ) -> list[McpImportItemResult]:
        """按接入点批量创建工具与首版本。

        远端清单由服务端现取，不采信客户端回传的 Schema（design D4）：
        请求体只声明「要哪个远端工具、落成什么 code」。
        """
        if len(tools) > MAX_IMPORT_TOOLS:
            raise ValidationFailedError.for_field(
                "tools", f"at most {MAX_IMPORT_TOOLS} tools per import"
            )

        async with session_scope(actor.tenant_id) as session:
            server = await self._require(session, actor=actor, server_id=server_id)
            endpoint = _endpoint_of(server)
            server_name = server.name

        result = await mcp_probe_service.probe(actor=actor, spec=endpoint)
        if result.verdict != McpProbeVerdict.OK:
            raise ResourceUnavailableError(
                f"mcp server probe failed before import: {result.verdict}",
                code="MCP_SERVER_PROBE_FAILED",
                details=(
                    [{"field": "verdict", "reason": result.error_summary}]
                    if result.error_summary
                    else []
                ),
            )

        remote = {descriptor.name: descriptor for descriptor in result.tools}

        async with session_scope(actor.tenant_id) as session:
            existing = await ToolRepository().existing_codes(
                session, tenant_id=actor.tenant_id, codes=[item["code"] for item in tools]
            )

            # 先按请求顺序定下每条的去向，再逐条落库，结果与提交顺序一致。
            outcome: dict[int, McpImportItemResult] = {}
            planned: list[tuple[int, dict[str, str]]] = []
            seen_codes: set[str] = set()

            for index, item in enumerate(tools):
                remote_name, code = item["remote_name"], item["code"]
                if remote_name not in remote:
                    outcome[index] = McpImportItemResult(
                        remote_name=remote_name,
                        code=code,
                        status=IMPORT_FAILED,
                        reason="remote server no longer declares this tool",
                    )
                elif code in seen_codes:
                    outcome[index] = McpImportItemResult(
                        remote_name=remote_name,
                        code=code,
                        status=IMPORT_FAILED,
                        reason="duplicate code in this request",
                    )
                elif code in existing:
                    outcome[index] = McpImportItemResult(
                        remote_name=remote_name,
                        code=code,
                        status=IMPORT_SKIPPED,
                        reason="tool code already exists",
                    )
                else:
                    seen_codes.add(code)
                    planned.append((index, item))

            repo = ToolRepository()
            version_repo = ToolVersionRepository()
            for index, entry in planned:
                descriptor = remote[entry["remote_name"]]
                try:
                    spec = _build_spec(
                        endpoint=endpoint, server_name=server_name, descriptor=descriptor
                    )
                except ValidationFailedError as exc:
                    detail = exc.details[0] if exc.details else {}
                    outcome[index] = McpImportItemResult(
                        remote_name=entry["remote_name"],
                        code=entry["code"],
                        status=IMPORT_FAILED,
                        reason=str(detail.get("reason") or exc.message),
                    )
                    continue

                try:
                    async with session.begin_nested():
                        tool = await repo.create(
                            session,
                            tenant_id=actor.tenant_id,
                            code=entry["code"],
                            name=_truncate(descriptor.name, _MAX_TOOL_NAME_LENGTH)
                            or entry["code"],
                            description=descriptor.description or None,
                            type=ToolType.MCP,
                            mcp_server_id=server_id,
                        )
                        await version_repo.create(
                            session,
                            tenant_id=actor.tenant_id,
                            tool_id=tool.id,
                            version_no=1,
                            spec=spec,
                            risk_level=risk_level,
                            config_hash=config_hash(
                                {"spec": spec, "risk_level": risk_level.value}
                            ),
                        )
                except IntegrityError:
                    # 并发下的编码冲突：只让这一条失败，不影响同批其他条目
                    outcome[index] = McpImportItemResult(
                        remote_name=entry["remote_name"],
                        code=entry["code"],
                        status=IMPORT_FAILED,
                        reason="tool code already exists",
                    )
                    continue

                outcome[index] = McpImportItemResult(
                    remote_name=entry["remote_name"],
                    code=entry["code"],
                    status=IMPORT_CREATED,
                    tool_id=tool.id,
                )

        return [outcome[index] for index in range(len(tools))]

    # ------------------------------------------------------------ 关联工具

    async def tools(self, *, actor: ActorContext, server_id: uuid.UUID) -> list[McpServerToolView]:
        """接入点详情：列出由它导入的工具，并标出地址漂移（只提示，不改版本）。"""
        async with session_scope(actor.tenant_id) as session:
            server = await self._require(session, actor=actor, server_id=server_id)
            tools = await ToolRepository().list_by_mcp_server(
                session, tenant_id=actor.tenant_id, server_id=server_id
            )
            versions = await ToolVersionRepository().latest_for_tools(
                session, tool_ids=[tool.id for tool in tools]
            )
            grants = await ToolGrantRepository().list(session, tenant_id=actor.tenant_id)
            granted_ids = {grant.tool_id for grant in grants}

            views: list[McpServerToolView] = []
            for tool in tools:
                version = versions.get(tool.id)
                spec = version.spec if version is not None else {}
                views.append(
                    McpServerToolView(
                        id=tool.id,
                        code=tool.code,
                        name=tool.name,
                        remote_name=spec.get("tool_name"),
                        risk_level=version.risk_level if version is not None else None,
                        granted=tool.id in granted_ids,
                        latest_version_no=version.version_no if version is not None else None,
                        latest_version_at=version.created_at if version is not None else None,
                        url_drift=bool(version is not None and spec.get("url") != server.url),
                    )
                )
            return views

    # ------------------------------------------------------------ 内部

    async def _with_resolved_auth(
        self, actor: ActorContext, payload: dict[str, Any]
    ) -> dict[str, Any]:
        """把凭据编码解析成内部引用，与工具保存走同一条归一化路径。"""
        auth = payload.get("auth") or {"type": "none"}
        if (auth.get("type") or "none") == "none":
            return payload
        return await normalize_auth_reference(
            tenant_id=actor.tenant_id, spec=payload, field="auth.secret_code"
        )

    async def _require(
        self, session: AsyncSession, *, actor: ActorContext, server_id: uuid.UUID
    ) -> McpServer:
        server = await McpServerRepository().by_id(
            session, tenant_id=actor.tenant_id, server_id=server_id
        )
        if server is None:
            raise NotFoundError("mcp server not found")
        return server


mcp_server_service = McpServerService()

__all__ = [
    "MAX_IMPORT_TOOLS",
    "McpImportItemResult",
    "McpProbeSummaryView",
    "McpServerProbeView",
    "McpServerService",
    "McpServerToolView",
    "McpServerView",
    "mcp_server_service",
]
