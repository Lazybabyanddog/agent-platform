"""部门管理：树形组织归属，仅用于组织归属与筛选，不限制业务数据可见范围。"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from agent_platform.contexts.platform.application.audit_service import audit_service
from agent_platform.contexts.platform.infrastructure.repositories import DepartmentRepository
from agent_platform.contexts.platform.infrastructure.tables import Department
from agent_platform.shared.context import ActorContext
from agent_platform.shared.db import session_scope
from agent_platform.shared.errors import ConflictError, NotFoundError, ValidationFailedError


@dataclass(frozen=True, slots=True)
class DepartmentView:
    id: uuid.UUID
    parent_id: uuid.UUID | None
    name: str
    sort: int
    created_at: datetime


def _view(department: Department) -> DepartmentView:
    return DepartmentView(
        id=department.id,
        parent_id=department.parent_id,
        name=department.name,
        sort=department.sort,
        created_at=department.created_at,
    )


class DepartmentService:
    async def list(self) -> list[DepartmentView]:
        async with session_scope() as session:
            departments = await DepartmentRepository().list_all(session)
            return [_view(item) for item in departments]

    async def create(
        self,
        *,
        actor: ActorContext,
        name: str,
        parent_id: uuid.UUID | None = None,
        sort: int = 0,
    ) -> DepartmentView:
        async with session_scope() as session:
            repo = DepartmentRepository()
            if parent_id is not None and await repo.by_id(session, parent_id) is None:
                raise ValidationFailedError.for_field("parent_id", "parent department not found")
            if await repo.by_parent_name(session, parent_id=parent_id, name=name) is not None:
                raise ConflictError(
                    "department name already exists under the same parent",
                    details=[{"field": "name", "reason": name}],
                )
            department = await repo.create(
                session, parent_id=parent_id, name=name, sort=sort
            )
            await audit_service.record(
                session,
                action="department.created",
                resource_type="department",
                resource_id=department.id,
                actor=actor,
                detail={"name": name, "parent_id": str(parent_id) if parent_id else None},
            )
            return _view(department)

    async def update(
        self,
        *,
        actor: ActorContext,
        department_id: uuid.UUID,
        name: str | None = None,
        parent_id: uuid.UUID | None | Any = ...,
        sort: int | None = None,
    ) -> DepartmentView:
        async with session_scope() as session:
            repo = DepartmentRepository()
            department = await repo.by_id(session, department_id)
            if department is None:
                raise NotFoundError("department not found")

            before = {
                "name": department.name,
                "parent_id": str(department.parent_id) if department.parent_id else None,
                "sort": department.sort,
            }
            new_parent = department.parent_id if parent_id is ... else parent_id
            new_name = department.name if name is None else name
            new_sort = department.sort if sort is None else sort

            if new_parent != department.parent_id:
                if new_parent is not None:
                    parent = await repo.by_id(session, new_parent)
                    if parent is None:
                        raise ValidationFailedError.for_field(
                            "parent_id", "parent department not found"
                        )
                    if new_parent == department_id or await self._is_descendant(
                        session, ancestor_id=new_parent, department_id=department_id
                    ):
                        raise ValidationFailedError.for_field(
                            "parent_id", "cannot move department under itself or its descendant"
                        )

            if new_name != department.name or new_parent != department.parent_id:
                if (
                    await repo.by_parent_name(
                        session,
                        parent_id=new_parent,
                        name=new_name,
                        exclude_id=department_id,
                    )
                    is not None
                ):
                    raise ConflictError(
                        "department name already exists under the same parent",
                        details=[{"field": "name", "reason": new_name}],
                    )

            department.name = new_name
            department.parent_id = new_parent
            department.sort = new_sort
            await session.flush()
            await audit_service.record(
                session,
                action="department.updated",
                resource_type="department",
                resource_id=department.id,
                actor=actor,
                detail={
                    "before": before,
                    "after": {
                        "name": department.name,
                        "parent_id": str(department.parent_id) if department.parent_id else None,
                        "sort": department.sort,
                    },
                },
            )
            return _view(department)

    async def delete(self, *, actor: ActorContext, department_id: uuid.UUID) -> None:
        async with session_scope() as session:
            repo = DepartmentRepository()
            department = await repo.by_id(session, department_id)
            if department is None:
                raise NotFoundError("department not found")
            if await repo.has_children(session, department_id):
                raise ConflictError(
                    "department has child departments",
                    details=[{"field": "department_id", "reason": "has_children"}],
                )
            if await repo.has_members(session, department_id):
                raise ConflictError(
                    "department still has members",
                    details=[{"field": "department_id", "reason": "has_members"}],
                )
            name = department.name
            await session.delete(department)
            await session.flush()
            await audit_service.record(
                session,
                action="department.deleted",
                resource_type="department",
                resource_id=department_id,
                actor=actor,
                detail={"name": name},
            )

    @staticmethod
    async def _is_descendant(
        session, *, ancestor_id: uuid.UUID, department_id: uuid.UUID
    ) -> bool:
        """判断 department_id 是否位于 ancestor_id 的子树中（防止成环）。"""
        repo = DepartmentRepository()
        cursor: uuid.UUID | None = ancestor_id
        seen: set[uuid.UUID] = set()
        while cursor is not None and cursor not in seen:
            if cursor == department_id:
                return True
            seen.add(cursor)
            node = await repo.by_id(session, cursor)
            cursor = node.parent_id if node is not None else None
        return False


department_service = DepartmentService()
