"""Pydantic validation schemas for API requests and responses."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from app.services.detector import DISALLOWED_CLASSES


class SetupRequest(BaseModel):
    username: str = Field(min_length=3, max_length=64, pattern=r"^[a-zA-Z0-9_.-]+$")
    password: str = Field(min_length=10, max_length=128)


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class CreateUserRequest(BaseModel):
    username: str = Field(min_length=3, max_length=64, pattern=r"^[a-zA-Z0-9_.-]+$")
    password: str = Field(min_length=10, max_length=128)
    role: Literal["admin", "operator", "viewer"] = "viewer"


class UpdateUserRequest(BaseModel):
    role: Literal["admin", "operator", "viewer"] | None = None
    is_active: bool | None = None
    password: str | None = Field(default=None, min_length=10, max_length=128)


class MonitorConfigUpdate(BaseModel):
    camera_label: str = Field(min_length=1, max_length=100)
    target_class: str = Field(min_length=1, max_length=64)
    min_confidence: float = Field(ge=0.1, le=1.0)
    present_confirm_frames: int = Field(ge=1, le=60)
    absence_delay_seconds: float = Field(ge=1.0, le=3600.0)
    region_x: float = Field(ge=0.0, le=0.95)
    region_y: float = Field(ge=0.0, le=0.95)
    region_w: float = Field(ge=0.05, le=1.0)
    region_h: float = Field(ge=0.05, le=1.0)
    preview_enabled: bool = False
    snapshots_enabled: bool = False
    snapshot_retention_hours: int = Field(ge=1, le=720)
    alert_retention_days: int = Field(ge=1, le=365)
    model_name: str = Field(default="", max_length=100)
    model_version: str = Field(default="", max_length=64)

    @field_validator("target_class")
    @classmethod
    def check_target_class(cls, value: str) -> str:
        normalized = value.strip().lower()
        if not normalized:
            raise ValueError("Target class cannot be empty.")
        if normalized in DISALLOWED_CLASSES:
            raise ValueError(
                "Person, face, or identity classes are not permitted by privacy policy."
            )
        return normalized

    @model_validator(mode="after")
    def check_region_bounds(self) -> MonitorConfigUpdate:
        if self.region_x + self.region_w > 1.0001:
            raise ValueError("region_x + region_w must not exceed 1.0.")
        if self.region_y + self.region_h > 1.0001:
            raise ValueError("region_y + region_h must not exceed 1.0.")
        return self


class AlertReviewRequest(BaseModel):
    action: Literal["acknowledge", "dismiss", "authorized_pickup"]
    note: str = Field(default="", max_length=280)
    expected_version: int = Field(ge=1)


class MockPresenceRequest(BaseModel):
    present: bool


class LocalCameraEventRequest(BaseModel):
    """Metadata-only event from browser-local camera mode (no frames are uploaded)."""

    event_type: Literal["trigger", "return"]
    episode_key: str = Field(min_length=4, max_length=64, pattern=r"^[a-zA-Z0-9_.:-]+$")


class EvaluationCreateRequest(BaseModel):
    """Validated real model evaluation report (never mock-mode metrics)."""

    model_name: str = Field(min_length=1, max_length=100)
    model_version: str = Field(min_length=1, max_length=64)
    dataset_name: str = Field(min_length=1, max_length=120)
    dataset_version: str = Field(min_length=1, max_length=64)
    precision: float | None = Field(default=None, ge=0.0, le=1.0)
    recall: float | None = Field(default=None, ge=0.0, le=1.0)
    false_alert_rate: float | None = Field(default=None, ge=0.0, le=1.0)
    missed_detection_rate: float | None = Field(default=None, ge=0.0, le=1.0)
    processing_ms: float | None = Field(default=None, ge=0.0, le=60000.0)
    lighting_metrics: dict[str, dict[str, float | int | str | None]] = Field(default_factory=dict)
    scenario_metrics: dict[str, dict[str, float | int | str | None]] = Field(default_factory=dict)
    notes: str = Field(default="", max_length=1000)

    @field_validator("model_name")
    @classmethod
    def reject_mock_model_label(cls, value: str) -> str:
        cleaned = value.strip()
        if cleaned.lower() in {"mock", "demo", "synthetic", "fake"}:
            raise ValueError(
                "Mock or demo mode results cannot be recorded as real ML evaluation metrics."
            )
        return cleaned


class HistoryDeleteRequest(BaseModel):
    """Explicitly confirmed event history deletion request."""

    scope: Literal["demo", "real", "all"]
    confirm: bool
