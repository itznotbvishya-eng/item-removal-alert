"""Tests for end-to-end alerts, concurrent review updates, snapshots, and DB errors."""

from __future__ import annotations

import os
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from app.db.models import AlertRecord
from app.main import create_app
from app.services.detector import MockDetector
from app.services.snapshots import SnapshotStore
from tests.conftest import create_and_login, setup_admin


def test_preview_and_snapshots_disabled_by_default(client: TestClient) -> None:
    setup_admin(client)
    status = client.get("/api/status").json()
    assert status["config"]["preview_enabled"] is False
    assert status["config"]["snapshots_enabled"] is False
    assert client.get("/api/preview/frame").status_code == 403


def test_end_to_end_alert_and_concurrent_review_conflict(
    app: Any,
    client: TestClient,
    mock_detector: MockDetector,
) -> None:
    admin_csrf = setup_admin(client)
    op_client, op_csrf = create_and_login(
        app, client, admin_csrf, "op1", "OperatorPass123", "operator"
    )
    vw_client, vw_csrf = create_and_login(app, client, admin_csrf, "vw1", "ViewerPass123", "viewer")

    # Configure short delay
    cfg = client.get("/api/admin/config").json()
    cfg["absence_delay_seconds"] = 2.0
    cfg["present_confirm_frames"] = 2
    assert (
        client.put("/api/admin/config", json=cfg, headers={"X-CSRF-Token": admin_csrf}).status_code
        == 200
    )

    monitor = app.state.monitor
    mock_detector.set_item_present(True)
    monitor.step_once(now_monotonic=10.0)
    monitor.step_once(now_monotonic=11.0)
    assert client.get("/api/status").json()["state"] == "ITEM_PRESENT"

    mock_detector.set_item_present(False)
    monitor.step_once(now_monotonic=12.0)
    monitor.step_once(now_monotonic=15.0)
    monitor.step_once(now_monotonic=18.0)

    alerts = client.get("/api/alerts").json()
    assert alerts["total"] == 1  # No duplicate alert for continuous absence
    alert = alerts["items"][0]
    assert alert["message"] == "Target item absent from monitored area."
    assert alert["has_snapshot"] is False

    # Viewer cannot review alert
    assert (
        vw_client.post(
            f"/api/alerts/{alert['id']}/review",
            json={"action": "acknowledge", "expected_version": alert["version"]},
            headers={"X-CSRF-Token": vw_csrf},
        ).status_code
        == 403
    )

    # First Operator acknowledges (version 1 -> 2)
    r1 = op_client.post(
        f"/api/alerts/{alert['id']}/review",
        json={"action": "acknowledge", "note": "Checking shelf", "expected_version": 1},
        headers={"X-CSRF-Token": op_csrf},
    )
    assert r1.status_code == 200
    assert r1.json()["version"] == 2

    # Second concurrent request using stale version 1 gets 409 Conflict
    r2 = client.post(
        f"/api/alerts/{alert['id']}/review",
        json={"action": "dismiss", "expected_version": 1},
        headers={"X-CSRF-Token": admin_csrf},
    )
    assert r2.status_code == 409

    # Mark authorized pickup using current version 2
    r3 = op_client.post(
        f"/api/alerts/{alert['id']}/review",
        json={"action": "authorized_pickup", "expected_version": 2},
        headers={"X-CSRF-Token": op_csrf},
    )
    assert r3.status_code == 200
    assert r3.json()["review_status"] == "AUTHORIZED_PICKUP"
    assert r3.json()["is_active"] is False


def test_snapshot_retention_and_path_traversal_guard(tmp_path: Path) -> None:
    store = SnapshotStore(tmp_path / "snaps", min_free_bytes=1024)
    frame = np.full((60, 80, 3), 180, dtype=np.uint8)
    name = store.save_snapshot(frame)
    assert name is not None
    assert store.resolve_snapshot(name) is not None
    assert store.resolve_snapshot("../secret.txt") is None
    assert store.resolve_snapshot("..\\secret.txt") is None

    # Age file beyond retention window and verify cleanup removes it
    old_path = store.resolve_snapshot(name)
    assert old_path is not None
    old_time = time.time() - (5 * 3600)
    os.utime(old_path, (old_time, old_time))
    removed = store.cleanup_expired(retention_hours=2)
    assert removed == 1
    assert store.resolve_snapshot(name) is None


def test_restart_restores_active_alert(test_settings: Any, mock_detector: MockDetector) -> None:
    app1 = create_app(settings=test_settings, detector=mock_detector)
    with TestClient(app1) as c1:
        csrf = setup_admin(c1)
        cfg = c1.get("/api/admin/config").json()
        cfg["absence_delay_seconds"] = 1.0
        cfg["present_confirm_frames"] = 1
        c1.put("/api/admin/config", json=cfg, headers={"X-CSRF-Token": csrf})
        mock_detector.set_item_present(True)
        app1.state.monitor.step_once(now_monotonic=1.0)
        mock_detector.set_item_present(False)
        app1.state.monitor.step_once(now_monotonic=2.0)
        app1.state.monitor.step_once(now_monotonic=4.0)
        assert c1.get("/api/alerts").json()["total"] == 1

    # Simulate fresh process restart pointing at same SQLite DB
    app2 = create_app(settings=test_settings, detector=MockDetector(initial_present=False))
    with TestClient(app2) as c2:
        st_login = c2.post(
            "/api/auth/login", json={"username": "admin1", "password": "StrongPass123"}
        )
        assert st_login.status_code == 200
        status = c2.get("/api/status").json()
        assert status["state"] == "ALERT"
        assert status["active_alert_id"] is not None


def test_database_error_returns_503_safely(app: Any, client: TestClient) -> None:
    setup_admin(client)

    def _broken_db() -> Any:
        raise OperationalError("SELECT 1", {}, Exception("database is locked"))

    from app.deps import get_db

    app.dependency_overrides[get_db] = _broken_db
    safe_client = TestClient(app, raise_server_exceptions=False)
    try:
        resp = safe_client.get("/api/alerts")
        assert resp.status_code == 503
        assert "traceback" not in resp.text.lower()
        assert "database is locked" not in resp.text.lower()
    finally:
        app.dependency_overrides.clear()


def test_alert_retention_cleanup_preserves_active_and_recent(app: Any) -> None:
    old_dt = datetime.now(UTC) - timedelta(days=45)
    recent_dt = datetime.now(UTC) - timedelta(days=2)

    with app.state.session_factory() as db:
        db.add_all(
            [
                AlertRecord(
                    target_class="laptop",
                    episode_key="ep-old-closed",
                    is_active=False,
                    triggered_at=old_dt,
                ),
                AlertRecord(
                    target_class="laptop",
                    episode_key="ep-old-active",
                    is_active=True,
                    triggered_at=old_dt,
                ),
                AlertRecord(
                    target_class="laptop",
                    episode_key="ep-recent-closed",
                    is_active=False,
                    triggered_at=recent_dt,
                ),
            ]
        )
        db.commit()

    removed = app.state.monitor.cleanup_expired_alerts(retention_days=30)
    assert removed == 1

    with app.state.session_factory() as db:
        remaining = {row.episode_key for row in db.query(AlertRecord).all()}
    assert remaining == {"ep-old-active", "ep-recent-closed"}
