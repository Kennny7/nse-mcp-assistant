"""Async PostgreSQL 16 engine and session management."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from src.config import Settings


def _validate_postgres_url(database_url: str) -> None:
    lowered = database_url.lower()
    for banned in ("sqlite", "duckdb", "tinydb", "aiosqlite"):
        if banned in lowered:
            raise ValueError(f"Prohibited embedded database detected in URL: {banned}")
    if not lowered.startswith("postgresql"):
        raise ValueError("DATABASE_URL must target PostgreSQL.")


class DatabaseManager:
    """Manages SQLAlchemy async engine lifecycle for PostgreSQL."""

    def __init__(self, database_url: str) -> None:
        _validate_postgres_url(database_url)
        self.engine: AsyncEngine = create_async_engine(
            database_url,
            pool_size=10,
            max_overflow=20,
            pool_pre_ping=True,
            future=True,
        )
        self.session_factory: async_sessionmaker[AsyncSession] = async_sessionmaker(
            bind=self.engine,
            class_=AsyncSession,
            expire_on_commit=False,
        )

    @classmethod
    def from_settings(cls, settings: Settings) -> DatabaseManager:
        return cls(settings.database_url)

    @asynccontextmanager
    async def session(self) -> AsyncIterator[AsyncSession]:
        async with self.session_factory() as db:
            yield db

    async def ping(self) -> bool:
        try:
            async with self.engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
            return True
        except Exception:
            return False

    async def close(self) -> None:
        await self.engine.dispose()
