"""catalog 上下文的 HTTP 接口。"""

from __future__ import annotations

import uuid
from dataclasses import asdict
from typing import Any

from fastapi import APIRouter, Query, status

from agent_platform.contexts.catalog.api.schemas import (
    McpImportItemResponse,
    McpImportToolsRequest,
    McpProbeRequest,
    McpProbeResponse,
    McpProbeToolResponse,
    McpServerCreateRequest,
    McpServerProbeResponse,
    McpServerResponse,
    McpServerToolResponse,
    McpServerUpdateRequest,
    ModelCreateRequest,
    ModelResponse,
    ModelStatusRequest,
    ModelUpdateRequest,
    ParamsValidateRequest,
    ParamsValidateResponse,
    ProbeRecordResponse,
    ProbeResponse,
    ProbeSummary,
    PromptCreateRequest,
    PromptDiffResponse,
    PromptRenderRequest,
    PromptRenderResponse,
    PromptResponse,
    PromptVersionCreateRequest,
    PromptVersionResponse,
    ProviderCreateRequest,
    ProviderResponse,
    ProviderUpdateRequest,
    SkillCreateRequest,
    SkillGrantResponse,
    SkillPreviewResponse,
    SkillReferencesResponse,
    SkillResponse,
    SkillStatusRequest,
    SkillVersionCreateRequest,
    SkillVersionDiffResponse,
    SkillVersionResponse,
    ToolCreateRequest,
    ToolExecuteRequest,
    ToolExecuteResponse,
    ToolGrantResponse,
    ToolResponse,
    ToolStatusRequest,
    ToolVersionCreateRequest,
    ToolVersionResponse,
)
from agent_platform.contexts.catalog.application.mcp_probe_service import mcp_probe_service
from agent_platform.contexts.catalog.application.mcp_server_service import mcp_server_service
from agent_platform.contexts.catalog.application.model_service import ProbeResult, model_service
from agent_platform.contexts.catalog.application.prompt_service import prompt_service
from agent_platform.contexts.catalog.application.skill_service import skill_service
from agent_platform.contexts.catalog.application.tool_service import tool_service
from agent_platform.contexts.catalog.domain.params import normalize_params
from agent_platform.contexts.catalog.infrastructure.tables import ModelProbe, ModelProvider
from agent_platform.contexts.platform.api.dependencies import CurrentActor
from agent_platform.contexts.platform.application.authorization_service import AuthorizationService
from agent_platform.contexts.platform.domain.permissions import Permission
from agent_platform.shared.errors import ValidationFailedError

router = APIRouter()
authorization = AuthorizationService()

PROVIDER_IMPACT_NOTICE = (
    "Base URL 与凭据引用在调用时活取：该变更对引用此供应商的全部已发布 Agent 版本立即生效"
)

_MODEL_IMMUTABLE_FIELDS = ("code", "provider_id")


def _provider_response(
    provider: ModelProvider,
    latest_probe: ModelProbe | None = None,
    *,
    impact_notice: str | None = None,
    secret_code: str | None = None,
) -> ProviderResponse:
    response = ProviderResponse.model_validate(provider)
    response.secret_code = secret_code
    if latest_probe is not None:
        response.latest_probe = ProbeSummary(
            verdict=str(latest_probe.verdict),
            created_at=latest_probe.created_at,
            observed_model_name=latest_probe.observed_model_name,
        )
    response.impact_notice = impact_notice
    return response


def _reject_immutable_model_fields(payload: ModelUpdateRequest) -> None:
    for field in _MODEL_IMMUTABLE_FIELDS:
        if field in payload.model_fields_set:
            reason = (
                "is immutable: agent versions reference the code; create a new model instead"
                if field == "code"
                else (
                    "is immutable: changing the provider would swap the upstream of "
                    "released versions; create a new model instead"
                )
            )
            raise ValidationFailedError.for_field(field, reason)


# ------------------------------------------------------------------ 供应商


@router.post(
    "/model-providers",
    response_model=ProviderResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["models"],
)
async def create_provider(payload: ProviderCreateRequest, actor: CurrentActor) -> ProviderResponse:
    await authorization.require_permission(actor, Permission.MODEL_MANAGE)
    provider = await model_service.create_provider(
        actor=actor,
        name=payload.name,
        base_url=payload.base_url,
        adapter=payload.adapter,
        secret_ref_id=payload.secret_id,
        secret_code=payload.secret_code,
        region=payload.region,
    )
    codes = await model_service.provider_secret_codes(actor=actor, providers=[provider])
    secret_code = (
        codes.get(provider.secret_ref_id) if provider.secret_ref_id is not None else None
    )
    return _provider_response(provider, secret_code=secret_code)


