"""评估评分器的工作稿与不可变版本。"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.contexts.catalog.infrastructure.tables import Model
from agent_platform.contexts.evaluation.application.repository import EvaluationRepository
from agent_platform.contexts.evaluation.application.rule_engine import validate_rules
from agent_platform.contexts.evaluation.domain.enums import ScorerType
from agent_platform.contexts.evaluation.infrastructure.tables import Scorer, ScorerVersion
from agent_platform.contexts.platform.application.audit_service import audit_service
from agent_platform.contexts.platform.domain.enums import AuditResult
from agent_platform.shared.context import ActorContext
from agent_platform.shared.db import session_scope
from agent_platform.shared.errors import AppError, ConflictError, NotFoundError, ValidationFailedError
from agent_platform.shared.hashing import config_hash
from agent_platform.shared.logging import get_logger

SCORER_VERSIONED = "evaluation.scorer.versioned"
logger = get_logger(__name__)


def _digest(scorer: Scorer) -> str:
    return config_hash(
        {
            "type": scorer.type.value,
            "rules": scorer.rules,
            "prompt_template": scorer.prompt_template,
            "check_scope": sorted(set(scorer.check_scope)),
            "model_id": str(scorer.model_id) if scorer.model_id else None,
            "min_score": scorer.min_score,
            "max_score": scorer.max_score,
        }
    )


async def _audit_failure(actor: ActorContext, scorer_id: uuid.UUID | None, detail: dict[str, Any]):
    try:
        await audit_service.record_detached(
            action=SCORER_VERSIONED,
            resource_type="evaluation.scorer",
            resource_id=scorer_id,
            actor=actor,
            result=AuditResult.FAILURE,
            detail=detail,
        )
    except Exception:
        logger.warning("evaluation_audit_failure_record_failed", action=SCORER_VERSIONED, exc_info=True)
        return


class ScorerService:
    def __init__(self) -> None:
        self._repo = EvaluationRepository()

    async def create(
        self,
        *,
        actor: ActorContext,
        code: str,
        name: str,
        scorer_type: ScorerType,
        rules: dict[str, Any],
        prompt_template: str,
        check_scope: list[str],
        model_id: uuid.UUID | None,
        min_score: int,
        max_score: int,
    ) -> Scorer:
        async with session_scope() as session:
            if await self._repo.scorer_by_code(session, code=code):
                raise ConflictError("scorer code already exists", code="SCORER_EXISTS")
            await self._validate(
                session,
                scorer_type,
                rules,
                prompt_template,
                check_scope,
                model_id,
                min_score,
                max_score,
            )
            scorer = Scorer(
                code=code,
                name=name,
                type=scorer_type,
                rules=rules,
                prompt_template=prompt_template,
                check_scope=sorted(set(check_scope)),
                model_id=model_id,
                min_score=min_score,
                max_score=max_score,
                created_by=actor.actor_id,
            )
            session.add(scorer)
            await session.flush()
            return scorer

    async def _validate(
        self,
        session: AsyncSession,
        scorer_type: ScorerType,
        rules: dict[str, Any],
        prompt_template: str,
        check_scope: list[str],
        model_id: uuid.UUID | None,
        min_score: int,
        max_score: int,
    ) -> None:
        problems: list[dict[str, Any]] = []
        if not prompt_template.strip():
            problems.append({"field": "prompt_template", "reason": "prompt template is required"})
        if not check_scope:
            problems.append({"field": "check_scope", "reason": "check scope is required"})
        if not 0 <= min_score <= max_score <= 100:
            problems.append(
                {
                    "field": "min_score,max_score",
                    "reason": "scores must be between 0 and 100, min <= max",
                }
            )
        if scorer_type == ScorerType.RULE and not rules:
            problems.append({"field": "rules", "reason": "rule configuration required"})
        if scorer_type == ScorerType.LLM_JUDGE and model_id is None:
            problems.append({"field": "model_id", "reason": "judge model is required"})
        if model_id is not None and await session.get(Model, model_id) is None:
            problems.append({"field": "model_id", "reason": "model not found"})
        if problems:
            raise ValidationFailedError(details=problems, code="SCORER_INVALID")

    async def read_all(self) -> list[tuple[Any, int | None]]:
        async with session_scope() as session:
            scorers = await self._repo.list_scorers(session)
            result: list[tuple[Any, int | None]] = []
            for scorer in scorers:
                latest = await self._repo.latest_scorer_version(session, scorer_id=scorer.id)
                result.append((scorer, latest.version_no if latest else None))
            return result

    async def read(self, *, scorer_id: uuid.UUID) -> Scorer:
        async with session_scope() as session:
            scorer = await self._repo.scorer(session, scorer_id=scorer_id)
            if scorer is None:
                raise NotFoundError("scorer not found")
            return scorer

    async def edit(self, *, scorer_id: uuid.UUID, fields: dict[str, Any]) -> Scorer:
        async with session_scope() as session:
            await self._repo.lock_scorer(session, scorer_id=scorer_id)
            scorer = await self._repo.scorer(session, scorer_id=scorer_id)
            if scorer is None:
                raise NotFoundError("scorer not found")
            updates = dict(fields)
            if "type" in updates and not isinstance(updates["type"], ScorerType):
                updates["type"] = ScorerType(updates["type"])
            for key in (
                "type",
                "rules",
                "prompt_template",
                "check_scope",
                "model_id",
                "min_score",
                "max_score",
            ):
                if key in updates and updates[key] is None:
                    raise ValidationFailedError(
                        "scorer field cannot be null",
                        details=[{"field": key, "reason": "cannot be null"}],
                        code="SCORER_INVALID",
                    )
            editable_keys = (
                "type",
                "rules",
                "prompt_template",
                "check_scope",
                "model_id",
                "min_score",
                "max_score",
            )
            effective = {key: updates.get(key, getattr(scorer, key)) for key in editable_keys}
            await self._validate(
                session,
                effective["type"],
                effective["rules"],
                effective["prompt_template"],
                effective["check_scope"],
                effective["model_id"],
                effective["min_score"],
                effective["max_score"],
            )
            for key, value in updates.items():
                if key not in effective:
                    raise ValidationFailedError(
                        details=[{"field": key, "reason": "field cannot be edited"}],
                        code="SCORER_INVALID",
                    )
                setattr(scorer, key, value)
            if "check_scope" in updates:
                scorer.check_scope = sorted(set(updates["check_scope"]))
            await session.flush()
            return scorer

    async def create_version(self, *, actor: ActorContext, scorer_id: uuid.UUID) -> ScorerVersion:
        try:
            async with session_scope() as session:
                await self._repo.lock_scorer(session, scorer_id=scorer_id)
                scorer = await self._repo.scorer(session, scorer_id=scorer_id)
                if scorer is None:
                    raise NotFoundError("scorer not found")
                await self._validate(
                    session,
                    scorer.type,
                    scorer.rules,
                    scorer.prompt_template,
                    scorer.check_scope,
                    scorer.model_id,
                    scorer.min_score,
                    scorer.max_score,
                )
                if scorer.type == ScorerType.RULE:
                    rule_problems = validate_rules(scorer.rules, scorer.min_score, scorer.max_score)
                    if rule_problems:
                        raise ValidationFailedError(details=rule_problems, code="SCORER_INVALID")
                digest = _digest(scorer)
                existing = await self._repo.scorer_version_by_digest(
                    session, scorer_id=scorer_id, digest=digest
                )
                if existing is not None:
                    raise ConflictError("scorer version has no changes", code="SCORER_UNCHANGED")
                latest = await self._repo.latest_scorer_version(session, scorer_id=scorer_id)
                version = ScorerVersion(
                    scorer_id=scorer_id,
                    version_no=1 if latest is None else latest.version_no + 1,
                    content_hash=digest,
                    type=scorer.type,
                    rules=dict(scorer.rules),
                    prompt_template=scorer.prompt_template,
                    check_scope=list(scorer.check_scope),
                    model_id=scorer.model_id,
                    min_score=scorer.min_score,
                    max_score=scorer.max_score,
                    created_by=actor.actor_id,
                )
                session.add(version)
                await session.flush()
                await audit_service.record(
                    session,
                    action=SCORER_VERSIONED,
                    resource_type="evaluation.scorer",
                    resource_id=scorer_id,
                    actor=actor,
                    detail={"version_id": str(version.id), "version_no": version.version_no},
                )
                return version
        except AppError as error:
            await _audit_failure(actor, scorer_id, {"error": error.code})
            raise

    async def version(self, *, scorer_id: uuid.UUID, version_id: uuid.UUID) -> ScorerVersion:
        async with session_scope() as session:
            version = await self._repo.scorer_version(session, scorer_id=scorer_id, version_id=version_id)
            if version is None:
                raise NotFoundError("scorer version not found")
            return version

    async def versions(self, *, scorer_id: uuid.UUID) -> list[ScorerVersion]:
        async with session_scope() as session:
            if await self._repo.scorer(session, scorer_id=scorer_id) is None:
                raise NotFoundError("scorer not found")
            return list(
                await session.scalars(
                    select(ScorerVersion)
                    .where(ScorerVersion.scorer_id == scorer_id)
                    .order_by(ScorerVersion.version_no.desc())
                )
            )


scorer_service = ScorerService()
