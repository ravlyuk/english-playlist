from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.database import session_factory
from app.models import User
from app.services import daily_plan, progress_tracker
from tests.conftest import VIDEO_DURATION_SECONDS


class FrozenClock:
    def __init__(self) -> None:
        self.now = datetime.now(UTC).replace(hour=3, minute=0)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> FrozenClock:
    frozen_clock = FrozenClock()
    monkeypatch.setattr(progress_tracker, "utc_now", frozen_clock)
    monkeypatch.setattr(daily_plan, "utc_now", frozen_clock)
    return frozen_clock


async def _report(client: AsyncClient, youtube_id: str, segments: list[list[float]]) -> dict:
    response = await client.post(
        f"/api/videos/{youtube_id}/progress",
        json={"segments": segments, "position": segments[-1][1] if segments else 0},
    )
    assert response.status_code == 200
    return response.json()


async def test_pages_require_login(client: AsyncClient) -> None:
    response = await client.get("/")
    assert response.status_code == 303
    assert response.headers["location"].startswith("/login")
    api_response = await client.post("/api/videos/video00001/progress", json={})
    assert api_response.status_code == 401


async def test_playlist_lives_in_settings(client: AsyncClient) -> None:
    register = await client.post(
        "/register",
        data={"username": "boss", "password": "password1", "password_confirm": "password1"},
    )
    assert register.status_code == 303
    settings = await client.get("/settings")
    assert settings.status_code == 200
    assert "PLD6SPjEPomaustGSgYNsn3V62BTQeH85X" in settings.text
    assert "Адмінка" not in settings.text
    assert (await client.get("/admin")).status_code == 404

    saved = await client.post(
        "/settings/playlist",
        data={
            "playlist_url": "https://www.youtube.com/playlist?list=PLD6SPjEPomaustGSgYNsn3V62BTQeH85X"
        },
    )
    assert saved.status_code == 303
    invalid = await client.post("/settings/playlist", data={"playlist_url": "https://example.com"})
    assert invalid.status_code == 400

    await client.post("/logout")
    bad_login = await client.post("/login", data={"username": "boss", "password": "wrong-pass"})
    assert bad_login.status_code == 401
    good_login = await client.post("/login", data={"username": "BOSS", "password": "password1"})
    assert good_login.status_code == 303


async def test_register_validation_errors_are_rendered(client: AsyncClient) -> None:
    response = await client.post(
        "/register",
        data={"username": "ab", "password": "short", "password_confirm": "other"},
    )
    assert response.status_code == 400
    assert "Логін" in response.text


async def test_playback_rate_is_saved_and_used_for_every_lesson(
    logged_in_client: AsyncClient,
) -> None:
    saved = await logged_in_client.put("/api/playback-rate", json={"playback_rate": 1.3})
    assert saved.status_code == 200
    assert saved.json()["playback_rate"] == pytest.approx(1.3)

    lesson = await logged_in_client.get("/watch/video00002")
    assert '"playbackRate": 1.3' in lesson.text
    assert 'data-rate="1.3"' in lesson.text

    settings = await logged_in_client.post(
        "/settings",
        data={
            "lessons_per_day": "3",
            "start_position": "1",
            "timezone": "Asia/Bangkok",
            "playback_rate": "1.5",
        },
    )
    assert settings.status_code == 303
    page = await logged_in_client.get("/settings")
    assert 'data-rate="1.5"' in page.text
    assert 'name="playback_rate" value="1.5"' in page.text

    rejected = await logged_in_client.put("/api/playback-rate", json={"playback_rate": 2})
    assert rejected.status_code == 422


async def test_daily_plan_starts_from_configured_lesson(logged_in_client: AsyncClient) -> None:
    response = await logged_in_client.post(
        "/settings",
        data={"lessons_per_day": "3", "start_position": "4", "timezone": "Asia/Bangkok"},
    )
    assert response.status_code == 303
    today = await logged_in_client.get("/")
    for youtube_id in ("video00004", "video00005", "video00006"):
        assert f"/watch/{youtube_id}" in today.text
    assert "/watch/video00007" not in today.text
    assert '3 <span class="muted">/ 10</span>' in today.text


async def test_seeking_to_the_end_does_not_complete(
    logged_in_client: AsyncClient, clock: FrozenClock
) -> None:
    await logged_in_client.get("/watch/video00001")
    clock.advance(10)
    state = await _report(logged_in_client, "video00001", [[0, 10], [570, 600]])
    assert state["is_report_rejected"] is True
    assert state["is_completed"] is False

    clock.advance(10)
    state = await _report(logged_in_client, "video00001", [[10, 20]])
    assert state["watched_seconds"] == pytest.approx(10)
    assert state["is_completed"] is False


async def test_real_watching_completes_lesson_and_goal(
    logged_in_client: AsyncClient, clock: FrozenClock
) -> None:
    for youtube_id in ("video00001", "video00002"):
        await logged_in_client.put(f"/api/videos/{youtube_id}/completion")

    await logged_in_client.get("/watch/video00003")
    state: dict = {}
    for start in range(0, VIDEO_DURATION_SECONDS - 20, 10):
        clock.advance(10)
        state = await _report(logged_in_client, "video00003", [[start, start + 10]])
    assert state["coverage"] >= 0.95
    assert state["is_completed"] is True
    assert state["completion_method"] == "auto"
    assert state["today_completed"] == 3
    assert state["is_goal_reached"] is True

    today = await logged_in_client.get("/")
    assert "Ціль на сьогодні досягнуто" in today.text


async def test_missed_day_adds_debt_and_extra_lessons_pay_it(
    logged_in_client: AsyncClient, clock: FrozenClock
) -> None:
    async with session_factory() as session:
        user = await session.scalar(select(User).where(User.username == "learner"))
        assert user is not None
        user.created_at = clock.now - timedelta(days=1)
        await session.commit()

    missed = await logged_in_client.get("/")
    assert '3 <span class="muted">уроки</span>' in missed.text
    assert "борг за дні без уроків" in missed.text

    marked = None
    for youtube_id in ("video00001", "video00002", "video00003", "video00004"):
        marked = await logged_in_client.put(f"/api/videos/{youtube_id}/completion")
        assert marked.status_code == 200
    assert marked is not None
    paid = marked.json()
    assert paid["today_completed"] == 4
    assert paid["debt"] == 2

    page = await logged_in_client.get("/")
    assert "Лишився борг: 2 уроки" in page.text


async def test_manual_mark_and_reset(logged_in_client: AsyncClient) -> None:
    marked = await logged_in_client.put("/api/videos/video00001/completion")
    assert marked.json()["is_completed"] is True
    assert marked.json()["completion_method"] == "manual"

    reset = await logged_in_client.delete("/api/videos/video00001/completion")
    assert reset.json()["is_completed"] is False
    assert reset.json()["watched_seconds"] == 0
