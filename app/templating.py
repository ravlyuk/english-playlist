from datetime import date, datetime
from typing import Any

from fastapi import Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from pydantic import ValidationError

from app.config import APP_DIR
from app.schemas import PLAYBACK_RATES, playback_rate_label
from app.services.lesson_titles import readable_title

_MONTHS_GENITIVE = (
    "січня",
    "лютого",
    "березня",
    "квітня",
    "травня",
    "червня",
    "липня",
    "серпня",
    "вересня",
    "жовтня",
    "листопада",
    "грудня",
)
_WEEKDAYS = ("понеділок", "вівторок", "середа", "четвер", "пʼятниця", "субота", "неділя")
_WEEKDAYS_SHORT = ("Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Нд")

_FIELD_LABELS = {
    "username": "Логін",
    "password": "Пароль",
    "new_password": "Новий пароль",
    "lessons_per_day": "Уроків на день",
    "start_position": "Поточний урок",
    "timezone": "Часовий пояс",
    "playlist_url": "Посилання на плейлист",
    "playback_rate": "Швидкість",
}

NOTICES = {
    "settings_saved": ("success", "Налаштування збережено"),
    "password_changed": ("success", "Пароль змінено"),
    "sync_started": ("info", "Синхронізацію плейлиста запущено — це займе до хвилини"),
    "sync_running": ("info", "Синхронізація вже виконується"),
}


def format_duration(total_seconds: float | None) -> str:
    if not total_seconds:
        return "—"
    minutes, seconds = divmod(int(total_seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02}:{seconds:02}" if hours else f"{minutes}:{seconds:02}"


def format_long_date(value: date | datetime) -> str:
    weekday = _WEEKDAYS[value.weekday()]
    return f"{weekday[:1].upper()}{weekday[1:]}, {value.day} {_MONTHS_GENITIVE[value.month - 1]}"


def format_short_date(value: date | datetime) -> str:
    return f"{value.day} {_MONTHS_GENITIVE[value.month - 1]} {value.year}"


def weekday_short(value: date) -> str:
    return _WEEKDAYS_SHORT[value.weekday()]


def plural_uk(count: int, forms: tuple[str, str, str]) -> str:
    """Ukrainian plural: (1 урок, 2 уроки, 5 уроків)."""
    remainder_100 = count % 100
    remainder_10 = count % 10
    if remainder_10 == 1 and remainder_100 != 11:
        return forms[0]
    if 2 <= remainder_10 <= 4 and not 12 <= remainder_100 <= 14:
        return forms[1]
    return forms[2]


def lessons_word(count: int) -> str:
    return plural_uk(count, ("урок", "уроки", "уроків"))


def format_validation_errors(error: ValidationError) -> list[str]:
    messages: list[str] = []
    for item in error.errors():
        field = str(item["loc"][0]) if item["loc"] else ""
        label = _FIELD_LABELS.get(field, field)
        match item["type"], field:
            case "string_pattern_mismatch", "username":
                messages.append("Логін: 3–32 символи — латиниця, цифри, «_», «.», «-»")
            case "string_too_short", _:
                min_length = (item.get("ctx") or {}).get("min_length")
                messages.append(f"{label}: мінімум {min_length} символів")
            case "greater_than_equal" | "less_than_equal" | "int_parsing", _:
                messages.append(f"{label}: некоректне число")
            case "value_error", _:
                messages.append(str(item["msg"]).removeprefix("Value error, "))
            case _:
                messages.append(f"{label}: некоректне значення")
    return messages


templates = Jinja2Templates(directory=APP_DIR / "templates")
templates.env.filters.update(
    duration=format_duration,
    long_date=format_long_date,
    readable=readable_title,
    short_date=format_short_date,
    weekday_short=weekday_short,
)
templates.env.globals.update(
    lessons_word=lessons_word,
    playback_rates=[(rate, playback_rate_label(rate)) for rate in PLAYBACK_RATES],
)


def render(
    request: Request,
    template_name: str,
    context: dict[str, Any] | None = None,
    status_code: int = 200,
) -> HTMLResponse:
    notice_code = request.query_params.get("notice")
    full_context = {"notice": NOTICES.get(notice_code or ""), **(context or {})}
    return templates.TemplateResponse(request, template_name, full_context, status_code=status_code)