@router.get("/model-providers", response_model=list[ProviderResponse], tags=["models"])
async def list_providers(actor: CurrentActor) -> list[ProviderResponse]:
    await authorization.require_permission(actor, Permission.MODEL_READ)
    providers = await model_service.list_providers(actor=actor)
    probes = await model_service.latest_provider_probes(actor=actor)
    codes = await model_service.provider_secret_codes(actor=actor, providers=providers)
    return [
        _provider_response(
            provider,
            probes.get(provider.id),
            secret_code=codes.get(provider.secret_ref_id) if provider.secret_ref_id is not None else None,
        )
        for provider in providers
    ]


@router.patch(
    "/model-providers/{provider_id}", response_model=ProviderResponse, tags=["models"]
)
async def update_provider(
    provider_id: uuid.UUID, payload: ProviderUpdateRequest, actor: CurrentActor
) -> ProviderResponse:
    await authorization.require_permission(actor, Permission.MODEL_MANAGE)
    changes = payload.model_dump(exclude_unset=True, exclude_none=True)
    secret_id = changes.pop("secret_id", None)
    if secret_id is not None:
        changes["secret_ref_id"] = secret_id
    provider = await model_service.update_provider(
        actor=actor, provider_id=provider_id, changes=changes
    )
    probes = await model_service.latest_provider_probes(actor=actor)
    codes = await model_service.provider_secret_codes(actor=actor, providers=[provider])
    impact = (
        PROVIDER_IMPACT_NOTICE
        if {"base_url", "secret_ref_id"} & set(changes)
        else None
    )
    return _provider_response(
        provider,
        probes.get(provider.id),
        impact_notice=impact,
        secret_code=codes.get(provider.secret_ref_id) if provider.secret_ref_id is not None else None,
    )


# ------------------------------------------------------------------ 模型


@router.post(
    "/models", response_model=ModelResponse, status_code=status.HTTP_201_CREATED, tags=["models"]
)
async def create_model(payload: ModelCreateRequest, actor: CurrentActor) -> ModelResponse:
    await authorization.require_permission(actor, Permission.MODEL_MANAGE)
    model = await model_service.create_model(actor=actor, **payload.model_dump())
    return ModelResponse.model_validate(model)


@router.get("/models", response_model=list[ModelResponse], tags=["models"])
async def list_models(actor: CurrentActor) -> list[ModelResponse]:
    await authorization.require_permission(actor, Permission.MODEL_READ)
    models = await model_service.list_models(actor=actor)
    return [ModelResponse.model_validate(m) for m in models]


@router.get("/models/{model_id}", response_model=ModelResponse, tags=["models"])
async def get_model(model_id: uuid.UUID, actor: CurrentActor) -> ModelResponse:
    await authorization.require_permission(actor, Permission.MODEL_READ)
    return ModelResponse.model_validate(await model_service.get_model(actor=actor, model_id=model_id))


@router.patch("/models/{model_id}", response_model=ModelResponse, tags=["models"])
async def update_model(
    model_id: uuid.UUID, payload: ModelUpdateRequest, actor: CurrentActor
) -> ModelResponse:
    await authorization.require_permission(actor, Permission.MODEL_MANAGE)
    _reject_immutable_model_fields(payload)
    changes = payload.model_dump(
        exclude_unset=True, exclude_none=True, exclude={"code", "provider_id"}
    )
    model = await model_service.update_model(actor=actor, model_id=model_id, changes=changes)
    return ModelResponse.model_validate(model)


@router.patch("/models/{model_id}/status", response_model=ModelResponse, tags=["models"])
async def set_model_status(
    model_id: uuid.UUID, payload: ModelStatusRequest, actor: CurrentActor
) -> ModelResponse:
    await authorization.require_permission(actor, Permission.MODEL_MANAGE)
    model = await model_service.set_status(actor=actor, model_id=model_id, status=payload.status)
    return ModelResponse.model_validate(model)


