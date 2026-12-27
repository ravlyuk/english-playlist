import math
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import Select, and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import utc_now
from app.models import User, Video, VideoProgress
from app.services.watch_segments import coverage_ratio

_HISTORY_DAYS = 14


@dataclass(frozen=True, slots=True)
class LessonItem:
    video: Video
    progress: VideoProgress | None

    @property
    def is_completed(self) -> bool:
        return self.progress is not None and self.progress.is_completed

    @property
    def coverage(self) -> float:
        if self.is_completed:
            return 1.0
        if self.progress is None:
            return 0.0
        return coverage_ratio(self.progress.watched_seconds, self.video.duration_seconds)

    @property
    def is_started(self) -> bool:
        return self.progress is not None and self.progress.watched_seconds > 0


@dataclass(frozen=True, slots=True)
class DailyPlan:
    local_date: date
    target: int
    lessons: list[LessonItem]
    debt_lessons: list[LessonItem]
    completed_today: int
    debt: int
    next_lesson: LessonItem | None

    @property
    def is_goal_reached(self) -> bool:
        return self.completed_today >= self.target

    @property
    def goal_ratio(self) -> float:
        return min(self.completed_today / self.target, 1.0)


@dataclass(frozen=True, slots=True)
class DayStat:
    local_date: date
    completed: int
    is_goal_reached: bool


@dataclass(frozen=True, slots=True)
class ProgressOverview:
    total_lessons: int
    completed_lessons: int
    history: list[DayStat]
    estimated_finish: date | None

    @property
    def completion_ratio(self) -> float:
        return self.completed_lessons / self.total_lessons if self.total_lessons else 0.0

    @property
    def remaining_lessons(self) -> int:
        return max(self.total_lessons - self.completed_lessons, 0)


def get_local_day_bounds(timezone_name: str, now: datetime) -> tuple[date, datetime, datetime]:
    """Local calendar date of ``now`` for the user plus its ``[start, end)`` range in UTC."""
    user_timezone = ZoneInfo(timezone_name)
    local_date = now.astimezone(user_timezone).date()
    day_start = datetime.combine(local_date, time.min, tzinfo=user_timezone)
    day_end = datetime.combine(local_date + timedelta(days=1), time.min, tzinfo=user_timezone)
    return local_date, day_start, day_end


def debt_balance(
    daily_completed: Mapping[date, int],
    *,
    start: date,
    today: date,
    quota: int,
) -> int:
    """Lessons owed for days with no study, minus lessons finished above the daily quota.

    Today adds nothing until the day is over. Extra lessons today still pay the debt down.
    The balance never goes below zero.
    """
    debt = 0
    day = start
    while day < today:
        completed = daily_completed.get(day, 0)
        if completed == 0:
            debt += quota
        elif completed > quota:
            debt = max(debt - (completed - quota), 0)
        day += timedelta(days=1)
    extra_today = max(daily_completed.get(today, 0) - quota, 0)
    return max(debt - extra_today, 0)


def estimate_finish_date(
    remaining: int, open_slots_today: int, target: int, today: date
) -> date | None:
    if remaining <= 0:
        return None
    lessons_after_today = max(remaining - open_slots_today, 0)
    return today + timedelta(days=math.ceil(lessons_after_today / target))


def _with_user_progress(statement: Select, user: User) -> Select:
    return statement.outerjoin(
        VideoProgress,
        and_(VideoProgress.video_id == Video.id, VideoProgress.user_id == user.id),
    )


def _to_lessons(rows: Sequence[tuple[Video, VideoProgress | None]]) -> list[LessonItem]:
    return [LessonItem(video=video, progress=progress) for video, progress in rows]


async def get_upcoming_lessons(session: AsyncSession, user: User, limit: int) -> list[LessonItem]:
    """Next unwatched lessons in playlist order, starting from the user's start position."""
    statement = (
        _with_user_progress(select(Video, VideoProgress), user)
        .where(
            Video.is_available,
            Video.position >= user.start_position,
            VideoProgress.completed_at.is_(None),
        )
        .order_by(Video.position)
        .limit(limit)
    )
    return _to_lessons((await session.execute(statement)).all())


