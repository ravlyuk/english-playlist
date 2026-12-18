import secrets
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, computed_field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent
APP_DIR = BASE_DIR / "app"

DEFAULT_PLAYLIST_URL = "https://www.youtube.com/playlist?list=PLD6SPjEPomaustGSgYNsn3V62BTQeH85X"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="APP_", extra="ignore")

    data_dir: Path = BASE_DIR / "data"
    database_url: str | None = None
    secret_key: str | None = Field(default=None, min_length=32)

    playlist_url: str = DEFAULT_PLAYLIST_URL
    playlist_sync_interval_hours: float = Field(default=24, gt=0)

    telegram_bot_token: str | None = None
    telegram_chat_id: str | None = None
    backup_timezone: str = "Asia/Bangkok"
    backup_hour: int = Field(default=4, ge=0, le=23)

    session_cookie_name: str = "ep_session"
    session_ttl_days: int = Field(default=60, ge=1)
    is_cookie_secure: bool = False

    default_lessons_per_day: int = Field(default=3, ge=1, le=50)
    completion_threshold: float = Field(default=0.95, gt=0, le=1)
    max_playback_rate: float = Field(default=2.0, ge=1)

    @field_validator("telegram_bot_token", "telegram_chat_id", mode="before")
    @classmethod
    def blank_telegram_setting(cls, value: object) -> str | None:
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError("Telegram backup settings must be strings")
        stripped = value.strip()
        return stripped or None

    @field_validator("backup_timezone")
    @classmethod
    def known_backup_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as error:
            raise ValueError(f"Unknown backup timezone: {value}") from error
        return value

    @computed_field
    @property
    def resolved_database_url(self) -> str:
        return self.database_url or f"sqlite+aiosqlite:///{self.data_dir / 'app.db'}"

    def resolve_secret_key(self) -> str:
        """Use the configured key or persist a generated one so sessions survive restarts."""
        if self.secret_key:
            return self.secret_key
        key_file = self.data_dir / ".secret_key"
        if key_file.exists():
            return key_file.read_text().strip()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        generated_key = secrets.token_urlsafe(48)
        key_file.write_text(generated_key)
        key_file.chmod(0o600)
        return generated_key


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    return settings
