"""评估数据集与评分器的最小公开接口。"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, status

from agent_platform.contexts.evaluation.api.schemas import (
    CaseRequest,
    CaseResponse,
    CaseVersionResponse,
    DatasetRequest,
    DatasetResponse,
    DatasetVersionResponse,
    ScorerEditRequest,
    ScorerRequest,
    ScorerResponse,
    ScorerVersionResponse,
    VersionDetailResponse,
)
from agent_platform.contexts.evaluation.application.dataset_service import DATASET_VERSIONED, dataset_service
from agent_platform.contexts.evaluation.application.scorer_service import SCORER_VERSIONED, scorer_service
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
    return CaseResponse.model_validate(await dataset_service.add_case(
        dataset_id=dataset_id,
        **payload.model_dump(mode="json"),
    ))


@router.get("/datasets/{dataset_id}/cases", response_model=list[CaseResponse])
async def list_cases(dataset_id: uuid.UUID, actor: CurrentActor) -> list[CaseResponse]:
    await _authorize(actor, Permission.EVALUATION_READ, "evaluation.case.list", dataset_id)
    return [CaseResponse.model_validate(row) for row in await dataset_service.cases(dataset_id=dataset_id)]


@router.put("/datasets/{dataset_id}/cases/{case_id}", response_model=CaseResponse)
async def edit_case(
    dataset_id: uuid.UUID, case_id: uuid.UUID, payload: CaseRequest, actor: CurrentActor
) -> CaseResponse:
    await _authorize(actor, Permission.EVALUATION_DATASET_MANAGE, "evaluation.case.edit", case_id)
    return CaseResponse.model_validate(await dataset_service.update_case(
        dataset_id=dataset_id,
        case_id=case_id,
        actor=actor,
        fields=payload.model_dump(mode="json"),
        requested_key=payload.key,
    ))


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


@router.post("/runs")
async def create_evaluation_run(actor: CurrentActor) -> None:
    # 运行受理与调度绑定在后续任务实现，这里只做权限拒绝审计，不伪造已发起运行。
    await _require_audited(actor, Permission.EVALUATION_RUN_MANAGE, "evaluation.run.started")
    raise UnavailableError(
        "evaluation run scheduling is not implemented yet", code="EVALUATION_RUN_UNAVAILABLE"
    )


@router.post("/runs/{run_id}/cancel")
async def cancel_evaluation_run(run_id: uuid.UUID, actor: CurrentActor) -> None:
    await _require_audited(
        actor, Permission.EVALUATION_RUN_MANAGE, "evaluation.run.cancelled", run_id
    )
    raise UnavailableError(
        "evaluation run cancellation is not implemented yet", code="EVALUATION_RUN_UNAVAILABLE"
    )


@router.post("/runs/{run_id}/reviews")
async def submit_evaluation_review(run_id: uuid.UUID, actor: CurrentActor) -> None:
    await _require_audited(
        actor, Permission.EVALUATION_REVIEW, "evaluation.review.submitted", run_id
    )
    raise UnavailableError(
        "evaluation review is not implemented yet", code="EVALUATION_REVIEW_UNAVAILABLE"
    )