@router.post("/models/{model_id}/validate-params", response_model=ParamsValidateResponse, tags=["models"])
async def validate_model_params(
    model_id: uuid.UUID, payload: ParamsValidateRequest, actor: CurrentActor
) -> ParamsValidateResponse:
    await authorization.require_permission(actor, Permission.MODEL_READ)
    model = await model_service.get_model(actor=actor, model_id=model_id)
    return ParamsValidateResponse(params=normalize_params(model.param_template, payload.params))


def _probe_response(result: ProbeResult) -> ProbeResponse:
    assert result.probe_id is not None and result.created_at is not None
    return ProbeResponse(
        ok=result.ok,
        verdict=result.verdict,
        status_code=result.status_code,
        latency_ms=result.latency_ms,
        model_count=result.model_count,
        error_code=result.error_code,
        observed_models=result.observed_models,
        observed_model_name=result.observed_model_name,
        probe_id=result.probe_id,
        created_at=result.created_at,
    )


@router.post("/models/{model_id}/probe", response_model=ProbeResponse, tags=["models"])
async def probe_model(model_id: uuid.UUID, actor: CurrentActor) -> ProbeResponse:
    await authorization.require_permission(actor, Permission.MODEL_MANAGE)
    return _probe_response(await model_service.probe(actor=actor, model_id=model_id))


@router.get(
    "/models/{model_id}/probes", response_model=list[ProbeRecordResponse], tags=["models"]
)
async def list_model_probes(
    model_id: uuid.UUID, actor: CurrentActor, limit: int = Query(default=20, ge=1, le=100)
) -> list[ProbeRecordResponse]:
    await authorization.require_permission(actor, Permission.MODEL_READ)
    records = await model_service.model_probes(actor=actor, model_id=model_id, limit=limit)
    return [ProbeRecordResponse.model_validate(record) for record in records]


@router.post(
    "/model-providers/{provider_id}/probe", response_model=ProbeResponse, tags=["models"]
)
async def probe_provider(provider_id: uuid.UUID, actor: CurrentActor) -> ProbeResponse:
    await authorization.require_permission(actor, Permission.MODEL_MANAGE)
    return _probe_response(
        await model_service.probe_provider(actor=actor, provider_id=provider_id)
    )


@router.get(
    "/model-providers/{provider_id}/probes",
    response_model=list[ProbeRecordResponse],
    tags=["models"],
)
async def list_provider_probes(
    provider_id: uuid.UUID,
    actor: CurrentActor,
    limit: int = Query(default=20, ge=1, le=100),
) -> list[ProbeRecordResponse]:
    await authorization.require_permission(actor, Permission.MODEL_READ)
    records = await model_service.provider_probes(
        actor=actor, provider_id=provider_id, limit=limit
    )
    return [ProbeRecordResponse.model_validate(record) for record in records]


# ------------------------------------------------------------------ Prompt


@router.post(
    "/prompts", response_model=PromptResponse, status_code=status.HTTP_201_CREATED, tags=["prompts"]
)
async def create_prompt(payload: PromptCreateRequest, actor: CurrentActor) -> PromptResponse:
    await authorization.require_permission(actor, Permission.PROMPT_MANAGE)
    prompt, _version = await prompt_service.create(
        actor=actor,
        code=payload.code,
        name=payload.name,
        description=payload.description,
        messages=payload.messages,
        variables=payload.variables,
        note=payload.note,
    )
    return PromptResponse.model_validate(prompt)


@router.get("/prompts", response_model=list[PromptResponse], tags=["prompts"])
async def list_prompts(actor: CurrentActor) -> list[PromptResponse]:
    await authorization.require_permission(actor, Permission.PROMPT_READ)
    prompts = await prompt_service.list(actor=actor)
    return [PromptResponse.model_validate(p) for p in prompts]


@router.get("/prompts/{prompt_id}", response_model=PromptResponse, tags=["prompts"])
async def get_prompt(prompt_id: uuid.UUID, actor: CurrentActor) -> PromptResponse:
    await authorization.require_permission(actor, Permission.PROMPT_READ)
    return PromptResponse.model_validate(await prompt_service.get(actor=actor, prompt_id=prompt_id))


