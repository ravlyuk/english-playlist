from collections.abc import AsyncIterator
from datetime import UTC, datetime

from sqlalchemy import DateTime, event, text
from sqlalchemy.engine.interfaces import Dialect
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.types import TypeDecorator

from app.config import get_settings


def utc_now() -> datetime:
    return datetime.now(UTC)


class UtcDateTime(TypeDecorator[datetime]):
    """Stores naive UTC in the database and always returns timezone-aware UTC datetimes."""

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("Naive datetimes are not allowed, use timezone-aware values")
        return value.astimezone(UTC).replace(tzinfo=None)

    def process_result_value(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        return value.replace(tzinfo=UTC) if value is not None else None


class Base(DeclarativeBase):
    pass


engine = create_async_engine(get_settings().resolved_database_url)
session_factory = async_sessionmaker(engine, expire_on_commit=False)


if engine.dialect.name == "sqlite":

    @event.listens_for(engine.sync_engine, "connect")
    def _configure_sqlite(dbapi_connection, _connection_record) -> None:  # type: ignore[no-untyped-def]
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


async def get_db_session() -> AsyncIterator[AsyncSession]:
    async with session_factory() as session:
        yield session


async def init_db() -> None:
    from app import models  # noqa: F401  (register mappers)

    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
        await connection.run_sync(_add_missing_columns)


def _add_missing_columns(sync_connection) -> None:  # type: ignore[no-untyped-def]
    """create_all does not alter an existing table, so add columns once they are missing."""
    if sync_connection.dialect.name != "sqlite":
        return
    _ensure_column(sync_connection, "app_settings", "playlist_title", "VARCHAR(500)")
    _ensure_column(sync_connection, "users", "playback_rate", "REAL NOT NULL DEFAULT 1")


def _ensure_column(sync_connection, table: str, column: str, definition: str) -> None:  # type: ignore[no-untyped-def]
    rows = sync_connection.execute(text(f"PRAGMA table_info({table})")).all()
    column_names = {row[1] for row in rows}
    if rows and column not in column_names:
        sync_connection.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {definition}"))
