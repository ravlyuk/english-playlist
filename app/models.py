from datetime import datetime
from enum import StrEnum

from sqlalchemy import JSON, Boolean, Float, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base, UtcDateTime, utc_now
from app.services.lesson_titles import make_short_title


class CompletionMethod(StrEnum):
    AUTO = "auto"
    MANUAL = "manual"


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    lessons_per_day: Mapped[int] = mapped_column(Integer, default=3)
    start_position: Mapped[int] = mapped_column(Integer, default=1)
    timezone: Mapped[str] = mapped_column(String(64), default="UTC")
    playback_rate: Mapped[float] = mapped_column(Float, default=1.0)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utc_now)

    progress_items: Mapped[list["VideoProgress"]] = relationship(
        back_populates="user", cascade="all, delete-orphan", passive_deletes=True
    )


class Video(Base):
    __tablename__ = "videos"

    id: Mapped[int] = mapped_column(primary_key=True)
    youtube_id: Mapped[str] = mapped_column(String(16), unique=True, index=True)
    position: Mapped[int] = mapped_column(Integer, index=True)
    title: Mapped[str] = mapped_column(String(500))
    duration_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    is_available: Mapped[bool] = mapped_column(Boolean, default=True)
    synced_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utc_now)

    @property
    def short_title(self) -> str:
        return make_short_title(self.title)

    @property
    def thumbnail_url(self) -> str:
        return f"https://i.ytimg.com/vi/{self.youtube_id}/mqdefault.jpg"


class VideoProgress(Base):
    __tablename__ = "video_progress"
    __table_args__ = (UniqueConstraint("user_id", "video_id", name="uq_progress_user_video"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    video_id: Mapped[int] = mapped_column(ForeignKey("videos.id", ondelete="CASCADE"), index=True)
    segments: Mapped[list[list[float]]] = mapped_column(JSON, default=list)
    watched_seconds: Mapped[float] = mapped_column(default=0.0)
    last_position: Mapped[float] = mapped_column(default=0.0)
    completed_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True, index=True)
    completion_method: Mapped[CompletionMethod | None] = mapped_column(String(16), nullable=True)
    last_report_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utc_now, onupdate=utc_now)

    user: Mapped[User] = relationship(back_populates="progress_items")
    video: Mapped[Video] = relationship()

    @property
    def is_completed(self) -> bool:
        return self.completed_at is not None


class AppSettings(Base):
    """Singleton row with the shared playlist settings."""

    __tablename__ = "app_settings"

    id: Mapped[int] = mapped_column(primary_key=True, default=1)
    playlist_url: Mapped[str] = mapped_column(String(500))
    playlist_title: Mapped[str | None] = mapped_column(String(500), nullable=True)
    is_registration_open: Mapped[bool] = mapped_column(Boolean, default=True)
    default_lessons_per_day: Mapped[int] = mapped_column(Integer, default=3)
    last_synced_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    last_sync_error: Mapped[str | None] = mapped_column(String(1000), nullable=True)
