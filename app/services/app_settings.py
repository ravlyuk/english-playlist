from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models import AppSettings

_SINGLETON_ID = 1


async def get_app_settings(session: AsyncSession) -> AppSettings:
    app_settings = await session.get(AppSettings, _SINGLETON_ID)
    if app_settings is None:
        config = get_settings()
        app_settings = AppSettings(
            id=_SINGLETON_ID,
            playlist_url=config.playlist_url,
            default_lessons_per_day=config.default_lessons_per_day,
            is_registration_open=True,
        )
        session.add(app_settings)
        await session.commit()
    return app_settings
