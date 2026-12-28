"""Application settings loaded from environment variables."""

from __future__ import annotations

import logging
import secrets
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

logger = logging.getLogger(__name__)

MIN_SECRET_LENGTH = 32
PLACEHOLDER_SECRETS = {
    "",
    "change-me",
    "change-me-to-a-long-random-secret-at-least-32-chars",
    "secret",
    "dev",
}


class Settings(BaseSettings):
    """Runtime settings with safe local-first defaults."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_env: Literal["development", "test", "production"] = "development"
    app_name: str = "Item Removal Alert"
    app_host: str = "127.0.0.1"
    app_port: int = Field(default=8000, ge=1, le=65535)

    # Session & cookie security
    session_secret: str = ""
    session_cookie_name: str = "ira_session"
    session_ttl_minutes: int = Field(default=60, ge=5, le=1440)
    app_https_only: bool = False

    # Login rate limiting
    login_max_attempts: int = Field(default=5, ge=1, le=50)
    login_window_seconds: int = Field(default=300, ge=10, le=3600)

    # Storage
    database_url: str = "sqlite:///./data/item_removal_alert.db"
    snapshot_dir: str = "./data/snapshots"

    # Camera & detector modes
    detector_mode: Literal["mock", "opencv_dnn"] = "mock"
    camera_mode: Literal["synthetic", "opencv"] = "synthetic"
    camera_source: str = "0"
    model_path: str = ""
    model_sha256: str = ""
    model_classes_path: str = ""

    # Monitoring loop timing
    monitor_interval_seconds: float = Field(default=0.5, ge=0.05, le=10.0)
    max_frame_age_seconds: float = Field(default=5.0, ge=0.5, le=60.0)
    cleanup_interval_seconds: int = Field(default=300, ge=10, le=86400)
    start_monitor_worker: bool = True

    @field_validator("model_sha256")
    @classmethod
    def normalize_sha256(cls, value: str) -> str:
        return value.strip().lower()

    def ensure_session_secret(self) -> str:
        """Validate session secret, failing safely in production if missing or weak."""
        secret = self.session_secret.strip()
        is_weak = len(secret) < MIN_SECRET_LENGTH or secret.lower() in PLACEHOLDER_SECRETS
        if is_weak:
            if self.app_env == "production":
                raise RuntimeError(
                    "SESSION_SECRET must be set to a random value of at least "
                    f"{MIN_SECRET_LENGTH} characters in production mode."
                )
            generated = secrets.token_urlsafe(48)
            self.session_secret = generated
            if self.app_env == "development":
                logger.warning(
                    "SESSION_SECRET is unset or weak; using an ephemeral secret for this "
                    "development session. Set SESSION_SECRET in .env for persistent sessions."
                )
            return generated
        return secret

    @property
    def snapshot_path(self) -> Path:
        return Path(self.snapshot_dir).resolve()


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached settings instance."""
    settings = Settings()
    settings.ensure_session_secret()
    return settings
