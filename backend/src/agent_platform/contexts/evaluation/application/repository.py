from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.contexts.evaluation.infrastructure.tables import (
    Case,
    CaseVersion,
    Dataset,
    DatasetVersion,
    Scorer,
    ScorerVersion,
)


class EvaluationRepository:
    async def dataset(self, session: AsyncSession, *, dataset_id: uuid.UUID) -> Dataset | None:
        return await session.get(Dataset, dataset_id)

    async def dataset_by_code(self, session: AsyncSession, *, code: str) -> Dataset | None:
        return await session.scalar(select(Dataset).where(Dataset.code == code))

    async def lock_dataset(self, session: AsyncSession, *, dataset_id: uuid.UUID) -> None:
        await session.scalar(select(Dataset.id).where(Dataset.id == dataset_id).with_for_update())

    async def list_datasets(self, session: AsyncSession) -> list[Dataset]:
        return list(await session.scalars(select(Dataset).order_by(Dataset.created_at.desc())))

    async def cases(self, session: AsyncSession, *, dataset_id: uuid.UUID) -> list[Case]:
        return list(
            await session.scalars(
                select(Case).where(Case.dataset_id == dataset_id).order_by(Case.created_at, Case.id)
            )
        )

    async def case(self, session: AsyncSession, *, dataset_id: uuid.UUID, case_id: uuid.UUID) -> Case | None:
        return await session.scalar(select(Case).where(Case.id == case_id, Case.dataset_id == dataset_id))

    async def latest_version(self, session: AsyncSession, *, dataset_id: uuid.UUID) -> DatasetVersion | None:
        return await session.scalar(
            select(DatasetVersion)
            .where(DatasetVersion.dataset_id == dataset_id)
            .order_by(DatasetVersion.version_no.desc())
            .limit(1)
        )

    async def version_by_digest(
        self, session: AsyncSession, *, dataset_id: uuid.UUID, digest: str
    ) -> DatasetVersion | None:
        return await session.scalar(
            select(DatasetVersion).where(
                DatasetVersion.dataset_id == dataset_id,
                DatasetVersion.content_hash == digest,
            )
        )

    async def dataset_version(
        self, session: AsyncSession, *, dataset_id: uuid.UUID, version_id: uuid.UUID
    ) -> DatasetVersion | None:
        return await session.scalar(
            select(DatasetVersion).where(
                DatasetVersion.id == version_id, DatasetVersion.dataset_id == dataset_id
            )
        )

    async def list_versions(self, session: AsyncSession, *, dataset_id: uuid.UUID) -> list[DatasetVersion]:
        return list(
            await session.scalars(
                select(DatasetVersion)
                .where(DatasetVersion.dataset_id == dataset_id)
                .order_by(DatasetVersion.version_no.desc())
            )
        )

    async def case_versions(self, session: AsyncSession, *, version_id: uuid.UUID) -> list[CaseVersion]:
        return list(
            await session.scalars(
                select(CaseVersion)
                .where(CaseVersion.dataset_version_id == version_id)
                .order_by(CaseVersion.key)
            )
        )

    async def scorer(self, session: AsyncSession, *, scorer_id: uuid.UUID) -> Scorer | None:
        return await session.get(Scorer, scorer_id)

    async def scorer_by_code(self, session: AsyncSession, *, code: str) -> Scorer | None:
        return await session.scalar(select(Scorer).where(Scorer.code == code))

    async def list_scorers(self, session: AsyncSession) -> list[Scorer]:
        return list(await session.scalars(select(Scorer).order_by(Scorer.created_at.desc())))

    async def lock_scorer(self, session: AsyncSession, *, scorer_id: uuid.UUID) -> None:
        await session.scalar(select(Scorer.id).where(Scorer.id == scorer_id).with_for_update())

    async def latest_scorer_version(
        self, session: AsyncSession, *, scorer_id: uuid.UUID
    ) -> ScorerVersion | None:
        return await session.scalar(
            select(ScorerVersion)
            .where(ScorerVersion.scorer_id == scorer_id)
            .order_by(ScorerVersion.version_no.desc())
            .limit(1)
        )

    async def scorer_version_by_digest(
        self, session: AsyncSession, *, scorer_id: uuid.UUID, digest: str
    ) -> ScorerVersion | None:
        return await session.scalar(
            select(ScorerVersion).where(
                ScorerVersion.scorer_id == scorer_id,
                ScorerVersion.content_hash == digest,
            )
        )

    async def scorer_version(
        self, session: AsyncSession, *, scorer_id: uuid.UUID, version_id: uuid.UUID
    ) -> ScorerVersion | None:
        return await session.scalar(
            select(ScorerVersion).where(ScorerVersion.id == version_id, ScorerVersion.scorer_id == scorer_id)
        )
