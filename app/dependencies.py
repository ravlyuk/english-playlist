from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.database import get_db_session
from app.models import User
from app.security import decode_session_token


class LoginRequiredError(Exception):
    """Raised when a page or API endpoint needs an authenticated user."""


DbSession = Annotated[AsyncSession, Depends(get_db_session)]
AppConfig = Annotated[Settings, Depends(get_settings)]


async def get_optional_user(
    request: Request, session: DbSession, settings: AppConfig
) -> User | None:
    token = request.cookies.get(settings.session_cookie_name)
    if not token:
        return None
    user_id = decode_session_token(token, settings.resolve_secret_key())
    if user_id is None:
        return None
    user = await session.get(User, user_id)
    return user if user and user.is_active else None


OptionalUser = Annotated[User | None, Depends(get_optional_user)]


async def get_current_user(user: OptionalUser) -> User:
    if user is None:
        raise LoginRequiredError
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]
