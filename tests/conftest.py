import os
import tempfile
from collections.abc import AsyncIterator

import pytest

os.environ["APP_DATA_DIR"] = tempfile.mkdtemp(prefix="english-playlist-tests-")

from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete

from app.database import Base, engine, init_db, session_factory
from app.main import app
from app.models import Video

VIDEOS_COUNT = 10
VIDEO_DURATION_SECONDS = 600


@pytest.fixture
async def seeded_db() -> AsyncIterator[None]:
    await init_db()
    async with session_factory() as session:
        session.add_all(
            Video(
                youtube_id=f"video{position:05}",
                position=position,
                title=f"КОНТРОЛЬНАЯ {position} АНГЛИЙСКИЙ ЯЗЫК ДО АВТОМАТИЗМА УРОК 124 {position}",
                duration_seconds=VIDEO_DURATION_SECONDS,
            )
            for position in range(1, VIDEOS_COUNT + 1)
        )
        await session.commit()
    yield
    async with engine.begin() as connection:
        for table in reversed(Base.metadata.sorted_tables):
            await connection.execute(delete(table))


@pytest.fixture
async def client(seeded_db: None) -> AsyncIterator[AsyncClient]:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as http_client:
        yield http_client


@pytest.fixture
async def logged_in_client(client: AsyncClient) -> AsyncClient:
    response = await client.post(
        "/register",
        data={
            "username": "learner",
            "password": "secret-pass",
            "password_confirm": "secret-pass",
            "timezone": "Asia/Bangkok",
        },
    )
    assert response.status_code == 303
    return client