@router.delete(
    "/prompts/{prompt_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    tags=["prompts"],
    description=(
        "删除 Prompt 及其全部版本，编码随之释放；"
        "仍被 Agent 版本引用时返回 409 `PROMPT_IN_USE`，需先解除引用。"
    ),
)
async def delete_prompt(prompt_id: uuid.UUID, actor: CurrentActor) -> None:
    await authorization.require_permission(actor, Permission.PROMPT_MANAGE)
    await prompt_service.delete(actor=actor, prompt_id=prompt_id)


@router.post(
    "/prompts/{prompt_id}/versions",
    response_model=PromptVersionResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["prompts"],
)
async def add_prompt_version(
    prompt_id: uuid.UUID, payload: PromptVersionCreateRequest, actor: CurrentActor
) -> PromptVersionResponse:
    await authorization.require_permission(actor, Permission.PROMPT_MANAGE)
    version = await prompt_service.add_version(
        actor=actor,
        prompt_id=prompt_id,
        messages=payload.messages,
        variables=payload.variables,
        note=payload.note,
    )
    return PromptVersionResponse.model_validate(version)


@router.get(
    "/prompts/{prompt_id}/versions",
    response_model=list[PromptVersionResponse],
    tags=["prompts"],
)
async def list_prompt_versions(prompt_id: uuid.UUID, actor: CurrentActor) -> list[PromptVersionResponse]:
    await authorization.require_permission(actor, Permission.PROMPT_READ)
    versions = await prompt_service.list_versions(actor=actor, prompt_id=prompt_id)
    return [PromptVersionResponse.model_validate(v) for v in versions]


@router.get("/prompt-versions/diff", response_model=PromptDiffResponse, tags=["prompts"])
async def diff_prompt_versions(
    base: uuid.UUID, target: uuid.UUID, actor: CurrentActor
) -> PromptDiffResponse:
    await authorization.require_permission(actor, Permission.PROMPT_READ)
    diff = await prompt_service.diff(actor=actor, base_version_id=base, target_version_id=target)
    return PromptDiffResponse(
        base_version_no=diff.base_version_no,
        target_version_no=diff.target_version_no,
        identical=diff.identical,
        message_changes=diff.message_changes,
        variables_added=diff.variables_added,
        variables_removed=diff.variables_removed,
        variables_changed=diff.variables_changed,
    )


@router.get(
    "/prompt-versions/{version_id}", response_model=PromptVersionResponse, tags=["prompts"]
)
async def get_prompt_version(version_id: uuid.UUID, actor: CurrentActor) -> PromptVersionResponse:
    await authorization.require_permission(actor, Permission.PROMPT_READ)
    version = await prompt_service.get_version(actor=actor, version_id=version_id)
    return PromptVersionResponse.model_validate(version)


@router.post(
    "/prompt-versions/{version_id}/render", response_model=PromptRenderResponse, tags=["prompts"]
)
async def render_prompt_version(
    version_id: uuid.UUID, payload: PromptRenderRequest, actor: CurrentActor
) -> PromptRenderResponse:
    await authorization.require_permission(actor, Permission.PROMPT_READ)
    messages = await prompt_service.preview(
        actor=actor, version_id=version_id, values=payload.values
    )
    return PromptRenderResponse(messages=messages)


# ------------------------------------------------------------------ MCP 接入点


def _server_response(view: Any) -> McpServerResponse:
    return McpServerResponse(**asdict(view))


@router.post(
    "/mcp-servers",
    response_model=McpServerResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["tools"],
)
async def create_mcp_server(
    payload: McpServerCreateRequest, actor: CurrentActor
) -> McpServerResponse:
    """登记一个 MCP 接入点：传输方式、地址、鉴权与超时。

    这是登记锚点，不是执行依赖：已导入的工具版本仍持有自己的连接配置。
    """
    await authorization.require_permission(actor, Permission.TOOL_MANAGE)
    view = await mcp_server_service.create(actor=actor, payload=payload.model_dump())
    return _server_response(view)


@router.get("/mcp-servers", response_model=list[McpServerResponse], tags=["tools"])
async def list_mcp_servers(actor: CurrentActor) -> list[McpServerResponse]:
    await authorization.require_permission(actor, Permission.TOOL_READ)
    views = await mcp_server_service.list(actor=actor)
    return [_server_response(view) for view in views]


