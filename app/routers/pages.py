import math
from typing import Annotated
from zoneinfo import available_timezones

from fastapi import APIRouter, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from pydantic import ValidationError
from sqlalchemy import func, select

from app.config import get_settings
from app.dependencies import CurrentUser, DbSession
from app.models import Video, VideoProgress
from app.schemas import PasswordChangeForm, PlaylistUrlForm, UserSettingsForm
from app.security import hash_password, verify_password
from app.services.app_settings import get_app_settings
from app.services.daily_plan import (
    LessonItem,
    build_daily_plan,
    build_progress_overview,
    get_upcoming_lessons,
)
from app.services.playlist_sync import is_sync_running, start_background_sync
from app.services.progress_tracker import build_progress_state, open_watch_session
from app.services.watch_segments import find_first_gap
from app.templating import format_validation_errors, render

router = APIRouter(tags=["pages"])

_LESSONS_PAGE_SIZE = 50
_RESUME_MIN_SECONDS = 10
_RESUME_REWIND_SECONDS = 3
_RESUME_TAIL_SECONDS = 20
_TIMEZONES = sorted(available_timezones())


async def _count_videos(session: DbSession) -> int:
    return await session.scalar(select(func.count(Video.id)).where(Video.is_available)) or 0


@router.get("/", response_class=HTMLResponse)
async def today_page(request: Request, user: CurrentUser, session: DbSession) -> Response:
    plan = await build_daily_plan(session, user)
    overview = await build_progress_overview(session, user)
    app_settings = await get_app_settings(session)
    return render(
        request,
        "today.html",
        {
            "user": user,
            "active_tab": "today",
            "plan": plan,
            "overview": overview,
            "playlist_title": app_settings.playlist_title,
            "is_sync_running": is_sync_running(),
            "sync_error": app_settings.last_sync_error,
        },
    )


def _resume_position(lesson: LessonItem) -> float:
    """Resume at the first unwatched moment, so skipped parts are never left behind."""
    progress = lesson.progress
    if progress is None or progress.is_completed:
        return 0
    resume_at = find_first_gap(progress.segments or [])
    duration = lesson.video.duration_seconds or 0
    is_near_end = bool(duration) and resume_at > duration - _RESUME_TAIL_SECONDS
    if resume_at < _RESUME_MIN_SECONDS or is_near_end:
        return 0
    return max(resume_at - _RESUME_REWIND_SECONDS, 0)


@router.get("/watch/{youtube_id}", response_class=HTMLResponse)
async def watch_page(
    request: Request, youtube_id: str, user: CurrentUser, session: DbSession
) -> Response:
    video = await session.scalar(select(Video).where(Video.youtube_id == youtube_id))
    if video is None:
        raise HTTPException(status_code=404, detail="Урок не знайдено")

    progress = await open_watch_session(session, user, video)
    lesson = LessonItem(video=video, progress=progress)
    state = await build_progress_state(session, user, video, progress)
    upcoming = await get_upcoming_lessons(session, user, limit=2)
    next_lesson = next((item for item in upcoming if item.video.id != video.id), None)
    settings = get_settings()
    return render(
        request,
        "watch.html",
        {
            "user": user,
            "active_tab": "today",
            "lesson": lesson,
            "next_lesson": next_lesson,
            "total_lessons": await _count_videos(session),
            "state": state,
            "player_config": {
                "youtubeId": video.youtube_id,
                "startAt": _resume_position(lesson),
                "threshold": settings.completion_threshold,
                "playbackRate": user.playback_rate,
                "progressUrl": f"/api/videos/{video.youtube_id}/progress",
                "completionUrl": f"/api/videos/{video.youtube_id}/completion",
                "nextLessonUrl": f"/watch/{next_lesson.video.youtube_id}" if next_lesson else None,
                "state": state.model_dump(),
            },
        },
    )


