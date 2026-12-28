"""Idempotent schema migrations and default singleton config initialization."""

from __future__ import annotations

import logging

from sqlalchemy import Engine, inspect, select, text
from sqlalchemy.orm import Session

from app.db.models import Base, MonitorConfig, SchemaVersion

logger = logging.getLogger(__name__)

CURRENT_SCHEMA_VERSION = 2

_V2_ALERT_COLUMNS: tuple[tuple[str, str], ...] = (
    ("explanation", "VARCHAR(280) NOT NULL DEFAULT ''"),
    ("is_demo", "BOOLEAN NOT NULL DEFAULT 0"),
    ("model_name", "VARCHAR(100) NOT NULL DEFAULT ''"),
    ("model_version", "VARCHAR(64) NOT NULL DEFAULT ''"),
    ("config_snapshot", "TEXT"),
    ("last_present_at", "DATETIME"),
    ("possibly_absent_at", "DATETIME"),
)

_V2_CONFIG_COLUMNS: tuple[tuple[str, str], ...] = (
    ("model_name", "VARCHAR(100) NOT NULL DEFAULT ''"),
    ("model_version", "VARCHAR(64) NOT NULL DEFAULT ''"),
)


def _add_missing_columns(
    engine: Engine, table_name: str, columns: tuple[tuple[str, str], ...]
) -> None:
    insp = inspect(engine)
    if not insp.has_table(table_name):
        return
    existing_cols = {col["name"] for col in insp.get_columns(table_name)}
    with engine.begin() as conn:
        for col_name, col_ddl in columns:
            if col_name not in existing_cols:
                conn.execute(text(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_ddl}"))
                logger.info("Added column %s.%s", table_name, col_name)


def run_migrations(engine: Engine) -> None:
    """Apply database schema creation and versioned migrations safely."""
    Base.metadata.create_all(bind=engine)
    _add_missing_columns(engine, "alerts", _V2_ALERT_COLUMNS)
    _add_missing_columns(engine, "monitor_config", _V2_CONFIG_COLUMNS)

    with Session(engine) as session:
        v1 = session.get(SchemaVersion, 1)
        if v1 is None:
            session.add(
                SchemaVersion(
                    version=1,
                    description="Initial schema: users, sessions, monitor_config, alerts, events",
                )
            )
            logger.info("Applied schema migration version 1")

        v2 = session.get(SchemaVersion, CURRENT_SCHEMA_VERSION)
        if v2 is None:
            session.add(
                SchemaVersion(
                    version=CURRENT_SCHEMA_VERSION,
                    description=(
                        "Add alert traceability, demo/real separation, explanations, "
                        "and evaluations table"
                    ),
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