@router.get("/mcp-servers/{server_id}", response_model=McpServerResponse, tags=["tools"])
async def get_mcp_server(server_id: uuid.UUID, actor: CurrentActor) -> McpServerResponse:
    await authorization.require_permission(actor, Permission.TOOL_READ)
    return _server_response(await mcp_server_service.get(actor=actor, server_id=server_id))


@router.patch("/mcp-servers/{server_id}", response_model=McpServerResponse, tags=["tools"])
async def update_mcp_server(
    server_id: uuid.UUID, payload: McpServerUpdateRequest, actor: CurrentActor
) -> McpServerResponse:
    """改地址不会改动已导入工具的版本；漂移在关联工具里以提示呈现。"""
    await authorization.require_permission(actor, Permission.TOOL_MANAGE)
    changes = payload.model_dump(exclude_unset=True)
    view = await mcp_server_service.update(
        actor=actor, server_id=server_id, changes=changes
    )
    return _server_response(view)


@router.delete(
    "/mcp-servers/{server_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    tags=["tools"],
    description=(
        "删除接入点：标记墓碑后立即从列表与详情消失，`code` 随之释放；"
        "探活记录保留，已导入的工具与其版本不受影响（来源关联置空）。"
    ),
)
async def delete_mcp_server(server_id: uuid.UUID, actor: CurrentActor) -> None:
    await authorization.require_permission(actor, Permission.TOOL_MANAGE)
    await mcp_server_service.delete(actor=actor, server_id=server_id)


@router.post(
    "/mcp-servers/{server_id}/probe",
    response_model=McpServerProbeResponse,
    tags=["tools"],
)
async def probe_mcp_server(server_id: uuid.UUID, actor: CurrentActor) -> McpServerProbeResponse:
    """对接入点探活：连远端取清单并留一条只追加的结论。

    不建工具、不出版本、不写调用记录；失败也不改接入点状态。
    """
    await authorization.require_permission(actor, Permission.TOOL_MANAGE)
    result = await mcp_server_service.probe(actor=actor, server_id=server_id)
    return McpServerProbeResponse(
        verdict=result.verdict,
        latency_ms=result.latency_ms,
        tool_count=result.tool_count,
        error_summary=result.error_summary,
        created_at=result.created_at,
    )


@router.post(
    "/mcp-servers/{server_id}/import-tools",
    response_model=list[McpImportItemResponse],
    status_code=status.HTTP_201_CREATED,
    tags=["tools"],
    description=(
        "从接入点批量创建工具与首版本：服务端向远端重新取清单，不采信请求体里的 Schema；"
        "单批上限 50，超限整批拒绝；逐条返回 created / skipped / failed 与原因。"
    ),
)
async def import_mcp_server_tools(
    server_id: uuid.UUID, payload: McpImportToolsRequest, actor: CurrentActor
) -> list[McpImportItemResponse]:
    await authorization.require_permission(actor, Permission.TOOL_MANAGE)
    results = await mcp_server_service.import_tools(
        actor=actor,
        server_id=server_id,
        tools=[item.model_dump() for item in payload.tools],
        risk_level=payload.risk_level,
    )
    return [McpImportItemResponse(**asdict(item)) for item in results]


@router.get(
    "/mcp-servers/{server_id}/tools",
    response_model=list[McpServerToolResponse],
    tags=["tools"],
)
async def list_mcp_server_tools(
    server_id: uuid.UUID, actor: CurrentActor
) -> list[McpServerToolResponse]:
    """由该接入点导入的工具；`url_drift` 表示最新版本地址已与接入点不一致。"""
    await authorization.require_permission(actor, Permission.TOOL_READ)
    views = await mcp_server_service.tools(actor=actor, server_id=server_id)
    return [McpServerToolResponse(**asdict(view)) for view in views]


# ------------------------------------------------------------------ 工具


@router.post(
    "/tools", response_model=ToolResponse, status_code=status.HTTP_201_CREATED, tags=["tools"]
)
async def create_tool(payload: ToolCreateRequest, actor: CurrentActor) -> ToolResponse:
    await authorization.require_permission(actor, Permission.TOOL_MANAGE)
    tool, _version = await tool_service.create(
        actor=actor,
        code=payload.code,
        name=payload.name,
        description=payload.description,
        type=payload.type,
        spec=payload.spec,
        risk_level=payload.risk_level,
    )
    return ToolResponse.model_validate(tool)


