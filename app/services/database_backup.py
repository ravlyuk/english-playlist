import asyncio
import logging
import os
import sqlite3
import tempfile
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from enum import StrEnum
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

from app.config import Settings, get_settings
from app.database import utc_now

logger = logging.getLogger(__name__)

_CHECK_INTERVAL_SECONDS = 60
_RETRY_SECONDS = 15 * 60
_SLOT_FILENAME = ".last_backup_slot"
_SQLITE_PREFIXES = ("sqlite+aiosqlite:///", "sqlite:///")

SnapshotUpload = Callable[[Path, str, str], Awaitable[None]]


class BackupStatus(StrEnum):
    DISABLED = "disabled"
    SKIPPED = "skipped"
    SENT = "sent"


class TelegramBackupError(RuntimeError):
    pass


def sqlite_database_path(database_url: str) -> Path | None:
    for prefix in _SQLITE_PREFIXES:
        if not database_url.startswith(prefix):
            continue
        raw_path = database_url.removeprefix(prefix)
        if not raw_path or raw_path.startswith(":memory:"):
            return None
        return Path(raw_path)
    return None


def current_backup_slot(now: datetime, timezone_name: str, hour: int) -> datetime:
    """The most recent local backup time that has already arrived."""
    local_now = now.astimezone(ZoneInfo(timezone_name))
    slot = local_now.replace(hour=hour, minute=0, second=0, microsecond=0)
    if local_now < slot:
        slot -= timedelta(days=1)
    return slot


def is_backup_due(
    now: datetime,
    last_slot: datetime | None,
    timezone_name: str,
    hour: int,
) -> bool:
    """True once today's slot has opened and that slot has not been sent yet.

    Before the first success, nothing is sent prior to the backup hour.
    After a failure, retries continue through the night until the snapshot goes out.
    """
    slot = current_backup_slot(now, timezone_name, hour)
    if last_slot is None:
        local_now = now.astimezone(ZoneInfo(timezone_name))
        opened_today = local_now.replace(hour=hour, minute=0, second=0, microsecond=0)
        return local_now >= opened_today
    return last_slot < slot


def read_last_backup_slot(path: Path) -> datetime | None:
    try:
        raw = path.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return None
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        logger.warning("Ignoring unreadable backup marker %s", path.name)
        return None
    if parsed.tzinfo is None:
        return None
    return parsed


def write_last_backup_slot(path: Path, slot: datetime) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(slot.isoformat(), encoding="utf-8")
    temporary.chmod(0o600)
    temporary.replace(path)


def temporary_snapshot_path(directory: Path) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    descriptor, raw_name = tempfile.mkstemp(prefix=".backup-", suffix=".db", dir=directory)
    os.close(descriptor)
    return Path(raw_name)


def create_sqlite_snapshot(source: Path, destination: Path) -> None:
    """Copy a live SQLite database, including pages that are still in the WAL."""
    if not source.is_file():
        raise FileNotFoundError(source)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.unlink(missing_ok=True)
    with (
        sqlite3.connect(source, timeout=30) as source_connection,
        sqlite3.connect(destination) as destination_connection,
    ):
        source_connection.backup(destination_connection)
        integrity = destination_connection.execute("PRAGMA integrity_check").fetchone()
    if integrity != ("ok",):
        destination.unlink(missing_ok=True)
        raise RuntimeError("SQLite snapshot failed the integrity check")
    destination.chmod(0o600)


def snapshot_filename(slot: datetime, timezone_name: str) -> str:
    local_slot = slot.astimezone(ZoneInfo(timezone_name))
    return f"english-playlist-{local_slot:%Y-%m-%d}.db"


def snapshot_caption(now: datetime, timezone_name: str) -> str:
    local_now = now.astimezone(ZoneInfo(timezone_name))
    return f"Знімок бази · {local_now:%Y-%m-%d %H:%M} ({timezone_name})"


async def send_snapshot_to_telegram(
    token: str,
    chat_id: str,
    snapshot: Path,
    filename: str,
    caption: str,
) -> None:
    document = await asyncio.to_thread(snapshot.read_bytes)
    timeout = httpx.Timeout(60.0, connect=10.0)
    async with httpx.AsyncClient(timeout=timeout) as client:
        response = await client.post(
            f"https://api.telegram.org/bot{token}/sendDocument",
            data={"chat_id": chat_id, "caption": caption, "disable_notification": "true"},
            files={"document": (filename, document, "application/octet-stream")},
        )
    try:
        payload = response.json()
    except ValueError:
        payload = {}
    if response.status_code != 200 or not payload.get("ok"):
        description = payload.get("description") or str(response.status_code)
        raise TelegramBackupError(str(description))


async def run_backup_if_due(
    now: datetime,
    settings: Settings,
    upload: SnapshotUpload | None = None,
) -> BackupStatus:
    token = settings.telegram_bot_token
    chat_id = settings.telegram_chat_id
    if token is None or chat_id is None:
        return BackupStatus.DISABLED
    database_path = sqlite_database_path(settings.resolved_database_url)
    if database_path is None:
        return BackupStatus.DISABLED

    marker = settings.data_dir / _SLOT_FILENAME
    timezone_name = settings.backup_timezone
    slot = current_backup_slot(now, timezone_name, settings.backup_hour)
    last_slot = read_last_backup_slot(marker)
    if not is_backup_due(now, last_slot, timezone_name, settings.backup_hour):
        return BackupStatus.SKIPPED

    snapshot = await asyncio.to_thread(temporary_snapshot_path, settings.data_dir)
    filename = snapshot_filename(slot, settings.backup_timezone)
    caption = snapshot_caption(now, settings.backup_timezone)
    try:
        await asyncio.to_thread(create_sqlite_snapshot, database_path, snapshot)
        if upload is None:
            await send_snapshot_to_telegram(token, chat_id, snapshot, filename, caption)
        else:
            await upload(snapshot, filename, caption)
        write_last_backup_slot(marker, slot)
    finally:
        await asyncio.to_thread(snapshot.unlink, missing_ok=True)
    return BackupStatus.SENT


async def keep_database_backed_up() -> None:
    """Send one SQLite snapshot per local day. Retries after a failed upload."""
    settings = get_settings()
    if settings.telegram_bot_token is None or settings.telegram_chat_id is None:
        logger.info("Database backup is off until the Telegram token and chat id are set")
        return
    while True:
        try:
            status = await run_backup_if_due(utc_now(), settings)
        except Exception:
            logger.exception("Database backup failed; retrying in 15 minutes")
            await asyncio.sleep(_RETRY_SECONDS)
            continue
        if status is BackupStatus.DISABLED:
            logger.info("Database backup stopped because the database is not a SQLite file")
            return
        if status is BackupStatus.SENT:
            logger.info("Database snapshot sent to Telegram")
        await asyncio.sleep(_CHECK_INTERVAL_SECONDS)
