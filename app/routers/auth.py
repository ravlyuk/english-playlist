from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from pydantic import ValidationError

from app.config import Settings
from app.dependencies import AppConfig, DbSession, OptionalUser
from app.models import User
from app.schemas import RegisterForm
from app.security import create_session_token, verify_password
from app.services.app_settings import get_app_settings
from app.services.login_throttle import login_throttle
from app.services.users import (
    UsernameTakenError,
    count_users,
    create_user,
    get_user_by_username,
)
from app.templating import format_validation_errors, render

router = APIRouter(tags=["auth"])


def _safe_next_url(next_url: str | None) -> str:
    if next_url and next_url.startswith("/") and not next_url.startswith("//"):
        return next_url
    return "/"


def _login_response(user: User, settings: Settings, next_url: str = "/") -> RedirectResponse:
    response = RedirectResponse(_safe_next_url(next_url), status_code=303)
    ttl = timedelta(days=settings.session_ttl_days)
    response.set_cookie(
        settings.session_cookie_name,
        create_session_token(user.id, settings.resolve_secret_key(), ttl),
        max_age=int(ttl.total_seconds()),
        httponly=True,
        secure=settings.is_cookie_secure,
        samesite="lax",
    )
    return response


async def _is_registration_allowed(session: DbSession) -> bool:
    if await count_users(session) == 0:
        return True
    return (await get_app_settings(session)).is_registration_open


@router.get("/login", response_class=HTMLResponse)
async def login_page(request: Request, user: OptionalUser, session: DbSession, next: str = "/"):
    if user:
        return RedirectResponse("/", status_code=303)
    return render(
        request,
        "auth/login.html",
        {"next_url": next, "is_registration_allowed": await _is_registration_allowed(session)},
    )


@router.post("/login", response_class=HTMLResponse)
async def login(
    request: Request,
    session: DbSession,
    settings: AppConfig,
    username: Annotated[str, Form()],
    password: Annotated[str, Form()],
    next_url: Annotated[str, Form()] = "/",
) -> Response:
    client_host = request.client.host if request.client else "unknown"
    throttle_key = f"{client_host}:{username.strip().lower()}"
    context = {
        "next_url": next_url,
        "username": username,
        "is_registration_allowed": await _is_registration_allowed(session),
    }
    if login_throttle.is_blocked(throttle_key):
        context["errors"] = ["Забагато невдалих спроб. Спробуйте за 15 хвилин"]
        return render(request, "auth/login.html", context, status_code=429)

    user = await get_user_by_username(session, username.strip())
    if not user or not user.is_active or not verify_password(password, user.password_hash):
        login_throttle.register_failure(throttle_key)
        context["errors"] = ["Невірний логін або пароль"]
        return render(request, "auth/login.html", context, status_code=401)

    login_throttle.reset(throttle_key)
    return _login_response(user, settings, next_url)


@router.get("/register", response_class=HTMLResponse)
async def register_page(request: Request, user: OptionalUser, session: DbSession):
    if user:
        return RedirectResponse("/", status_code=303)
    return render(
        request,
        "auth/register.html",
        {
            "is_registration_allowed": await _is_registration_allowed(session),
        },
    )


@router.post("/register", response_class=HTMLResponse)
async def register(
    request: Request,
    session: DbSession,
    settings: AppConfig,
    username: Annotated[str, Form()],
    password: Annotated[str, Form()],
    password_confirm: Annotated[str, Form()],
    timezone: Annotated[str, Form()] = "UTC",
) -> Response:
    context = {"username": username, "is_registration_allowed": True}
    if not await _is_registration_allowed(session):
        context["is_registration_allowed"] = False
        return render(request, "auth/register.html", context, status_code=403)

    try:
        form = RegisterForm(
            username=username,
            password=password,
            password_confirm=password_confirm,
            timezone=timezone,
        )
        app_settings = await get_app_settings(session)
        user = await create_user(
            session,
            username=form.username,
            password=form.password,
            timezone=form.timezone,
            lessons_per_day=app_settings.default_lessons_per_day,
        )
    except ValidationError as error:
        context["errors"] = format_validation_errors(error)
        return render(request, "auth/register.html", context, status_code=400)
    except UsernameTakenError as error:
        context["errors"] = [str(error)]
        return render(request, "auth/register.html", context, status_code=400)

    return _login_response(user, settings, "/settings?welcome=1")


@router.post("/logout")
async def logout(settings: AppConfig) -> RedirectResponse:
    response = RedirectResponse("/login", status_code=303)
    response.delete_cookie(settings.session_cookie_name)
    return response
