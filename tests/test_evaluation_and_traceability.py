"""Tests for evaluation page/API, uncertainty, explanations, timeline, demo reset, and history."""

from __future__ import annotations

from typing import Any

import numpy as np
from fastapi.testclient import TestClient

from app.db.models import AlertRecord
from app.services.detector import BoundingBox, Detection, MockDetector
from app.services.monitor import (
    UNCERTAIN_MESSAGE,
    compute_scene_change_score,
    format_alert_explanation,
)
from tests.conftest import create_and_login, setup_admin


def test_format_explanation_and_scene_change() -> None:
    msg = format_alert_explanation(12.34, 10.0)
    assert "12.3 seconds" in msg
    assert "10.0 seconds" in msg
    assert "thief" not in msg.lower()

    dark = np.zeros((64, 64, 3), dtype=np.uint8)
    bright = np.full((64, 64, 3), 200, dtype=np.uint8)
    assert compute_scene_change_score(dark, dark) == 0.0
    assert compute_scene_change_score(dark, bright) > 100.0


def test_evaluation_api_rbac_and_rejects_mock_metrics(app: Any, client: TestClient) -> None:
    # Unauthenticated -> 401
    assert client.get("/api/evaluations").status_code == 401

    admin_csrf = setup_admin(client)
    vw_client, vw_csrf = create_and_login(
        app, client, admin_csrf, "eval_vw", "ViewerPass123", "viewer"
    )
    op_client, op_csrf = create_and_login(
        app, client, admin_csrf, "eval_op", "OperatorPass123", "operator"
    )

    # Empty initially (never fabricated)
    assert client.get("/api/evaluations").json() == {"items": [], "total": 0}
    assert client.get("/evaluation").status_code == 200

    # Mock/demo names rejected
    bad_mock = client.post(
        "/api/admin/evaluations",
        json={
            "model_name": "mock",
            "model_version": "v1",
            "dataset_name": "demo",
            "dataset_version": "1",
        },
        headers={"X-CSRF-Token": admin_csrf},
    )
    assert bad_mock.status_code == 422

    payload = {
        "model_name": "yolov8n-laptop",
        "model_version": "v1.0-abc123",
        "dataset_name": "desk-laptop-test",
        "dataset_version": "1.0",
        "precision": 0.91,
        "recall": 0.87,
        "false_alert_rate": None,  # missing metric allowed -> displayed as Unavailable
        "missed_detection_rate": 0.13,
        "processing_ms": 42.5,
        "lighting_metrics": {"bright": {"result": "0.92"}, "dim": {"result": "0.75"}},
        "scenario_metrics": {"brief_miss": {"result": "0 false alerts / 5"}},
        "notes": "Staged tabletop evaluation",
    }

    # Viewer and Operator cannot create evaluation reports
    assert (
        vw_client.post(
            "/api/admin/evaluations", json=payload, headers={"X-CSRF-Token": vw_csrf}
        ).status_code
        == 403
    )
    assert (
        op_client.post(
            "/api/admin/evaluations", json=payload, headers={"X-CSRF-Token": op_csrf}
        ).status_code
        == 403
    )

    created = client.post(
        "/api/admin/evaluations", json=payload, headers={"X-CSRF-Token": admin_csrf}
    )
    assert created.status_code == 201
    eval_id = created.json()["id"]

    listed = vw_client.get("/api/evaluations").json()
    assert listed["total"] == 1
    assert listed["items"][0]["model_name"] == "yolov8n-laptop"
    assert listed["items"][0]["false_alert_rate"] is None

    deleted = client.delete(
        f"/api/admin/evaluations/{eval_id}", headers={"X-CSRF-Token": admin_csrf}
    )
    assert deleted.status_code == 200
    assert client.get("/api/evaluations").json()["total"] == 0


