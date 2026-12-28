"""工作稿编辑与不可变数据集版本生成。"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.contexts.evaluation.application.repository import EvaluationRepository
from agent_platform.contexts.evaluation.domain.enums import CaseStatus, Partition
from agent_platform.contexts.evaluation.domain.hashing import case_digest, dataset_digest
from agent_platform.contexts.evaluation.infrastructure.tables import (
    Case,
    CaseVersion,
    Dataset,
    DatasetVersion,
)
from agent_platform.contexts.platform.application.audit_service import audit_service
from agent_platform.contexts.platform.domain.enums import AuditResult
from agent_platform.shared.context import ActorContext
from agent_platform.shared.db import session_scope
from agent_platform.shared.errors import AppError, ConflictError, NotFoundError, ValidationFailedError
from agent_platform.shared.logging import get_logger

DATASET_VERSIONED = "evaluation.dataset.versioned"
logger = get_logger(__name__)


def _normalised(values: list[str]) -> list[str]:
    return sorted(set(values))


async def _audit_failure(actor: ActorContext, resource_id: uuid.UUID | None, detail: dict[str, Any]) -> None:
    try:
        await audit_service.record_detached(
            action=DATASET_VERSIONED,
            resource_type="evaluation.dataset",
            resource_id=resource_id,
            actor=actor,
            result=AuditResult.FAILURE,
            detail=detail,
        )
    except Exception:
        logger.warning("evaluation_audit_failure_record_failed", action=DATASET_VERSIONED, exc_info=True)
        return


class DatasetService:
    def __init__(self) -> None:
        self._repo = EvaluationRepository()

    @staticmethod
    def _version_problem(case: Case) -> list[dict[str, Any]] | None:
        if not case.input or not case.expected_behavior or not case.tags or not case.scenarios:
            return [{"field": "input,expected_behavior,tags,scenarios", "reason": "case fields are required"}]
        if set(case.partitions) == {Partition.TUNING.value, Partition.VALIDATION.value}:
            return [
                {
                    "field": "partitions",
                    "case_id": str(case.id),
                    "reason": "case cannot belong to both tuning and validation",
                }
            ]
        if not case.partitions or len(case.partitions) > 1:
            return [
                {
                    "field": "partitions",
                    "case_id": str(case.id),
                    "reason": "exactly one partition required",
                }
            ]
        return None

    async def create_dataset(
        self, *, actor: ActorContext, code: str, name: str, description: str | None
    ) -> Any:
        async with session_scope() as session:
            if await self._repo.dataset_by_code(session, code=code):
                raise ConflictError("dataset code already exists", code="DATASET_EXISTS")
            dataset = Dataset(code=code, name=name, description=description, created_by=actor.actor_id)
            session.add(dataset)
            await session.flush()
            return dataset

    async def read_all(self) -> list[Any]:
        async with session_scope() as session:
            return await self._repo.list_datasets(session)

    async def read(self, *, dataset_id: uuid.UUID) -> Any:
        async with session_scope() as session:
            return await self._dataset(session, dataset_id=dataset_id)

    async def _dataset(self, session: AsyncSession, *, dataset_id: uuid.UUID) -> Any:
        dataset = await self._repo.dataset(session, dataset_id=dataset_id)
        if dataset is None:
            raise NotFoundError("dataset not found")
        return dataset

    async def add_case(
        self,
        *,
        dataset_id: uuid.UUID,
        key: str,
        input: dict[str, Any],
        expected_behavior: str,
        tags: list[str],
        scenarios: list[str],
        partitions: list[str],
        status: CaseStatus = CaseStatus.CONFIRMED,
        source_run_id: uuid.UUID | None = None,
    ) -> Case:
        async with session_scope() as session:
            await self._dataset(session, dataset_id=dataset_id)
            await self._repo.lock_dataset(session, dataset_id=dataset_id)
            existing = await session.scalar(
                select(Case).where(Case.dataset_id == dataset_id, Case.key == key)
            )
            if existing is not None:
                raise ConflictError("case key already exists", code="CASE_EXISTS")
            case = Case(
                dataset_id=dataset_id,
                key=key,
                input=input,
                expected_behavior=expected_behavior,
                tags=_normalised(tags),
                scenarios=_normalised(scenarios),
                partitions=_normalised(partitions),
                status=status,
                source_run_id=source_run_id,
            )
            session.add(case)
            await session.flush()
            return case

    async def edit_case(
        self,
        *,
        dataset_id: uuid.UUID,
        case_id: uuid.UUID,
        input: dict[str, Any],
        expected_behavior: str,
        tags: list[str],
        scenarios: list[str],
        partitions: list[str],
    ) -> Case:
        async with session_scope() as session:
            await self._repo.lock_dataset(session, dataset_id=dataset_id)
            case = await self._repo.case(session, dataset_id=dataset_id, case_id=case_id)
            if case is None:
                raise NotFoundError("case not found")
            case.input = input
            case.expected_behavior = expected_behavior
            case.tags = _normalised(tags)
            case.scenarios = _normalised(scenarios)
            case.partitions = _normalised(partitions)
            await session.flush()
            return case

    async def update_case(
        self,
        *,
        dataset_id: uuid.UUID,
        case_id: uuid.UUID,
        actor: ActorContext,
        fields: dict[str, Any],
        requested_key: str | None = None,
    ) -> Case:
        try:
            async with session_scope() as session:
                await self._repo.lock_dataset(session, dataset_id=dataset_id)
                case = await self._repo.case(session, dataset_id=dataset_id, case_id=case_id)
                if case is None:
                    raise NotFoundError("case not found")
                if requested_key is not None and requested_key != case.key:
                    raise ValidationFailedError(
                        details=[
                            {
                                "field": "key",
                                "case_id": str(case_id),
                                "reason": "case key cannot be changed",
                            }
                        ],
                        code="CASE_KEY_IMMUTABLE",
                    )
                case.input = fields["input"]
                case.expected_behavior = fields["expected_behavior"]
                case.tags = _normalised(fields["tags"])
                case.scenarios = _normalised(fields["scenarios"])
                case.partitions = _normalised(fields["partitions"])
                await session.flush()
                return case
        except AppError as error:
            await _audit_failure(actor, case_id, {"error": error.code})
            raise

    async def cases(self, *, dataset_id: uuid.UUID) -> list[Case]:
        async with session_scope() as session:
            await self._dataset(session, dataset_id=dataset_id)
            return await self._repo.cases(session, dataset_id=dataset_id)

    async def create_version(self, *, actor: ActorContext, dataset_id: uuid.UUID) -> DatasetVersion:
        try:
            async with session_scope() as session:
                await self._dataset(session, dataset_id=dataset_id)
                await self._repo.lock_dataset(session, dataset_id=dataset_id)
                cases = await self._repo.cases(session, dataset_id=dataset_id)
                pending = [case for case in cases if case.status == CaseStatus.PENDING]
                confirmed = [case for case in cases if case.status == CaseStatus.CONFIRMED]
                problems = [problem for case in confirmed for problem in (self._version_problem(case) or [])]
                if not confirmed:
                    problems.append(
                        {"field": "cases", "reason": "no confirmed cases", "pending": len(pending)}
                    )
                if problems:
                    raise ValidationFailedError(details=problems, code="DATASET_VERSION_INVALID")
                digest = dataset_digest(
                    {
                        "key": case.key,
                        "input": case.input,
                        "expected_behavior": case.expected_behavior,
                        "tags": case.tags,
                        "scenarios": case.scenarios,
                        "partitions": case.partitions,
                        "status": case.status,
                    }
                    for case in confirmed
                )
                existing_version = await self._repo.version_by_digest(
                    session, dataset_id=dataset_id, digest=digest
                )
                if existing_version is not None:
                    raise ConflictError(
                        "dataset version has no changes",
                        details=[
                            {
                                "field": "content_hash",
                                "reason": "unchanged",
                                "version_no": existing_version.version_no,
                            }
                        ],
                        code="DATASET_UNCHANGED",
                    )
                latest = await self._repo.latest_version(session, dataset_id=dataset_id)
                version_no = 1 if latest is None else latest.version_no + 1
                version = DatasetVersion(
                    dataset_id=dataset_id,
                    version_no=version_no,
                    content_hash=digest,
                    case_count=len(confirmed),
                    tuning_count=sum(Partition.TUNING.value in case.partitions for case in confirmed),
                    validation_count=sum(Partition.VALIDATION.value in case.partitions for case in confirmed),
                    pending_count=len(pending),
                    created_by=actor.actor_id,
                )
                session.add(version)
                await session.flush()
                for case in confirmed:
                    session.add(
                        CaseVersion(
                            dataset_version_id=version.id,
                            case_id=case.id,
                            key=case.key,
                            content_hash=case_digest(
                                {
                                    "key": case.key,
                                    "input": case.input,
                                    "expected_behavior": case.expected_behavior,
                                    "tags": case.tags,
                                    "scenarios": case.scenarios,
                                    "partitions": case.partitions,
                                    "status": case.status,
                                }
                            ),
                            input=case.input,
                            expected_behavior=case.expected_behavior,
                            tags=list(case.tags),
                            scenarios=list(case.scenarios),
                            partitions=list(case.partitions),
                            source_run_id=case.source_run_id,
                        )
                    )
                await audit_service.record(
                    session,
                    action=DATASET_VERSIONED,
                    resource_type="evaluation.dataset",
                    resource_id=dataset_id,
                    actor=actor,
                    detail={
                        "version_id": str(version.id),
                        "version_no": version_no,
                        "case_count": len(confirmed),
                        "pending_count": len(pending),
                    },
                )
                await session.flush()
                return version
        except AppError as error:
            await _audit_failure(actor, dataset_id, {"error": error.code})
            raise

    async def versions(self, *, dataset_id: uuid.UUID) -> list[DatasetVersion]:
        async with session_scope() as session:
            await self._dataset(session, dataset_id=dataset_id)
            return await self._repo.list_versions(session, dataset_id=dataset_id)

    async def version(
        self, *, dataset_id: uuid.UUID, version_id: uuid.UUID
    ) -> tuple[DatasetVersion, list[CaseVersion]]:
        async with session_scope() as session:
            version = await self._repo.dataset_version(session, dataset_id=dataset_id, version_id=version_id)
            if version is None:
                raise NotFoundError("dataset version not found")
            return version, await self._repo.case_versions(session, version_id=version_id)

    async def snapshot_for_run(
        self, session: AsyncSession, *, dataset_id: uuid.UUID, version_id: uuid.UUID
    ) -> tuple[DatasetVersion, list[CaseVersion]]:
        version = await self._repo.dataset_version(session, dataset_id=dataset_id, version_id=version_id)
        if version is None:
            raise NotFoundError("dataset version not found")
        return version, await self._repo.case_versions(session, version_id=version_id)


dataset_service = DatasetService()