@router.get("/tools", response_model=list[ToolResponse], tags=["tools"])
async def list_tools(actor: CurrentActor) -> list[ToolResponse]:
    await authorization.require_permission(actor, Permission.TOOL_READ)
    tools = await tool_service.list(actor=actor)
    return [ToolResponse.model_validate(t) for t in tools]


@router.post("/tools/probe-mcp", response_model=McpProbeResponse, tags=["tools"])
async def probe_mcp_tool(payload: McpProbeRequest, actor: CurrentActor) -> McpProbeResponse:
    """连远端取工具清单，供注册前填充契约。

    与创建工具同权（`TOOL_MANAGE`）：探测会让服务端主动连接给定地址，
    不具备工具管理权的人不应拥有这个能力。探测不落库，不产生工具或版本。
    """
    await authorization.require_permission(actor, Permission.TOOL_MANAGE)
    result = await mcp_probe_service.probe(actor=actor, spec=payload.model_dump())
    return McpProbeResponse(
        verdict=result.verdict,
        tools=[
            McpProbeToolResponse(
                name=tool.name, description=tool.description, input_schema=tool.input_schema
            )
            for tool in result.tools
        ],
        latency_ms=result.latency_ms,
        error_summary=result.error_summary,
    )


@router.post(
    "/tools/{tool_id}/versions",
    response_model=ToolVersionResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["tools"],
)
async def add_tool_version(
    tool_id: uuid.UUID, payload: ToolVersionCreateRequest, actor: CurrentActor
) -> ToolVersionResponse:
    await authorization.require_permission(actor, Permission.TOOL_MANAGE)
    result = await tool_service.add_version(
        actor=actor, tool_id=tool_id, spec=payload.spec, risk_level=payload.risk_level
    )
    return ToolVersionResponse.model_validate(result.version).model_copy(
        update={"warnings": result.warnings}
    )


@router.get("/tools/{tool_id}/versions", response_model=list[ToolVersionResponse], tags=["tools"])
async def list_tool_versions(tool_id: uuid.UUID, actor: CurrentActor) -> list[ToolVersionResponse]:
    await authorization.require_permission(actor, Permission.TOOL_READ)
    versions = await tool_service.list_versions(actor=actor, tool_id=tool_id)
    return [ToolVersionResponse.model_validate(v) for v in versions]


@router.patch("/tools/{tool_id}/status", response_model=ToolResponse, tags=["tools"])
async def set_tool_status(
    tool_id: uuid.UUID, payload: ToolStatusRequest, actor: CurrentActor
) -> ToolResponse:
    await authorization.require_permission(actor, Permission.TOOL_MANAGE)
    tool = await tool_service.set_status(actor=actor, tool_id=tool_id, status=payload.status)
    return ToolResponse.model_validate(tool)


@router.get("/tools/{tool_id}/grant", response_model=ToolGrantResponse, tags=["tools"])
async def get_tool_grant(tool_id: uuid.UUID, actor: CurrentActor) -> ToolGrantResponse:
    await authorization.require_permission(actor, Permission.TOOL_READ)
    grant = await tool_service.get_grant(actor=actor, tool_id=tool_id)
    return ToolGrantResponse.model_validate(grant)


@router.post("/tools/{tool_id}/grant", status_code=status.HTTP_204_NO_CONTENT, tags=["tools"])
async def grant_tool(tool_id: uuid.UUID, actor: CurrentActor) -> None:
    await authorization.require_permission(actor, Permission.TOOL_MANAGE)
    await tool_service.grant(actor=actor, tool_id=tool_id)


@router.delete("/tools/{tool_id}/grant", status_code=status.HTTP_204_NO_CONTENT, tags=["tools"])
async def revoke_tool(tool_id: uuid.UUID, actor: CurrentActor) -> None:
    await authorization.require_permission(actor, Permission.TOOL_MANAGE)
    await tool_service.revoke(actor=actor, tool_id=tool_id)


@router.post(
    "/tool-versions/{version_id}/execute",
    response_model=ToolExecuteResponse,
    tags=["tools"],
)
async def execute_tool_version(
    version_id: uuid.UUID, payload: ToolExecuteRequest, actor: CurrentActor
) -> ToolExecuteResponse:
    await authorization.require_permission(actor, Permission.TOOL_MANAGE)
    result = await tool_service.execute(
        actor=actor,
        tool_version_id=version_id,
        arguments=payload.arguments,
        allow_high_risk=payload.allow_high_risk,
    )
    return ToolExecuteResponse(
        status=result.status,
        output=result.output,
        latency_ms=result.latency_ms,
        request_digest=result.request_digest,
        response_digest=result.response_digest,
        error_code=result.error_code,
    )


