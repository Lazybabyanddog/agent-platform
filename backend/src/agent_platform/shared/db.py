"""数据库引擎与会话。

单组织部署不再有租户上下文与行级安全策略，所有业务操作使用同一个应用连接。
平台级事务（会话内容回收、运维脚本等需要删除追加型表的场景）使用迁移连接的
超级用户会话，业务读写仍走应用角色连接。
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

from agent_platform.settings import get_settings

_app_engine: AsyncEngine | None = None
_migration_engine: AsyncEngine | None = None
_sessionmaker: async_sessionmaker[AsyncSession] | None = None


def get_engine() -> AsyncEngine:
    global _app_engine
    if _app_engine is None:
        settings = get_settings()
        _app_engine = create_async_engine(
            settings.database_url,
            echo=settings.db_echo,
            pool_size=settings.db_pool_size,
            max_overflow=settings.db_max_overflow,
            pool_pre_ping=True,
        )
    return _app_engine


def get_migration_engine() -> AsyncEngine:
    """平台级连接（超级用户）：迁移、引导与需要删除追加型表的运维场景。"""
    global _migration_engine
    if _migration_engine is None:
        settings = get_settings()
        _migration_engine = create_async_engine(
            settings.migration_database_url,
            echo=settings.db_echo,
            pool_size=2,
            max_overflow=2,
        )
    return _migration_engine


def get_sessionmaker() -> async_sessionmaker[AsyncSession]:
    global _sessionmaker
    if _sessionmaker is None:
        _sessionmaker = async_sessionmaker(
            bind=get_engine(),
            expire_on_commit=False,
            autoflush=False,
        )
    return _sessionmaker


@asynccontextmanager
async def session_scope() -> AsyncIterator[AsyncSession]:
    """开启一个业务事务（应用角色连接）。"""
    factory = get_sessionmaker()
    async with factory() as session:
        async with session.begin():
            yield session


@asynccontextmanager
async def system_session_scope() -> AsyncIterator[AsyncSession]:
    """平台级事务（超级用户连接）：删除追加型表、跨域运维等场景。"""
    factory = async_sessionmaker(
        bind=get_migration_engine(), expire_on_commit=False, autoflush=False
    )
    async with factory() as session:
        async with session.begin():
            yield session


async def dispose_engines() -> None:
    global _app_engine, _migration_engine, _sessionmaker
    if _app_engine is not None:
        await _app_engine.dispose()
        _app_engine = None
    if _migration_engine is not None:
        await _migration_engine.dispose()
        _migration_engine = None
    _sessionmaker = None
