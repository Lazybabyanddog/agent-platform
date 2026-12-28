"""集成测试共用的单组织环境。

每个用例开始前清空业务表与自定义角色（保留内置权限点与内置角色），
避免用例之间互相看到对方的数据；管理员账号按用例创建并赋予内置 ``admin`` 角色。
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

from agent_platform.contexts.platform.application.defaults import ensure_platform_defaults
from agent_platform.contexts.platform.domain.permissions import ROLE_ADMIN
from agent_platform.contexts.platform.infrastructure.repositories import (
    AuthorizationRepository,
    UserRepository,
)
from agent_platform.main import create_app
from agent_platform.settings import get_settings
from agent_platform.shared.db import session_scope
from agent_platform.shared.security import hash_password

ADMIN_PASSWORD = "Passw0rd!123"

TRUNCATE_SQL = """
truncate table
  evaluation.scoring_result,
  evaluation.attempt,
  evaluation.unit,
  evaluation.candidate,
  evaluation.run,
  evaluation.case_version,
  evaluation.dataset_version,
  evaluation.scorer_version,
  evaluation.scorer,
  evaluation.case,
  evaluation.dataset,
  insight.llm_call,
  insight.tool_call,
  insight.node_span,
  insight.run_metric_bucket,
  execution.checkpoint_ref,
  execution.execution_event,
  execution.run,
  execution.execution_session,
  execution.worker_instance,
  agent.agent_listing_access,
  agent.agent_listing,
  agent.agent_release_pointer,
  agent.agent_release,
  agent.agent_version_binding,
  agent.agent_version,
  agent.agent,
  catalog.tool_grant,
  catalog.skill_grant,
  catalog.tool_version,
  catalog.tool,
  catalog.skill_version,
  catalog.skill,
  catalog.prompt_version,
  catalog.prompt,
  catalog.model_probe,
  catalog.model,
  catalog.model_provider,
  catalog.mcp_server_probe,
  catalog.mcp_server,
  platform.api_key,
  platform.secret_ref,
  platform.audit_log,
  platform.outbox_event,
  platform.user_role,
  platform.user_account,
  platform.department
cascade
"""


@dataclass(frozen=True, slots=True)
class OrgEnv:
    email: str
    user_id: uuid.UUID
    password: str


async def purge_data() -> None:
    """清空业务数据与自定义角色，保留权限点、内置角色及其权限绑定。

    append-only 表对应用角色收回了删除权限，因此清理使用迁移连接（超级用户）。
    只允许清理测试库：必须同时设置 ``ENVIRONMENT=test`` 或库名以 ``_test`` 结尾，
    且应用库与迁移库指向同一个测试库，防止误清开发数据。
    """
    settings = get_settings()
    migration_db = make_url(settings.migration_database_url).database or ""
    app_db = make_url(settings.database_url).database or ""
    if not migration_db.endswith("_test") or not app_db.endswith("_test"):
        raise RuntimeError(
            "purge_data 拒绝执行：当前数据库不是测试库 "
            f"(DATABASE_URL 库名={app_db!r}, MIGRATION_DATABASE_URL 库名={migration_db!r})；"
            "测试库名必须以 _test 结尾"
        )
    engine = create_async_engine(settings.migration_database_url)
    try:
        async with engine.begin() as connection:
            await connection.execute(text(TRUNCATE_SQL))
            await connection.execute(text("delete from platform.role where builtin = false"))
    finally:
        await engine.dispose()


@pytest.fixture()
async def api_client() -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client


@pytest.fixture()
async def org_env() -> AsyncIterator[OrgEnv]:
    await purge_data()
    suffix = uuid.uuid4().hex[:10]
    email = f"admin-{suffix}@example.com"
    async with session_scope() as session:
        await ensure_platform_defaults(session)
        users = UserRepository()
        user = await users.create(
            session,
            email=email,
            password_hash=hash_password(ADMIN_PASSWORD),
            display_name="Test Admin",
        )
        authz = AuthorizationRepository()
        role = await authz.role_by_code(session, code=ROLE_ADMIN)
        assert role is not None, "admin 角色应由 ensure_platform_defaults 创建"
        await authz.assign_role(session, user_id=user.id, role_id=role.id)
        user_id = user.id
    yield OrgEnv(email=email, user_id=user_id, password=ADMIN_PASSWORD)


@pytest.fixture()
async def admin_headers(api_client: httpx.AsyncClient, org_env: OrgEnv) -> dict[str, str]:
    response = await api_client.post(
        "/api/v1/auth/login",
        json={"email": org_env.email, "password": org_env.password},
    )
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}
