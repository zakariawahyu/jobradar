"""Async SQLAlchemy engine + session factory.

Works against both Postgres (``asyncpg``) and SQLite (``aiosqlite``); the
platform is Postgres-first but the SQLite fallback keeps tests and local
development dependency-free.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

from sqlalchemy import Text, inspect, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from app.config import get_settings


class Base(DeclarativeBase):
    pass


_settings = get_settings()

_engine_kwargs: dict = {"echo": _settings.db_echo, "pool_pre_ping": True}
if _settings.is_sqlite:
    # A single shared connection is the safest default for SQLite tests.
    _engine_kwargs["connect_args"] = {"check_same_thread": False}

engine: AsyncEngine = create_async_engine(_settings.database_url, **_engine_kwargs)
SessionLocal = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)


# Free-text columns that must hold whatever a job board returns. Older
# databases were created with bounded ``VARCHAR`` lengths, which caused
# ``value too long for type character varying(255)`` on long postings.
_WIDEN_TO_TEXT: dict[str, tuple[str, ...]] = {
    "job_postings": (
        "source_id",
        "title",
        "company",
        "url",
        "location_raw",
        "area",
        "employment_type",
        "salary_raw",
    ),
}


def _add_missing_columns(conn) -> None:
    """Additive, best-effort migrations for databases created before a column.

    ``create_all`` never alters existing tables, so new nullable/defaulted
    columns must be added explicitly or long-lived deployments would crash on
    the first query that selects them.
    """
    inspector = inspect(conn)
    if "job_postings" not in set(inspector.get_table_names()):
        return
    columns = {col["name"] for col in inspector.get_columns("job_postings")}
    if "passed_filter" not in columns:
        conn.execute(
            text(
                "ALTER TABLE job_postings "
                "ADD COLUMN passed_filter BOOLEAN NOT NULL DEFAULT TRUE"
            )
        )
    _widen_text_columns(conn)


def _widen_text_columns(conn) -> None:
    """Change old bounded ``VARCHAR`` columns to ``TEXT``.

    SQLite ignores declared lengths (its type affinity is dynamic), so this is
    only needed for Postgres, where a too-long value raises an error.
    """
    if conn.dialect.name != "postgresql":
        return
    inspector = inspect(conn)
    tables = set(inspector.get_table_names())
    for table, columns in _WIDEN_TO_TEXT.items():
        if table not in tables:
            continue
        existing = {col["name"]: col["type"] for col in inspector.get_columns(table)}
        for column in columns:
            col_type = existing.get(column)
            if col_type is None or isinstance(col_type, Text):
                continue
            conn.execute(
                text(f'ALTER TABLE {table} ALTER COLUMN "{column}" TYPE TEXT')
            )


async def create_all() -> None:
    # Import models for their side effect of registering on Base.metadata.
    from app import models  # noqa: F401

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await conn.run_sync(_add_missing_columns)


async def drop_all() -> None:
    from app import models  # noqa: F401

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)


async def get_db() -> AsyncIterator[AsyncSession]:
    async with SessionLocal() as session:
        yield session


async def dispose() -> None:
    await engine.dispose()


__all__ = ["Base", "SessionLocal", "create_all", "dispose", "drop_all", "engine", "get_db"]
