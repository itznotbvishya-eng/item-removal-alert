"""Idempotent schema migrations and default singleton config initialization."""

from __future__ import annotations

import logging

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from app.db.models import Base, MonitorConfig, SchemaVersion

logger = logging.getLogger(__name__)

CURRENT_SCHEMA_VERSION = 1


def run_migrations(engine: Engine) -> None:
    """Apply database schema creation and versioned migrations safely."""
    Base.metadata.create_all(bind=engine)

    with Session(engine) as session:
        existing = session.get(SchemaVersion, CURRENT_SCHEMA_VERSION)
        if existing is None:
            session.add(
                SchemaVersion(
                    version=CURRENT_SCHEMA_VERSION,
                    description="Initial schema: users, sessions, monitor_config, alerts, events",
                )
            )
            logger.info("Applied schema migration version %d", CURRENT_SCHEMA_VERSION)

        config = session.execute(
            select(MonitorConfig).where(MonitorConfig.id == 1)
        ).scalar_one_or_none()
        if config is None:
            session.add(MonitorConfig(id=1))
            logger.info("Initialized default monitor_config (preview and snapshots OFF by default)")

        session.commit()