@router.get("/lessons", response_class=HTMLResponse)
async def lessons_page(
    request: Request,
    user: CurrentUser,
    session: DbSession,
    page: Annotated[int | None, Query(ge=1)] = None,
    jump: Annotated[int | None, Query(ge=1)] = None,
) -> Response:
    total_lessons = await _count_videos(session)
    pages_count = max(math.ceil(total_lessons / _LESSONS_PAGE_SIZE), 1)
    upcoming = await get_upcoming_lessons(session, user, limit=1)
    next_position = upcoming[0].video.position if upcoming else None
    focus_position = jump or next_position or 1
    current_page = min(page or math.ceil(focus_position / _LESSONS_PAGE_SIZE), pages_count)

    rows = await session.execute(
        select(Video, VideoProgress)
        .outerjoin(
            VideoProgress,
            (VideoProgress.video_id == Video.id) & (VideoProgress.user_id == user.id),
        )
        .where(Video.is_available)
        .order_by(Video.position)
        .offset((current_page - 1) * _LESSONS_PAGE_SIZE)
        .limit(_LESSONS_PAGE_SIZE)
    )
    lessons = [LessonItem(video=video, progress=progress) for video, progress in rows.all()]
    return render(
        request,
        "lessons.html",
        {
            "user": user,
            "active_tab": "lessons",
            "lessons": lessons,
            "current_page": current_page,
            "pages_count": pages_count,
            "total_lessons": total_lessons,
            "next_position": next_position,
            "focus_position": jump or next_position,
        },
    )


async def _settings_context(
    user: CurrentUser, session: DbSession, **extra: object
) -> dict[str, object]:
    return {
        "user": user,
        "active_tab": "settings",
        "timezones": _TIMEZONES,
        "app_settings": await get_app_settings(session),
        "total_lessons": await _count_videos(session),
        "is_sync_running": is_sync_running(),
        **extra,
    }


@router.get("/settings", response_class=HTMLResponse)
async def settings_page(
    request: Request, user: CurrentUser, session: DbSession, welcome: bool = False
) -> Response:
    context = await _settings_context(user, session, is_welcome=welcome)
    return render(request, "settings.html", context)


@router.post("/settings", response_class=HTMLResponse)
async def save_settings(
    request: Request,
    user: CurrentUser,
    session: DbSession,
    lessons_per_day: Annotated[str, Form()],
    start_position: Annotated[str, Form()],
    timezone: Annotated[str, Form()],
    playback_rate: Annotated[str, Form()] = "",
) -> Response:
    try:
        form = UserSettingsForm(
            lessons_per_day=lessons_per_day,  # type: ignore[arg-type]
            start_position=start_position,  # type: ignore[arg-type]
            timezone=timezone,
            playback_rate=playback_rate,  # type: ignore[arg-type]
        )
    except ValidationError as error:
        context = await _settings_context(user, session, errors=format_validation_errors(error))
        return render(request, "settings.html", context, status_code=400)

    user.lessons_per_day = form.lessons_per_day
    user.start_position = form.start_position
    user.timezone = form.timezone
    if form.playback_rate is not None:
        user.playback_rate = form.playback_rate
    await session.commit()
    return RedirectResponse("/settings?notice=settings_saved", status_code=303)


@router.post("/settings/password", response_class=HTMLResponse)
async def change_password(
    request: Request,
    user: CurrentUser,
    session: DbSession,
    current_password: Annotated[str, Form()],
    new_password: Annotated[str, Form()],
    new_password_confirm: Annotated[str, Form()],
) -> Response:
    errors: list[str] = []
    try:
        form = PasswordChangeForm(
            current_password=current_password,
            new_password=new_password,
            new_password_confirm=new_password_confirm,
        )
        if not verify_password(form.current_password, user.password_hash):
            errors.append("Поточний пароль невірний")
    except ValidationError as error:
        errors = format_validation_errors(error)

    if errors:
        context = await _settings_context(user, session, password_errors=errors)
        return render(request, "settings.html", context, status_code=400)

    user.password_hash = hash_password(form.new_password)
    await session.commit()
    return RedirectResponse("/settings?notice=password_changed", status_code=303)


@router.post("/settings/playlist", response_class=HTMLResponse)
async def save_playlist(
    request: Request,
    user: CurrentUser,
    session: DbSession,
    playlist_url: Annotated[str, Form()],
) -> Response:
    try:
        form = PlaylistUrlForm(playlist_url=playlist_url.strip())
    except ValidationError as error:
        context = await _settings_context(
            user, session, playlist_errors=format_validation_errors(error)
        )
        return render(request, "settings.html", context, status_code=400)

    app_settings = await get_app_settings(session)
    is_playlist_changed = app_settings.playlist_url != form.playlist_url
    app_settings.playlist_url = form.playlist_url
    await session.commit()
    if is_playlist_changed:
        start_background_sync()
    return RedirectResponse("/settings?notice=settings_saved", status_code=303)


@router.post("/settings/sync")
async def trigger_sync(user: CurrentUser) -> RedirectResponse:
    if is_sync_running():
        return RedirectResponse("/settings?notice=sync_running", status_code=303)
    start_background_sync()
    return RedirectResponse("/settings?notice=sync_started", status_code=303)
