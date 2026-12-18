from fastapi import APIRouter, HTTPException
from sqlalchemy import select

from app.dependencies import AppConfig, CurrentUser, DbSession
from app.models import Video
from app.schemas import PlaybackRateUpdate, ProgressReport, ProgressState
from app.services.progress_tracker import (
    build_progress_state,
    mark_completed,
    record_watch_report,
    reset_progress,
)

router = APIRouter(prefix="/api", tags=["api"])


@router.put("/playback-rate")
async def save_playback_rate(
    update: PlaybackRateUpdate, user: CurrentUser, session: DbSession
) -> dict[str, float]:
    user.playback_rate = update.playback_rate
    await session.commit()
    return {"playback_rate": user.playback_rate}


async def _get_video(session: DbSession, youtube_id: str) -> Video:
    video = await session.scalar(select(Video).where(Video.youtube_id == youtube_id))
    if video is None:
        raise HTTPException(status_code=404, detail="Video not found")
    return video


@router.post("/videos/{youtube_id}/progress")
async def report_progress(
    youtube_id: str,
    report: ProgressReport,
    user: CurrentUser,
    session: DbSession,
    settings: AppConfig,
) -> ProgressState:
    video = await _get_video(session, youtube_id)
    progress, is_rejected = await record_watch_report(session, user, video, report, settings)
    return await build_progress_state(
        session, user, video, progress, is_report_rejected=is_rejected
    )


@router.put("/videos/{youtube_id}/completion")
async def complete_video(youtube_id: str, user: CurrentUser, session: DbSession) -> ProgressState:
    video = await _get_video(session, youtube_id)
    progress = await mark_completed(session, user, video)
    return await build_progress_state(session, user, video, progress)


@router.delete("/videos/{youtube_id}/completion")
async def uncomplete_video(youtube_id: str, user: CurrentUser, session: DbSession) -> ProgressState:
    video = await _get_video(session, youtube_id)
    progress = await reset_progress(session, user, video)
    return await build_progress_state(session, user, video, progress)
