"""评估数据集与评分器的最小公开接口。"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query, status

from agent_platform.contexts.evaluation.api.schemas import (
    CaseRequest,
    CaseResponse,
    CaseVersionResponse,
    DatasetRequest,
    DatasetResponse,
    DatasetVersionResponse,
    EvalReportResponse,
    EvalRunCreateRequest,
    EvalRunResponse,
    ReportCompareRequest,
    ReportCompareResponse,
    ScorerEditRequest,
    ScorerListItemResponse,
    ScorerRequest,
    ScorerResponse,
    ScorerVersionResponse,
    UnitResultResponse,
    VersionDetailResponse,
)
from agent_platform.contexts.evaluation.application.dataset_service import DATASET_VERSIONED, dataset_service
from agent_platform.contexts.evaluation.application.report_service import report_service
from agent_platform.contexts.evaluation.application.run_service import run_service
from agent_platform.contexts.evaluation.application.scorer_service import SCORER_VERSIONED, scorer_service
from agent_platform.contexts.evaluation.domain.enums import EvalRunStatus, UnitStatus
from agent_platform.contexts.platform.api.dependencies import CurrentActor
from agent_platform.contexts.platform.application.audit_service import audit_service
from agent_platform.contexts.platform.application.authorization_service import AuthorizationService
from agent_platform.contexts.platform.domain.enums import AuditResult
from agent_platform.contexts.platform.domain.permissions import Permission
from agent_platform.shared.errors import ForbiddenError, UnavailableError
from agent_platform.shared.logging import get_logger

logger = get_logger(__name__)
router = APIRouter(prefix="/evaluation", tags=["evaluation"])
authorization = AuthorizationService()
AUDITED_ACTIONS = {
    DATASET_VERSIONED,
    SCORER_VERSIONED,
    "evaluation.run.started",
    "evaluation.run.cancelled",
    "evaluation.run.rerun",
    "evaluation.review.submitted",
}
AUDITED_RESOURCE_TYPES = {
    DATASET_VERSIONED: "evaluation.dataset",
    SCORER_VERSIONED: "evaluation.scorer",
}


async def _audit_denied(
    actor: CurrentActor,
    action: str,
    permission: Permission,
    error_code: str,
    resource_type: str,
    resource_id: uuid.UUID | None,
) -> None:
    try:
        await audit_service.record_detached(
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            actor=actor,
            result=AuditResult.FAILURE,
            detail={"error": error_code, "permission": permission.value},
        )
    except Exception:
        logger.warning("evaluation_audit_record_failed", action=action, exc_info=True)


async def _authorize(
    actor: CurrentActor,
    permission: Permission,
    action: str,
    resource_id: uuid.UUID | None = None,
    resource_type: str = "evaluation.resource",
) -> None:
    try:
        await authorization.require_permission(actor, permission)
    except ForbiddenError as error:
        if action in AUDITED_ACTIONS:
            await _audit_denied(actor, action, permission, error.code, resource_type, resource_id)
        raise


async def _require_audited(
    actor: CurrentActor, permission: Permission, action: str, resource_id: uuid.UUID | None = None
) -> None:
    try:
        await authorization.require_permission(actor, permission)
    except ForbiddenError as error:
        await _audit_denied(actor, action, permission, error.code, "evaluation.resource", resource_id)
        raise


@router.post("/datasets", response_model=DatasetResponse, status_code=status.HTTP_201_CREATED)
async def create_dataset(payload: DatasetRequest, actor: CurrentActor) -> DatasetResponse:
    await _authorize(actor, Permission.EVALUATION_DATASET_MANAGE, "evaluation.dataset.create")
    return DatasetResponse.model_validate(
        await dataset_service.create_dataset(actor=actor, **payload.model_dump())
    )


@router.get("/datasets", response_model=list[DatasetResponse])
async def list_datasets(actor: CurrentActor) -> list[DatasetResponse]:
    await _authorize(actor, Permission.EVALUATION_READ, "evaluation.dataset.list")
    return [DatasetResponse.model_validate(row) for row in await dataset_service.read_all()]


@router.get("/datasets/{dataset_id}", response_model=DatasetResponse)
async def read_dataset(dataset_id: uuid.UUID, actor: CurrentActor) -> DatasetResponse:
    await _authorize(actor, Permission.EVALUATION_READ, "evaluation.dataset.read", dataset_id)
    return DatasetResponse.model_validate(await dataset_service.read(dataset_id=dataset_id))


@router.post("/datasets/{dataset_id}/cases", response_model=CaseResponse, status_code=status.HTTP_201_CREATED)
async def create_case(dataset_id: uuid.UUID, payload: CaseRequest, actor: CurrentActor) -> CaseResponse:
    await _authorize(actor, Permission.EVALUATION_DATASET_MANAGE, "evaluation.case.create", dataset_id)
    return CaseResponse.model_validate(
        await dataset_service.add_case(
            dataset_id=dataset_id,
            **payload.model_dump(mode="json"),
        )
    )


@router.get("/datasets/{dataset_id}/cases", response_model=list[CaseResponse])
async def list_cases(dataset_id: uuid.UUID, actor: CurrentActor) -> list[CaseResponse]:
    await _authorize(actor, Permission.EVALUATION_READ, "evaluation.case.list", dataset_id)
    return [CaseResponse.model_validate(row) for row in await dataset_service.cases(dataset_id=dataset_id)]


@router.put("/datasets/{dataset_id}/cases/{case_id}", response_model=CaseResponse)
async def edit_case(
    dataset_id: uuid.UUID, case_id: uuid.UUID, payload: CaseRequest, actor: CurrentActor
) -> CaseResponse:
    await _authorize(actor, Permission.EVALUATION_DATASET_MANAGE, "evaluation.case.edit", case_id)
    return CaseResponse.model_validate(
        await dataset_service.update_case(
            dataset_id=dataset_id,
            case_id=case_id,
            actor=actor,
            fields=payload.model_dump(mode="json"),
            requested_key=payload.key,
        )
    )


@router.post("/datasets/{dataset_id}/versions", response_model=DatasetVersionResponse, status_code=201)
async def create_dataset_version(dataset_id: uuid.UUID, actor: CurrentActor) -> DatasetVersionResponse:
    await _authorize(
        actor,
        Permission.EVALUATION_DATASET_MANAGE,
        DATASET_VERSIONED,
        dataset_id,
        AUDITED_RESOURCE_TYPES[DATASET_VERSIONED],
    )
    return DatasetVersionResponse.model_validate(
        await dataset_service.create_version(actor=actor, dataset_id=dataset_id)
    )


@router.get("/datasets/{dataset_id}/versions", response_model=list[DatasetVersionResponse])
async def list_dataset_versions(dataset_id: uuid.UUID, actor: CurrentActor) -> list[DatasetVersionResponse]:
    await _authorize(actor, Permission.EVALUATION_READ, "evaluation.dataset.list_versions", dataset_id)
    versions = await dataset_service.versions(dataset_id=dataset_id)
    return [DatasetVersionResponse.model_validate(row) for row in versions]


@router.get("/datasets/{dataset_id}/versions/{version_id}", response_model=VersionDetailResponse)
async def read_dataset_version(
    dataset_id: uuid.UUID, version_id: uuid.UUID, actor: CurrentActor
) -> VersionDetailResponse:
    await _authorize(actor, Permission.EVALUATION_READ, "evaluation.dataset.read_version", version_id)
    version, cases = await dataset_service.version(dataset_id=dataset_id, version_id=version_id)
    return VersionDetailResponse(
        version=DatasetVersionResponse.model_validate(version),
        cases=[CaseVersionResponse.model_validate(case) for case in cases],
    )


@router.post("/scorers", response_model=ScorerResponse, status_code=201)
async def create_scorer(payload: ScorerRequest, actor: CurrentActor) -> ScorerResponse:
    await _authorize(actor, Permission.EVALUATION_SCORER_MANAGE, "evaluation.scorer.create")
    return ScorerResponse.model_validate(
        await scorer_service.create(
            actor=actor, **payload.model_dump(exclude={"type"}), scorer_type=payload.type
        )
    )


@router.get("/scorers", response_model=list[ScorerListItemResponse])
async def list_scorers(actor: CurrentActor) -> list[ScorerListItemResponse]:
    await _authorize(actor, Permission.EVALUATION_READ, "evaluation.scorer.list")
    rows = await scorer_service.read_all()
    items: list[ScorerListItemResponse] = []
    for scorer, latest_version_no in rows:
        item = ScorerListItemResponse.model_validate(scorer)
        item.latest_version_no = latest_version_no
        items.append(item)
    return items


@router.get("/scorers/{scorer_id}", response_model=ScorerResponse)
async def read_scorer(scorer_id: uuid.UUID, actor: CurrentActor) -> ScorerResponse:
    await _authorize(actor, Permission.EVALUATION_READ, "evaluation.scorer.read", scorer_id)
    return ScorerResponse.model_validate(await scorer_service.read(scorer_id=scorer_id))


@router.patch("/scorers/{scorer_id}", response_model=ScorerResponse)
async def edit_scorer(
    scorer_id: uuid.UUID, payload: ScorerEditRequest, actor: CurrentActor
) -> ScorerResponse:
    await _authorize(actor, Permission.EVALUATION_SCORER_MANAGE, "evaluation.scorer.edit", scorer_id)
    return ScorerResponse.model_validate(
        await scorer_service.edit(
            scorer_id=scorer_id,
            fields=payload.model_dump(exclude_unset=True),
        )
    )


@router.post("/scorers/{scorer_id}/versions", response_model=ScorerVersionResponse, status_code=201)
async def create_scorer_version(scorer_id: uuid.UUID, actor: CurrentActor) -> ScorerVersionResponse:
    await _authorize(
        actor,
        Permission.EVALUATION_SCORER_MANAGE,
        SCORER_VERSIONED,
        scorer_id,
        AUDITED_RESOURCE_TYPES[SCORER_VERSIONED],
    )
    return ScorerVersionResponse.model_validate(
        await scorer_service.create_version(actor=actor, scorer_id=scorer_id)
    )


@router.get("/scorers/{scorer_id}/versions", response_model=list[ScorerVersionResponse])
async def list_scorer_versions(scorer_id: uuid.UUID, actor: CurrentActor) -> list[ScorerVersionResponse]:
    await _authorize(actor, Permission.EVALUATION_READ, "evaluation.scorer.list_versions", scorer_id)
    versions = await scorer_service.versions(scorer_id=scorer_id)
    return [ScorerVersionResponse.model_validate(row) for row in versions]


@router.get("/scorers/{scorer_id}/versions/{version_id}", response_model=ScorerVersionResponse)
async def read_scorer_version(
    scorer_id: uuid.UUID, version_id: uuid.UUID, actor: CurrentActor
) -> ScorerVersionResponse:
    await _authorize(actor, Permission.EVALUATION_READ, "evaluation.scorer.read_version", version_id)
    return ScorerVersionResponse.model_validate(
        await scorer_service.version(scorer_id=scorer_id, version_id=version_id)
    )


async def _authorize_run_manage(actor: CurrentActor) -> None:
    # 作为 Depends 在请求体 Pydantic 解析前执行，确保无权限请求一律先返回 403 并记失败审计。
    await _authorize(
        actor,
        Permission.EVALUATION_RUN_MANAGE,
        "evaluation.run.started",
        None,
        "evaluation.resource",
    )


@router.post(
    "/runs",
    response_model=EvalRunResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(_authorize_run_manage)],
)
async def create_evaluation_run(payload: EvalRunCreateRequest, actor: CurrentActor) -> EvalRunResponse:
    """受理离线评估运行：冻结候选快照、校验差异维度与 Prompt 变量并创建待执行矩阵。"""
    run_id = await run_service.create(actor=actor, request=payload)
    return EvalRunResponse.model_validate(await run_service.get_detail(run_id=run_id))


@router.get("/runs", response_model=list[EvalRunResponse])
async def list_evaluation_runs(
    actor: CurrentActor,
    run_status: EvalRunStatus | None = Query(default=None, alias="status"),
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> list[EvalRunResponse]:
    await _authorize(actor, Permission.EVALUATION_READ, "evaluation.run.list")
    rows = await run_service.list_runs(status=run_status, limit=limit, offset=offset)
    return [EvalRunResponse.model_validate(row) for row in rows]


@router.get("/runs/{run_id}", response_model=EvalRunResponse)
async def read_evaluation_run(run_id: uuid.UUID, actor: CurrentActor) -> EvalRunResponse:
    await _authorize(actor, Permission.EVALUATION_READ, "evaluation.run.read", run_id, "evaluation.run")
    return EvalRunResponse.model_validate(await run_service.get_detail(run_id=run_id))


@router.get("/runs/{run_id}/units", response_model=list[UnitResultResponse])
async def list_evaluation_units(
    run_id: uuid.UUID,
    actor: CurrentActor,
    candidate_id: uuid.UUID | None = None,
    case_key: str | None = None,
    unit_status: UnitStatus | None = Query(default=None, alias="status"),
    failure_category: str | None = None,
) -> list[UnitResultResponse]:
    await _authorize(actor, Permission.EVALUATION_READ, "evaluation.unit.list", run_id, "evaluation.run")
    rows = await run_service.list_units(
        run_id=run_id,
        candidate_id=candidate_id,
        case_key=case_key,
        status=unit_status,
        failure_category=failure_category,
    )
    return [UnitResultResponse.model_validate(row) for row in rows]


@router.post("/runs/{run_id}/cancel", response_model=EvalRunResponse)
async def cancel_evaluation_run(run_id: uuid.UUID, actor: CurrentActor) -> EvalRunResponse:
    await _require_audited(actor, Permission.EVALUATION_RUN_MANAGE, "evaluation.run.cancelled", run_id)
    body = await run_service.cancel(actor=actor, run_id=run_id)
    return EvalRunResponse.model_validate(body)


@router.post(
    "/runs/{run_id}/rerun",
    response_model=EvalRunResponse,
    status_code=status.HTTP_201_CREATED,
)
async def rerun_evaluation_run(run_id: uuid.UUID, actor: CurrentActor) -> EvalRunResponse:
    await _require_audited(actor, Permission.EVALUATION_RUN_MANAGE, "evaluation.run.rerun", run_id)
    new_run_id = await run_service.rerun(actor=actor, run_id=run_id)
    return EvalRunResponse.model_validate(await run_service.get_detail(run_id=new_run_id))


@router.get("/runs/{run_id}/report", response_model=EvalReportResponse)
async def read_evaluation_report(
    run_id: uuid.UUID,
    actor: CurrentActor,
    snapshot: bool = Query(default=False),
) -> EvalReportResponse:
    """读取评估报告：终态 ready=true；非终态 ready=false 并给出实时进度与快照指标。"""
    await _authorize(actor, Permission.EVALUATION_READ, "evaluation.report.read", run_id, "evaluation.run")
    body = await report_service.get_report(run_id=run_id, snapshot=snapshot)
    return EvalReportResponse.model_validate(body)


@router.post("/reports/compare", response_model=ReportCompareResponse)
async def compare_evaluation_reports(
    payload: ReportCompareRequest, actor: CurrentActor
) -> ReportCompareResponse:
    await _authorize(actor, Permission.EVALUATION_READ, "evaluation.report.compare")
    body = await report_service.compare(run_ids=payload.run_ids, candidate_keys=payload.candidate_keys)
    return ReportCompareResponse.model_validate(body)


@router.post("/runs/{run_id}/reviews")
async def submit_evaluation_review(run_id: uuid.UUID, actor: CurrentActor) -> None:
    await _require_audited(actor, Permission.EVALUATION_REVIEW, "evaluation.review.submitted", run_id)
    raise UnavailableError("evaluation review is not implemented yet", code="EVALUATION_REVIEW_UNAVAILABLE")
