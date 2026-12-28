from __future__ import annotations

import os

import pytest
from sqlalchemy.engine import make_url

_DEFAULT_DATABASE_URL = "postgresql+asyncpg://agent_app:agent_app@localhost:5432/agent_platform"
_DEFAULT_MIGRATION_URL = "postgresql+asyncpg://agent:agent@localhost:5432/agent_platform"


def _test_db_url(env_name: str, default: str) -> str:
    """把测试使用的数据库强制改名为 ``<原库名>_test``，避免误连开发/生产库。"""
    url = make_url(os.environ.get(env_name) or default)
    database = url.database or ""
    if not database.endswith("_test"):
        url = url.set(database=f"{database}_test")
    return url.render_as_string(hide_password=False)


# 必须在任何 get_settings() 调用之前设置：测试进程只允许连接 *_test 库
os.environ["DATABASE_URL"] = _test_db_url("DATABASE_URL", _DEFAULT_DATABASE_URL)
os.environ["MIGRATION_DATABASE_URL"] = _test_db_url("MIGRATION_DATABASE_URL", _DEFAULT_MIGRATION_URL)

from agent_platform.shared.db import dispose_engines  # noqa: E402
from agent_platform.shared.eventloop import ensure_psycopg_compatible_loop  # noqa: E402

# 必须在 pytest-asyncio 创建 session 级事件循环之前切换（psycopg 不支持 Proactor）
ensure_psycopg_compatible_loop()


@pytest.fixture(scope="session", autouse=True)
async def _dispose_db_engines():
    yield
    await dispose_engines()
