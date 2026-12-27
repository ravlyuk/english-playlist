from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

USERNAME_PATTERN = r"^[A-Za-z0-9_.-]{3,32}$"
PLAYBACK_RATES = (1.0, 1.1, 1.2, 1.3, 1.4, 1.5)


def playback_rate_label(rate: float) -> str:
    text = f"{rate:.1f}".removesuffix("0").removesuffix(".")
    return f"{text}×"


def normalize_playback_rate(value: float) -> float:
    tenths = round(float(value) * 10)
    if tenths not in {10, 11, 12, 13, 14, 15}:
        raise ValueError("Швидкість має бути від 1× до 1.5× з кроком 0.1")
    return tenths / 10


def _validate_timezone(value: str) -> str:
    try:
        ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError) as error:
        raise ValueError(f"Невідомий часовий пояс: {value}") from error
    return value


class CredentialsForm(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    username: str = Field(pattern=USERNAME_PATTERN)
    password: str = Field(min_length=8, max_length=128)


class RegisterForm(CredentialsForm):
    password_confirm: str
    timezone: str = "UTC"

    @field_validator("timezone", mode="before")
    @classmethod
    def fallback_timezone(cls, value: str | None) -> str:
        if not value:
            return "UTC"
        try:
            return _validate_timezone(value)
        except ValueError:
            return "UTC"

    @model_validator(mode="after")
    def passwords_match(self) -> "RegisterForm":
        if self.password != self.password_confirm:
            raise ValueError("Паролі не збігаються")
        return self


class UserSettingsForm(BaseModel):
    lessons_per_day: int = Field(ge=1, le=50)
    start_position: int = Field(ge=1)
    timezone: str
    playback_rate: float | None = None

    _check_timezone = field_validator("timezone")(_validate_timezone)

    @field_validator("playback_rate", mode="before")
    @classmethod
    def optional_playback_rate(cls, value: object) -> float | None:
        if value is None or value == "":
            return None
        return normalize_playback_rate(float(value))  # type: ignore[arg-type]


class PlaybackRateUpdate(BaseModel):
    playback_rate: float

    @field_validator("playback_rate", mode="before")
    @classmethod
    def allowed_rate(cls, value: object) -> float:
        return normalize_playback_rate(float(value))  # type: ignore[arg-type]


class PasswordChangeForm(BaseModel):
    current_password: str
    new_password: str = Field(min_length=8, max_length=128)
    new_password_confirm: str

    @model_validator(mode="after")
    def passwords_match(self) -> "PasswordChangeForm":
        if self.new_password != self.new_password_confirm:
            raise ValueError("Нові паролі не збігаються")
        return self


class PlaylistUrlForm(BaseModel):
    playlist_url: str = Field(pattern=r"^https://(www\.)?(youtube\.com|youtu\.be)/.*list=")


class ProgressReport(BaseModel):
    """Segments the browser saw being played since the previous successful report."""

    segments: list[tuple[float, float]] = Field(default_factory=list, max_length=200)
    position: float = Field(default=0, ge=0)
    duration: float | None = Field(default=None, gt=0)


class ProgressState(BaseModel):
    youtube_id: str
    watched_seconds: float
    duration: float | None
    coverage: float
    segments: list[tuple[float, float]]
    is_completed: bool
    completion_method: str | None
    is_report_rejected: bool = False
    today_completed: int
    today_target: int
    is_goal_reached: bool
    debt: int = 0
