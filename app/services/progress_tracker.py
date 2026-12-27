from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.database import utc_now
from app.models import CompletionMethod, User, Video, VideoProgress
from app.schemas import ProgressReport, ProgressState
from app.services.daily_plan import count_completed_today, get_debt_balance
from app.services.watch_segments import (
    close_finished_tail,
    coverage_ratio,
    covered_seconds,
    merge_segments,
    normalize_segments,
)

# Network jitter allowance on top of "wall-clock time x max playback rate".
_REPORT_SLACK_SECONDS = 5.0


async def get_progress(session: AsyncSession, user: User, video: Video) -> VideoProgress | None:
    return await session.scalar(
        select(VideoProgress).where(
            VideoProgress.user_id == user.id, VideoProgress.video_id == video.id
        )
    )


async def get_or_create_progress(session: AsyncSession, user: User, video: Video) -> VideoProgress:
    progress = await get_progress(session, user, video)
    if progress is None:
        progress = VideoProgress(user_id=user.id, video_id=video.id, segments=[])
        session.add(progress)
        await session.flush()
    return progress


async def open_watch_session(session: AsyncSession, user: User, video: Video) -> VideoProgress:
    """Called when the player page opens: later reports must fit into real time since now."""
    progress = await get_or_create_progress(session, user, video)
    progress.last_report_at = utc_now()
    _store_finished_tail(progress, video)
    await session.commit()
    return progress


def _effective_duration(video: Video, reported_duration: float | None) -> float | None:
    return float(video.duration_seconds) if video.duration_seconds else reported_duration


def _store_finished_tail(progress: VideoProgress, video: Video) -> None:
    """Persist a start-to-end watch that stopped a few seconds short of the catalog duration."""
    duration = _effective_duration(video, None)
    finished = close_finished_tail(normalize_segments(progress.segments or [], duration), duration)
    watched = covered_seconds(finished)
    if watched <= progress.watched_seconds + 1e-9:
        return
    progress.segments = [[start, end] for start, end in finished]
    progress.watched_seconds = watched


async def record_watch_report(
    session: AsyncSession, user: User, video: Video, report: ProgressReport, settings: Settings
) -> tuple[VideoProgress, bool]:
    """Merge newly played segments into the stored coverage.

    Returns the progress and whether the report was rejected as implausible (more unique
    seconds claimed than could have been played since the previous report).
    """
    progress = await get_or_create_progress(session, user, video)
    if video.duration_seconds is None and report.duration:
        video.duration_seconds = round(report.duration)
    duration = _effective_duration(video, report.duration)

    now = utc_now()
    previous_segments = normalize_segments(progress.segments or [], duration)
    incoming_segments = normalize_segments(report.segments, duration)
    merged_segments = merge_segments([*previous_segments, *incoming_segments])
    watched_seconds = round(sum(end - start for start, end in merged_segments), 1)

    reference_time = progress.last_report_at or now
    elapsed_seconds = max((now - reference_time).total_seconds(), 0.0)
    allowed_gain = elapsed_seconds * settings.max_playback_rate + _REPORT_SLACK_SECONDS
    is_rejected = watched_seconds - progress.watched_seconds > allowed_gain

    if duration:
        progress.last_position = min(report.position, duration)
    if not is_rejected:
        finished = close_finished_tail(merged_segments, duration)
        progress.segments = [[start, end] for start, end in finished]
        progress.watched_seconds = covered_seconds(finished)
        progress.last_report_at = now
        watched_seconds = progress.watched_seconds
        has_reached_threshold = (
            coverage_ratio(watched_seconds, duration) >= settings.completion_threshold
        )
        if has_reached_threshold and not progress.is_completed:
            progress.completed_at = now
            progress.completion_method = CompletionMethod.AUTO

    await session.commit()
    return progress, is_rejected


async def mark_completed(session: AsyncSession, user: User, video: Video) -> VideoProgress:
    progress = await get_or_create_progress(session, user, video)
    if not progress.is_completed:
        progress.completed_at = utc_now()
        progress.completion_method = CompletionMethod.MANUAL
    await session.commit()
    return progress


async def reset_progress(session: AsyncSession, user: User, video: Video) -> VideoProgress:
    progress = await get_or_create_progress(session, user, video)
    progress.completed_at = None
    progress.completion_method = None
    progress.segments = []
    progress.watched_seconds = 0.0
    progress.last_position = 0.0
    progress.last_report_at = utc_now()
    await session.commit()
    return progress


async def build_progress_state(
    session: AsyncSession,
    user: User,
    video: Video,
    progress: VideoProgress | None,
    *,
    is_report_rejected: bool = False,
) -> ProgressState:
    duration = _effective_duration(video, None)
    if progress is not None:
        _store_finished_tail(progress, video)
    watched_seconds = progress.watched_seconds if progress else 0.0
    is_completed = progress is not None and progress.is_completed
    completed_today = await count_completed_today(session, user)
    debt = await get_debt_balance(session, user)
    return ProgressState(
        youtube_id=video.youtube_id,
        watched_seconds=watched_seconds,
        duration=duration,
        coverage=1.0 if is_completed else coverage_ratio(watched_seconds, duration),
        segments=[(start, end) for start, end in (progress.segments if progress else [])],
        is_completed=is_completed,
        completion_method=progress.completion_method if progress else None,
        is_report_rejected=is_report_rejected,
        today_completed=completed_today,
        today_target=user.lessons_per_day,
        is_goal_reached=completed_today >= user.lessons_per_day,
        debt=debt,
    )