async def get_completed_between(
    session: AsyncSession, user: User, start: datetime, end: datetime
) -> list[LessonItem]:
    statement = (
        select(Video, VideoProgress)
        .join(VideoProgress, VideoProgress.video_id == Video.id)
        .where(
            VideoProgress.user_id == user.id,
            VideoProgress.completed_at >= start,
            VideoProgress.completed_at < end,
        )
        .order_by(Video.position)
    )
    return _to_lessons((await session.execute(statement)).all())


async def completion_counts_by_day(session: AsyncSession, user: User) -> Counter[date]:
    user_timezone = ZoneInfo(user.timezone)
    completion_times = await session.scalars(
        select(VideoProgress.completed_at).where(
            VideoProgress.user_id == user.id,
            VideoProgress.completed_at.is_not(None),
        )
    )
    return Counter(
        moment.astimezone(user_timezone).date() for moment in completion_times if moment is not None
    )


async def get_debt_balance(session: AsyncSession, user: User) -> int:
    today = utc_now().astimezone(ZoneInfo(user.timezone)).date()
    start = user.created_at.astimezone(ZoneInfo(user.timezone)).date()
    return debt_balance(
        await completion_counts_by_day(session, user),
        start=start,
        today=today,
        quota=user.lessons_per_day,
    )


async def count_completed_today(session: AsyncSession, user: User) -> int:
    _, day_start, day_end = get_local_day_bounds(user.timezone, utc_now())
    return (
        await session.scalar(
            select(func.count(VideoProgress.id)).where(
                VideoProgress.user_id == user.id,
                VideoProgress.completed_at >= day_start,
                VideoProgress.completed_at < day_end,
            )
        )
        or 0
    )


async def build_daily_plan(session: AsyncSession, user: User) -> DailyPlan:
    """Today's lessons = lessons finished today + the next unwatched ones up to the daily target."""
    local_date, day_start, day_end = get_local_day_bounds(user.timezone, utc_now())
    completed_today = await get_completed_between(session, user, day_start, day_end)
    debt = await get_debt_balance(session, user)
    open_slots = max(user.lessons_per_day - len(completed_today), 0)
    upcoming = await get_upcoming_lessons(session, user, limit=max(open_slots + debt, 1))

    planned_upcoming = upcoming[:open_slots]
    lessons = sorted([*completed_today, *planned_upcoming], key=lambda item: item.video.position)
    return DailyPlan(
        local_date=local_date,
        target=user.lessons_per_day,
        lessons=lessons,
        debt_lessons=upcoming[open_slots : open_slots + debt],
        completed_today=len(completed_today),
        debt=debt,
        next_lesson=upcoming[0] if upcoming else None,
    )


async def build_progress_overview(session: AsyncSession, user: User) -> ProgressOverview:
    total_lessons = (
        await session.scalar(select(func.count(Video.id)).where(Video.is_available)) or 0
    )
    completed_lessons = (
        await session.scalar(
            _with_user_progress(select(func.count(Video.id)), user).where(
                Video.is_available,
                or_(Video.position < user.start_position, VideoProgress.completed_at.is_not(None)),
            )
        )
        or 0
    )

    now = utc_now()
    user_timezone = ZoneInfo(user.timezone)
    today = now.astimezone(user_timezone).date()
    completion_times = await session.scalars(
        select(VideoProgress.completed_at).where(
            VideoProgress.user_id == user.id,
            VideoProgress.completed_at >= now - timedelta(days=_HISTORY_DAYS + 1),
        )
    )
    daily_completed = Counter(
        moment.astimezone(user_timezone).date() for moment in completion_times
    )

    history = [
        DayStat(
            local_date=day,
            completed=daily_completed.get(day, 0),
            is_goal_reached=daily_completed.get(day, 0) >= user.lessons_per_day,
        )
        for day in (today - timedelta(days=offset) for offset in reversed(range(_HISTORY_DAYS)))
    ]
    open_slots_today = max(user.lessons_per_day - daily_completed.get(today, 0), 0)
    return ProgressOverview(
        total_lessons=total_lessons,
        completed_lessons=completed_lessons,
        history=history,
        estimated_finish=estimate_finish_date(
            total_lessons - completed_lessons, open_slots_today, user.lessons_per_day, today
        ),
    )