@router.delete(
    "/tools/{tool_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    tags=["tools"],
    description=(
        "删除工具：标记墓碑后立即从列表与详情消失，编码随之释放且不可恢复；"
        "版本、授权、历史调用与审计事件保留，不因 Agent 版本引用而阻断。"
    ),
)
async def delete_tool(tool_id: uuid.UUID, actor: CurrentActor) -> None:
    await authorization.require_permission(actor, Permission.TOOL_MANAGE)
    await tool_service.delete(actor=actor, tool_id=tool_id)


@router.get("/tools/{tool_id}", response_model=ToolResponse, tags=["tools"])
async def get_tool(tool_id: uuid.UUID, actor: CurrentActor) -> ToolResponse:
    await authorization.require_permission(actor, Permission.TOOL_READ)
    return ToolResponse.model_validate(await tool_service.get(actor=actor, tool_id=tool_id))


# ------------------------------------------------------------------ Skill


@router.post(
    "/skills", response_model=SkillResponse, status_code=status.HTTP_201_CREATED, tags=["skills"]
)
async def create_skill(payload: SkillCreateRequest, actor: CurrentActor) -> SkillResponse:
    await authorization.require_permission(actor, Permission.SKILL_MANAGE)
    view = await skill_service.create(
        actor=actor,
        code=payload.code,
        name=payload.name,
        description=payload.description,
        owner_id=payload.owner_id,
        tags=payload.tags,
    )
    return SkillResponse.model_validate(view)


@router.get("/skills", response_model=list[SkillResponse], tags=["skills"])
async def list_skills(actor: CurrentActor) -> list[SkillResponse]:
    await authorization.require_permission(actor, Permission.SKILL_READ)
    views = await skill_service.list_skills(actor=actor)
    return [SkillResponse.model_validate(view) for view in views]


@router.get("/skills/{skill_id}", response_model=SkillResponse, tags=["skills"])
async def get_skill(skill_id: uuid.UUID, actor: CurrentActor) -> SkillResponse:
    await authorization.require_permission(actor, Permission.SKILL_READ)
    view = await skill_service.get(actor=actor, skill_id=skill_id)
    return SkillResponse.model_validate(view)


@router.post(
    "/skills/{skill_id}/versions",
    response_model=SkillVersionResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["skills"],
    description=(
        "保存 Skill 新版本（不可变）：校验正文、加载模式与工具引用（存在、启用、已授权、"
        "同工具单选、数量上限）；与最新版本配置摘要一致时返回 409 `SKILL_VERSION_UNCHANGED`。"
    ),
)
async def add_skill_version(
    skill_id: uuid.UUID, payload: SkillVersionCreateRequest, actor: CurrentActor
) -> SkillVersionResponse:
    await authorization.require_permission(actor, Permission.SKILL_MANAGE)
    if payload.scripts is not None or payload.attachments is not None:
        raise ValidationFailedError.for_field(
            "scripts",
            "platform does not host executable or attachment resources for skills",
        )
    version = await skill_service.add_version(
        actor=actor,
        skill_id=skill_id,
        body=payload.body,
        tool_version_ids=payload.tool_version_ids,
        load_mode=payload.load_mode,
        note=payload.note,
    )
    return SkillVersionResponse.model_validate(version)


@router.get(
    "/skills/{skill_id}/versions",
    response_model=list[SkillVersionResponse],
    tags=["skills"],
)
async def list_skill_versions(
    skill_id: uuid.UUID, actor: CurrentActor
) -> list[SkillVersionResponse]:
    await authorization.require_permission(actor, Permission.SKILL_READ)
    versions = await skill_service.list_versions(actor=actor, skill_id=skill_id)
    return [SkillVersionResponse.model_validate(version) for version in versions]


