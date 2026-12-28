"""SQLAlchemy ORM models for users, sessions, settings, alerts, and audit events."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def _utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    """Base declarative class."""


class UserRole(StrEnum):
    """Server-enforced RBAC roles."""

    ADMIN = "admin"
    OPERATOR = "operator"
    VIEWER = "viewer"


class MonitorState(StrEnum):
    """Neutral item presence state machine."""

    WAITING = "WAITING"
    ITEM_PRESENT = "ITEM_PRESENT"
    POSSIBLY_ABSENT = "POSSIBLY_ABSENT"
    ALERT = "ALERT"
    CLEARED = "CLEARED"


class AlertReviewStatus(StrEnum):
    """Human review statuses for an alert."""

    OPEN = "OPEN"
    ACKNOWLEDGED = "ACKNOWLEDGED"
    DISMISSED = "DISMISSED"
    AUTHORIZED_PICKUP = "AUTHORIZED_PICKUP"


class SchemaVersion(Base):
    """Tracks applied database migrations."""

    __tablename__ = "schema_versions"

    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    applied_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    description: Mapped[str] = mapped_column(String(255), nullable=False)


class User(Base):
    """Local user account."""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[str] = mapped_column(String(20), nullable=False, default=UserRole.VIEWER.value)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow
    )

    sessions: Mapped[list[UserSession]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )


class UserSession(Base):
    """Server-side opaque session record (stores SHA-256 hash of token only)."""

    __tablename__ = "user_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    csrf_token: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    user: Mapped[User] = relationship(back_populates="sessions")


class MonitorConfig(Base):
    """Singleton configuration row managed by Admin."""

    __tablename__ = "monitor_config"
    __table_args__ = (UniqueConstraint("id", name="uq_monitor_config_singleton"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    camera_label: Mapped[str] = mapped_column(String(100), nullable=False, default="Fixed Camera 1")
    target_class: Mapped[str] = mapped_column(String(64), nullable=False, default="laptop")
    min_confidence: Mapped[float] = mapped_column(Float, nullable=False, default=0.55)
    present_confirm_frames: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    absence_delay_seconds: Mapped[float] = mapped_column(Float, nullable=False, default=10.0)

    # Normalized monitored region [0.0, 1.0] so it adapts cleanly to frame dimensions
    region_x: Mapped[float] = mapped_column(Float, nullable=False, default=0.25)
    region_y: Mapped[float] = mapped_column(Float, nullable=False, default=0.25)
    region_w: Mapped[float] = mapped_column(Float, nullable=False, default=0.50)
    region_h: Mapped[float] = mapped_column(Float, nullable=False, default=0.50)

    # Privacy controls: BOTH off by default
    preview_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    snapshots_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    snapshot_retention_hours: Mapped[int] = mapped_column(Integer, nullable=False, default=24)
    alert_retention_days: Mapped[int] = mapped_column(Integer, nullable=False, default=30)

    # Optional model traceability metadata configured by Admin
    model_name: Mapped[str] = mapped_column(String(100), nullable=False, default="")
    model_version: Mapped[str] = mapped_column(String(64), nullable=False, default="")

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow
    )


class AlertRecord(Base):
    """Item absence alert record with optimistic concurrency versioning."""

    __tablename__ = "alerts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    target_class: Mapped[str] = mapped_column(String(64), nullable=False)
    message: Mapped[str] = mapped_column(
        String(255), nullable=False, default="Target item absent from monitored area."
    )
    explanation: Mapped[str] = mapped_column(String(280), nullable=False, default="")
    state: Mapped[str] = mapped_column(
        String(32), nullable=False, default=MonitorState.ALERT.value, index=True
    )
    review_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default=AlertReviewStatus.OPEN.value, index=True
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)
    is_demo: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, index=True)
    episode_key: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    snapshot_filename: Mapped[str | None] = mapped_column(String(128), nullable=True)

    # Model & configuration traceability (no personal data)
    model_name: Mapped[str] = mapped_column(String(100), nullable=False, default="")
    model_version: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    config_snapshot: Mapped[str | None] = mapped_column(Text, nullable=True)

    last_present_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    possibly_absent_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    triggered_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, index=True
    )
    returned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reviewed_by_role: Mapped[str | None] = mapped_column(String(20), nullable=True)
    review_note: Mapped[str | None] = mapped_column(String(280), nullable=True)

    # Optimistic concurrency lock to prevent silent overwrite by concurrent reviewers
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow
    )

    events: Mapped[list[AlertEvent]] = relationship(
        back_populates="alert",
        cascade="all, delete-orphan",
        order_by="AlertEvent.created_at.asc()",
    )


class EvaluationRecord(Base):
    """Stores actual, user-submitted model evaluation results (never mock/fabricated data)."""

    __tablename__ = "evaluations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    model_name: Mapped[str] = mapped_column(String(100), nullable=False)
    model_version: Mapped[str] = mapped_column(String(64), nullable=False)
    dataset_name: Mapped[str] = mapped_column(String(120), nullable=False)
    dataset_version: Mapped[str] = mapped_column(String(64), nullable=False)
    evaluated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, index=True
    )
    precision: Mapped[float | None] = mapped_column(Float, nullable=True)
    recall: Mapped[float | None] = mapped_column(Float, nullable=True)
    false_alert_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    missed_detection_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    processing_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    lighting_metrics_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    scenario_metrics_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")


class AlertEvent(Base):
    """Append-only state-change and review audit history (minimal non-personal metadata)."""

    __tablename__ = "alert_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    alert_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("alerts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    event_type: Mapped[str] = mapped_column(String(40), nullable=False)
    from_state: Mapped[str | None] = mapped_column(String(32), nullable=True)
    to_state: Mapped[str | None] = mapped_column(String(32), nullable=True)
    actor_role: Mapped[str] = mapped_column(String(20), nullable=False, default="system")
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )

    alert: Mapped[AlertRecord] = relationship(back_populates="events")
