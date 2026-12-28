"""Restricted still-image snapshot storage with safe path checks and retention cleanup."""

from __future__ import annotations

import logging
import os
import secrets
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path

import cv2
import numpy as np

logger = logging.getLogger(__name__)


class SnapshotStore:
    """Stores optional event snapshots securely (disabled by default by policy)."""

    def __init__(self, base_dir: Path, min_free_bytes: int = 10 * 1024 * 1024) -> None:
        self.base_dir = base_dir.resolve()
        self.min_free_bytes = min_free_bytes

    def ensure_dir(self) -> bool:
        """Create snapshot directory with least-privilege permissions if possible."""
        try:
            self.base_dir.mkdir(parents=True, exist_ok=True)
            if os.name == "posix":
                os.chmod(self.base_dir, 0o700)
            return True
        except OSError:
            logger.warning("Snapshot directory unavailable or cannot be created.")
            return False

    def has_free_space(self) -> bool:
        try:
            if not self.ensure_dir():
                return False
            usage = shutil.disk_usage(self.base_dir)
            return usage.free >= self.min_free_bytes
        except OSError:
            return False

    def save_snapshot(self, frame: np.ndarray) -> str | None:
        """Encode and save a single JPEG still frame; return basename or None on failure."""
        if not self.has_free_space():
            logger.warning("Skipping snapshot: directory unavailable or low disk space.")
            return None

        filename = (
            f"alert_{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}_{secrets.token_hex(6)}.jpg"
        )
        target = (self.base_dir / filename).resolve()
        if target.parent != self.base_dir:
            return None

        try:
            ok, encoded = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
            if not ok:
                return None
            target.write_bytes(encoded.tobytes())
            if os.name == "posix":
                os.chmod(target, 0o600)
            return filename
        except OSError:
            logger.warning("Failed to write snapshot file.")
            return None

    def resolve_snapshot(self, filename: str | None) -> Path | None:
        """Safely resolve a snapshot filename, blocking path traversal."""
        if not filename or "/" in filename or "\\" in filename or ".." in filename:
            return None
        candidate = (self.base_dir / filename).resolve()
        if candidate.parent != self.base_dir:
            return None
        if not candidate.exists() or not candidate.is_file():
            return None
        return candidate

    def cleanup_expired(self, retention_hours: int) -> int:
        """Delete snapshots older than retention_hours. Returns count removed."""
        if not self.base_dir.exists():
            return 0
        cutoff = datetime.now(UTC) - timedelta(hours=max(1, retention_hours))
        removed = 0
        try:
            for entry in self.base_dir.iterdir():
                if not entry.is_file() or entry.suffix.lower() != ".jpg":
                    continue
                try:
                    mtime = datetime.fromtimestamp(entry.stat().st_mtime, tz=UTC)
                    if mtime < cutoff:
                        entry.unlink(missing_ok=True)
                        removed += 1
                except OSError:
                    continue
        except OSError:
            logger.warning("Snapshot cleanup encountered a filesystem error.")
        return removed