@router.get("/skill-versions/diff", response_model=SkillVersionDiffResponse, tags=["skills"])
async def diff_skill_versions(
    base: uuid.UUID, target: uuid.UUID, actor: CurrentActor
) -> SkillVersionDiffResponse:
    await authorization.require_permission(actor, Permission.SKILL_READ)
    diff = await skill_service.diff(
        actor=actor, base_version_id=base, target_version_id=target
    )
    return SkillVersionDiffResponse(
        base_version_no=diff.base_version_no,
        target_version_no=diff.target_version_no,
        identical=diff.identical,
        body_changed=diff.body_changed,
        body_base=diff.body_base,
        body_target=diff.body_target,
        tools_added=diff.tools_added,
        tools_removed=diff.tools_removed,
        tools_changed=diff.tools_changed,
        risk_level=diff.risk_level,
    )


@router.get(
    "/skill-versions/{version_id}",
    response_model=SkillVersionResponse,
    tags=["skills"],
)
async def get_skill_version(
    version_id: uuid.UUID, actor: CurrentActor
) -> SkillVersionResponse:
    await authorization.require_permission(actor, Permission.SKILL_READ)
    version = await skill_service.get_version(actor=actor, version_id=version_id)
    return SkillVersionResponse.model_validate(version)


@router.post(
    "/skills/{skill_id}/versions/{version_id}/preview",
    response_model=SkillPreviewResponse,
    tags=["skills"],
    description="注入预览：展示注入文本、字符数与展开后的工具清单；只读，不产生运行记录。",
)
async def preview_skill_version(
    skill_id: uuid.UUID, version_id: uuid.UUID, actor: CurrentActor
) -> SkillPreviewResponse:
    await authorization.require_permission(actor, Permission.SKILL_READ)
    preview = await skill_service.preview_version(
        actor=actor, skill_id=skill_id, version_id=version_id
    )
    return SkillPreviewResponse(
        skill_id=preview.skill_id,
        skill_code=preview.skill_code,
        skill_name=preview.skill_name,
        skill_version_id=preview.skill_version_id,
        version_no=preview.version_no,
        available=preview.available,
        text=preview.text,
        char_count=preview.char_count,
        tools=preview.tools,
        problems=preview.problems,
    )


@router.get(
    "/skills/{skill_id}/grant", response_model=SkillGrantResponse, tags=["skills"]
)
async def get_skill_grant(skill_id: uuid.UUID, actor: CurrentActor) -> SkillGrantResponse:
    await authorization.require_permission(actor, Permission.SKILL_READ)
    grant = await skill_service.get_grant(actor=actor, skill_id=skill_id)
    return SkillGrantResponse.model_validate(grant)


@router.post("/skills/{skill_id}/grant", status_code=status.HTTP_204_NO_CONTENT, tags=["skills"])
async def grant_skill(skill_id: uuid.UUID, actor: CurrentActor) -> None:
    await authorization.require_permission(actor, Permission.SKILL_MANAGE)
    await skill_service.grant(actor=actor, skill_id=skill_id)


@router.delete("/skills/{skill_id}/grant", status_code=status.HTTP_204_NO_CONTENT, tags=["skills"])
async def revoke_skill(skill_id: uuid.UUID, actor: CurrentActor) -> None:
    await authorization.require_permission(actor, Permission.SKILL_MANAGE)
    await skill_service.revoke(actor=actor, skill_id=skill_id)


@router.get(
    "/skills/{skill_id}/references",
    response_model=SkillReferencesResponse,
    tags=["skills"],
    description="引用该 Skill 的 Agent 版本及其处于发布状态的环境，用于变更或撤销授权前判断影响面。",
)
async def list_skill_references(
    skill_id: uuid.UUID,
    actor: CurrentActor,
    version_id: uuid.UUID | None = None,
) -> SkillReferencesResponse:
    await authorization.require_permission(actor, Permission.SKILL_READ)
    references = await skill_service.references(
        actor=actor, skill_id=skill_id, version_id=version_id
    )
    return SkillReferencesResponse.model_validate(
        {
            "items": references.items,
            "affected_environments": references.affected_environments,
        }
    )


@router.patch(
    "/skills/{skill_id}/status", response_model=SkillResponse, tags=["skills"]
)
async def set_skill_status(
    skill_id: uuid.UUID, payload: SkillStatusRequest, actor: CurrentActor
) -> SkillResponse:
    await authorization.require_permission(actor, Permission.SKILL_MANAGE)
    view = await skill_service.set_status(
        actor=actor, skill_id=skill_id, status=payload.status
    )
    return SkillResponse.model_validate(view)
