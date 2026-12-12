"""Async SQLite database engine, session management, and pragma setup."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from typing import Any

from sqlalchemy import event
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.models import Base

DEFAULT_DB_URL = "sqlite+aiosqlite:///./demo.db"
DATABASE_URL = os.getenv("DEMO_DB_URL", DEFAULT_DB_URL)


def _configure_sqlite_pragmas(dbapi_connection: Any, _connection_record: Any) -> None:
    """Configure WAL journaling and lock timeout on each SQLite connection."""
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA synchronous=NORMAL")
    cursor.execute("PRAGMA busy_timeout=5000")
    cursor.close()


def create_db_engine(database_url: str = DATABASE_URL) -> AsyncEngine:
    """Create an async SQLAlchemy engine configured for SQLite WAL operation."""
    is_sqlite = database_url.startswith("sqlite")
    connect_args = {"timeout": 15} if is_sqlite else {}
    db_engine = create_async_engine(
        database_url,
        connect_args=connect_args,
    )
    if is_sqlite:
        event.listen(db_engine.sync_engine, "connect", _configure_sqlite_pragmas)
    return db_engine


engine: AsyncEngine = create_db_engine(DATABASE_URL)
async_session_factory: async_sessionmaker[AsyncSession] = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


async def init_db(target_engine: AsyncEngine | None = None) -> None:
    """Create database tables if they do not exist."""
    resolved_engine = target_engine or engine
    async with resolved_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


async def get_db() -> AsyncIterator[AsyncSession]:
    """Yield an async database session for request scope."""
    async with async_session_factory() as session:
        yield session
