from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import User
from app.security import hash_password


class UsernameTakenError(ValueError):
    pass


async def count_users(session: AsyncSession) -> int:
    return await session.scalar(select(func.count(User.id))) or 0


async def get_user_by_username(session: AsyncSession, username: str) -> User | None:
    return await session.scalar(select(User).where(func.lower(User.username) == username.lower()))


async def create_user(
    session: AsyncSession,
    *,
    username: str,
    password: str,
    lessons_per_day: int,
    timezone: str = "UTC",
    is_admin: bool = False,
) -> User:
    if await get_user_by_username(session, username):
        raise UsernameTakenError("Такий логін уже зайнятий")
    user = User(
        username=username,
        password_hash=hash_password(password),
        lessons_per_day=lessons_per_day,
        timezone=timezone,
        is_admin=is_admin,
    )
    session.add(user)
    await session.commit()
    return user
