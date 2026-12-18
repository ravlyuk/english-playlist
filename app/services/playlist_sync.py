import asyncio
import logging
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from yt_dlp import YoutubeDL

from app.config import get_settings
from app.database import session_factory, utc_now
from app.models import Video
from app.services.app_settings import get_app_settings
from app.services.lesson_titles import readable_title

logger = logging.getLogger(__name__)

_UNAVAILABLE_TITLES = frozenset({"[Private video]", "[Deleted video]"})
_SYNC_CHECK_INTERVAL_SECONDS = 30 * 60
_sync_lock = asyncio.Lock()


class PlaylistSyncError(RuntimeError):
    pass


class PlaylistEntry(BaseModel):
    youtube_id: str
    title: str
    duration_seconds: int | None
    is_available: bool


@dataclass(frozen=True, slots=True)
class PlaylistSnapshot:
    title: str
    entries: list[PlaylistEntry]


@dataclass(frozen=True, slots=True)
class SyncResult:
    total: int
    added: int
    updated: int
    removed: int
    title: str


def _to_playlist_entry(raw_entry: dict[str, Any]) -> PlaylistEntry | None:
    youtube_id = raw_entry.get("id")
    if not youtube_id:
        return None
    title = raw_entry.get("title") or youtube_id
    duration = raw_entry.get("duration")
    return PlaylistEntry(
        youtube_id=youtube_id,
        title=title,
        duration_seconds=int(duration) if duration else None,
        is_available=title not in _UNAVAILABLE_TITLES,
    )


def fetch_playlist(playlist_url: str) -> PlaylistSnapshot:
    """Blocking network call: extract playlist metadata without downloading videos."""
    options = {
        "extract_flat": "in_playlist",
        "skip_download": True,
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
    }
    with YoutubeDL(options) as downloader:  # type: ignore[arg-type]
        info = downloader.extract_info(playlist_url, download=False)
    raw_entries = (info or {}).get("entries") or []
    entries = [entry for raw in raw_entries if raw and (entry := _to_playlist_entry(raw))]
    title = readable_title(str((info or {}).get("title") or ""))
    return PlaylistSnapshot(title=title, entries=entries)


async def sync_playlist(session: AsyncSession, playlist_url: str) -> SyncResult:
    snapshot = await asyncio.to_thread(fetch_playlist, playlist_url)
    entries = snapshot.entries
    if not entries:
        raise PlaylistSyncError("Плейлист порожній або недоступний")

    existing_videos = {video.youtube_id: video for video in await session.scalars(select(Video))}
    seen_ids: set[str] = set()
    position = added = updated = 0
    synced_at = utc_now()

    for entry in entries:
        if entry.youtube_id in seen_ids:
            continue
        seen_ids.add(entry.youtube_id)
        video = existing_videos.get(entry.youtube_id)
        if not entry.is_available:
            if video is not None:
                video.is_available = False
            continue

        position += 1
        if video is None:
            session.add(
                Video(
                    youtube_id=entry.youtube_id,
                    position=position,
                    title=entry.title,
                    duration_seconds=entry.duration_seconds,
                    synced_at=synced_at,
                )
            )
            added += 1
            continue

        has_changed = (video.position, video.title, video.is_available) != (
            position,
            entry.title,
            True,
        )
        video.position = position
        video.title = entry.title
        video.duration_seconds = entry.duration_seconds or video.duration_seconds
        video.is_available = True
        video.synced_at = synced_at
        updated += int(has_changed)

    removed_videos = [v for v in existing_videos.values() if v.youtube_id not in seen_ids]
    for video in removed_videos:
        video.is_available = False

    await session.commit()
    return SyncResult(
        total=position,
        added=added,
        updated=updated,
        removed=len(removed_videos),
        title=snapshot.title,
    )


async def run_playlist_sync() -> SyncResult:
    """Sync the configured playlist and record the outcome in app settings."""
    async with _sync_lock, session_factory() as session:
        app_settings = await get_app_settings(session)
        try:
            result = await sync_playlist(session, app_settings.playlist_url)
        except Exception as error:
            await session.rollback()
            app_settings = await get_app_settings(session)
            app_settings.last_sync_error = str(error)[:1000]
            await session.commit()
            logger.exception("Playlist sync failed")
            raise
        app_settings.last_synced_at = utc_now()
        app_settings.last_sync_error = None
        if result.title:
            app_settings.playlist_title = result.title
        await session.commit()
        logger.info("Playlist synced: %s", result)
        return result


def is_sync_running() -> bool:
    return _sync_lock.locked()


_background_tasks: set[asyncio.Task[object]] = set()


def start_background_sync() -> None:
    """Run a playlist sync without blocking the request that triggered it."""
    task = asyncio.create_task(run_playlist_sync())
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)


async def _is_sync_due() -> bool:
    async with session_factory() as session:
        videos_count = await session.scalar(select(func.count()).select_from(Video))
        app_settings = await get_app_settings(session)
    if not videos_count or app_settings.last_synced_at is None or not app_settings.playlist_title:
        return True
    interval = timedelta(hours=get_settings().playlist_sync_interval_hours)
    return utc_now() - app_settings.last_synced_at >= interval


async def keep_playlist_synced() -> None:
    """Background loop: sync on first start and then periodically to pick up new lessons."""
    while True:
        try:
            if await _is_sync_due():
                await run_playlist_sync()
        except Exception:
            logger.warning("Scheduled playlist sync failed, will retry later")
        await asyncio.sleep(_SYNC_CHECK_INTERVAL_SECONDS)