def test_low_confidence_shows_uncertain_and_timeline_traceability(
    app: Any,
    client: TestClient,
    mock_detector: MockDetector,
) -> None:
    csrf = setup_admin(client)
    cfg = client.get("/api/admin/config").json()
    cfg["absence_delay_seconds"] = 2.0
    cfg["present_confirm_frames"] = 1
    cfg["min_confidence"] = 0.6
    cfg["model_name"] = "mock-detector"
    cfg["model_version"] = "mock-1.0"
    assert (
        client.put("/api/admin/config", json=cfg, headers={"X-CSRF-Token": csrf}).status_code == 200
    )

    monitor = app.state.monitor
    mock_detector.set_item_present(True, confidence=0.9)
    monitor.step_once(now_monotonic=1.0)
    st_ok = client.get("/api/status").json()
    assert st_ok["uncertain"] is False
    assert isinstance(st_ok["processing_ms"], float)

    # Low-confidence detection triggers uncertainty instead of silent removal
    mock_detector.set_custom_detections(
        [Detection("laptop", 0.3, BoundingBox(0.35, 0.35, 0.65, 0.65))]
    )
    monitor.step_once(now_monotonic=2.0)
    st_unc = client.get("/api/status").json()
    assert st_unc["uncertain"] is True
    assert UNCERTAIN_MESSAGE in st_unc["uncertainty_reason"]
    assert st_unc["state"] == "ITEM_PRESENT"

    # Real removal past threshold creates alert with explanation, model traceability, and timeline
    mock_detector.set_item_present(False)
    monitor.step_once(now_monotonic=3.0)
    monitor.step_once(now_monotonic=6.0)

    alerts = client.get("/api/alerts").json()["items"]
    assert len(alerts) == 1
    alert_id = alerts[0]["id"]
    detail = client.get(f"/api/alerts/{alert_id}").json()
    assert detail["is_demo"] is True
    assert detail["model_name"] == "mock-detector"
    assert detail["model_version"] == "mock-1.0"
    assert "alert threshold was 2.0 seconds" in detail["explanation"]
    assert detail["last_present_at"] is not None
    assert detail["possibly_absent_at"] is not None
    event_types = [e["event_type"] for e in detail["events"]]
    assert "LAST_PRESENT" in event_types
    assert "POSSIBLY_ABSENT" in event_types
    assert "ALERT_TRIGGERED" in event_types


def test_demo_reset_and_history_deletion_preserve_real_events(app: Any, client: TestClient) -> None:
    admin_csrf = setup_admin(client)
    vw_client, vw_csrf = create_and_login(
        app, client, admin_csrf, "rst_vw", "ViewerPass123", "viewer"
    )

    with app.state.session_factory() as db:
        db.add_all(
            [
                AlertRecord(
                    target_class="laptop",
                    episode_key="ep-demo-1",
                    is_demo=True,
                    is_active=True,
                ),
                AlertRecord(
                    target_class="laptop",
                    episode_key="ep-real-1",
                    is_demo=False,
                    is_active=False,
                ),
            ]
        )
        db.commit()

    # Viewer cannot reset demo or delete history
    assert vw_client.post("/api/demo/reset", headers={"X-CSRF-Token": vw_csrf}).status_code == 403
    assert (
        vw_client.post(
            "/api/admin/history/delete",
            json={"scope": "demo", "confirm": True},
            headers={"X-CSRF-Token": vw_csrf},
        ).status_code
        == 403
    )

    # Reset demo removes ONLY demo alerts
    rst = client.post("/api/demo/reset", headers={"X-CSRF-Token": admin_csrf})
    assert rst.status_code == 200
    assert rst.json()["removed_demo_alerts"] == 1
    remaining = client.get("/api/alerts").json()["items"]
    assert len(remaining) == 1
    assert remaining[0]["is_demo"] is False

    # History deletion requires explicit confirm=True
    unconfirmed = client.post(
        "/api/admin/history/delete",
        json={"scope": "real", "confirm": False},
        headers={"X-CSRF-Token": admin_csrf},
    )
    assert unconfirmed.status_code == 400

    deleted = client.post(
        "/api/admin/history/delete",
        json={"scope": "real", "confirm": True},
        headers={"X-CSRF-Token": admin_csrf},
    )
    assert deleted.status_code == 200
    assert deleted.json()["removed"] == 1
    assert client.get("/api/alerts").json()["total"] == 0


def test_setup_check_and_accessibility_live_region(client: TestClient) -> None:
    csrf = setup_admin(client)
    check = client.post("/api/admin/setup-check", headers={"X-CSRF-Token": csrf})
    assert check.status_code == 200
    body = check.json()
    assert body["ready"] is True
    assert body["consistent"] is True
    assert body["frames_detected"] == body["frames_checked"]

    dash = client.get("/")
    assert dash.status_code == 200
    assert 'id="sr-announcer"' in dash.text
    assert 'role="status"' in dash.text
    assert 'aria-live="polite"' in dash.text
