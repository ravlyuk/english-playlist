import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from app.config import Settings
from app.services.database_backup import (
    TelegramBackupError,
    create_sqlite_snapshot,
    current_backup_slot,
    is_backup_due,
    run_backup_if_due,
)

BANGKOK = ZoneInfo("Asia/Bangkok")
HOUR = 4


def _at(hour: int, minute: int = 0) -> datetime:
    """19 December 2026 in Bangkok, expressed in UTC."""
    local = datetime(2026, 12, 19, hour, minute, tzinfo=BANGKOK)
    return local.astimezone(UTC)


def test_slot_before_four_is_the_previous_morning() -> None:
    slot = current_backup_slot(_at(3, 59), "Asia/Bangkok", HOUR)
    assert slot == datetime(2026, 12, 18, 4, 0, tzinfo=BANGKOK)


def test_slot_opens_at_four() -> None:
    slot = current_backup_slot(_at(4, 0), "Asia/Bangkok", HOUR)
    assert slot == datetime(2026, 12, 19, 4, 0, tzinfo=BANGKOK)


def test_first_backup_waits_until_four() -> None:
    assert is_backup_due(_at(3, 59), None, "Asia/Bangkok", HOUR) is False
    assert is_backup_due(_at(4, 0), None, "Asia/Bangkok", HOUR) is True


def test_a_failed_slot_stays_due_overnight() -> None:
    last_success = datetime(2026, 12, 17, 4, 0, tzinfo=BANGKOK)
    assert is_backup_due(_at(2, 0), last_success, "Asia/Bangkok", HOUR) is True


def test_a_sent_slot_is_not_due_again() -> None:
    sent = datetime(2026, 12, 19, 4, 0, tzinfo=BANGKOK)
    assert is_backup_due(_at(18, 0), sent, "Asia/Bangkok", HOUR) is False


def test_snapshot_includes_wal_pages_and_leaves_the_secret(tmp_path: Path) -> None:
    source = tmp_path / "app.db"
    secret = tmp_path / ".secret_key"
    secret.write_text("super-secret-session-key-value", encoding="utf-8")
    with sqlite3.connect(source) as connection:
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("CREATE TABLE notes (body TEXT)")
        connection.execute("INSERT INTO notes (body) VALUES ('lesson')")
        connection.commit()
        connection.execute("INSERT INTO notes (body) VALUES ('later')")
        connection.commit()
        snapshot = tmp_path / "snap.db"
        create_sqlite_snapshot(source, snapshot)
    copied = sqlite3.connect(snapshot)
    rows = copied.execute("SELECT body FROM notes ORDER BY rowid").fetchall()
    copied.close()
    assert rows == [("lesson",), ("later",)]
    assert b"super-secret-session-key-value" not in snapshot.read_bytes()


def _settings(tmp_path: Path, database: Path) -> Settings:
    return Settings(
        data_dir=tmp_path,
        database_url=f"sqlite+aiosqlite:///{database}",
        telegram_bot_token="token",
        telegram_chat_id="-100123",
        backup_timezone="Asia/Bangkok",
        backup_hour=HOUR,
    )


def _seed(database: Path) -> None:
    with sqlite3.connect(database) as connection:
        connection.execute("CREATE TABLE notes (body TEXT)")
        connection.execute("INSERT INTO notes (body) VALUES ('kept')")


def _read(path: Path) -> bytes:
    return path.read_bytes()


def _exists(path: Path) -> bool:
    return path.exists()


def _leftover_snapshots(directory: Path) -> list[Path]:
    return list(directory.glob(".backup-*.db"))


@pytest.mark.asyncio
async def test_due_backup_is_uploaded_once(tmp_path: Path) -> None:
    database = tmp_path / "app.db"
    _seed(database)
    settings = _settings(tmp_path, database)
    uploads: list[tuple[str, str, bytes]] = []

    async def upload(path: Path, filename: str, caption: str) -> None:
        uploads.append((filename, caption, _read(path)))

    status = await run_backup_if_due(_at(4, 2), settings, upload)
    assert status == "sent"
    assert uploads[0][0] == "english-playlist-2026-12-19.db"
    assert "2026-12-19 04:02" in uploads[0][1]
    assert _leftover_snapshots(tmp_path) == []

    again = await run_backup_if_due(_at(5, 0), settings, upload)
    assert again == "skipped"
    assert len(uploads) == 1


@pytest.mark.asyncio
async def test_failed_upload_is_retried(tmp_path: Path) -> None:
    database = tmp_path / "app.db"
    _seed(database)
    settings = _settings(tmp_path, database)
    attempts = 0

    async def upload(path: Path, filename: str, caption: str) -> None:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise TelegramBackupError("timeout")

    with pytest.raises(TelegramBackupError):
        await run_backup_if_due(_at(4, 0), settings, upload)
    assert not _exists(tmp_path / ".last_backup_slot")

    status = await run_backup_if_due(_at(4, 20), settings, upload)
    assert status == "sent"
    assert attempts == 2


@pytest.mark.asyncio
async def test_backup_stays_off_without_telegram(tmp_path: Path) -> None:
    database = tmp_path / "app.db"
    _seed(database)
    settings = Settings(
        data_dir=tmp_path,
        database_url=f"sqlite+aiosqlite:///{database}",
        backup_timezone="Asia/Bangkok",
        backup_hour=HOUR,
    )
    status = await run_backup_if_due(_at(4, 0), settings, upload=None)
    assert status == "disabled"
    assert not _exists(tmp_path / ".last_backup_slot")
