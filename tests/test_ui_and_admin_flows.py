"""Additional tests covering HTML pages, security headers, previews, snapshots, and admin CRUD."""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from app.services.detector import BoundingBox, Detection, MockDetector, Region
from tests.conftest import create_and_login, setup_admin


def test_security_headers_and_html_pages(app: Any, client: TestClient) -> None:
    # First run redirects to /setup
    setup_page = client.get("/setup")
    assert setup_page.status_code == 200
    assert "First-Run Admin Setup" in setup_page.text
    assert setup_page.headers["x-content-type-options"] == "nosniff"
    assert setup_page.headers["x-frame-options"] == "DENY"
    assert "camera=(self)" in setup_page.headers["permissions-policy"]
    assert "default-src 'self'" in setup_page.headers["content-security-policy"]

    admin_csrf = setup_admin(client)
    # Setup page redirects to /login once an account exists
    assert client.get("/setup", follow_redirects=False).status_code == 302

    # Admin pages render 200
    assert client.get("/").status_code == 200
    assert client.get("/alerts").status_code == 200
    assert client.get("/admin").status_code == 200

    # Viewer gets 403 forbidden page on /admin
    vw_client, _ = create_and_login(app, client, admin_csrf, "viewer2", "ViewerPass123", "viewer")
    denied = vw_client.get("/admin")
    assert denied.status_code == 403
    assert "Access Denied" in denied.text


def test_preview_enabled_and_snapshot_serving(
    app: Any,
    client: TestClient,
    mock_detector: MockDetector,
) -> None:
    csrf = setup_admin(client)
    cfg = client.get("/api/admin/config").json()
    cfg["preview_enabled"] = True
    cfg["snapshots_enabled"] = True
    cfg["absence_delay_seconds"] = 1.0
    cfg["present_confirm_frames"] = 1
    assert (
        client.put("/api/admin/config", json=cfg, headers={"X-CSRF-Token": csrf}).status_code == 200
    )

    monitor = app.state.monitor
    mock_detector.set_item_present(True)
    monitor.step_once(now_monotonic=1.0)

    preview = client.get("/api/preview/frame")
    assert preview.status_code == 200
    assert preview.headers["content-type"] == "image/jpeg"

    mock_detector.set_item_present(False)
    monitor.step_once(now_monotonic=2.0)
    monitor.step_once(now_monotonic=4.0)

    alerts = client.get("/api/alerts?active_only=true").json()
    assert alerts["total"] == 1
    alert_id = alerts["items"][0]["id"]
    assert alerts["items"][0]["has_snapshot"] is True

    detail = client.get(f"/api/alerts/{alert_id}").json()
    assert len(detail["events"]) >= 1

    snap = client.get(f"/api/alerts/{alert_id}/snapshot")
    assert snap.status_code == 200
    assert snap.headers["content-type"] == "image/jpeg"

    cleanup = client.post("/api/admin/snapshots/cleanup", headers={"X-CSRF-Token": csrf})
    assert cleanup.status_code == 200
    assert cleanup.json()["removed"] == 0


def test_admin_user_lifecycle_and_validation(app: Any, client: TestClient) -> None:
    csrf = setup_admin(client)

    # Weak password rejected
    weak = client.post(
        "/api/admin/users",
        json={"username": "weakuser", "password": "onlyletterslong", "role": "viewer"},
        headers={"X-CSRF-Token": csrf},
    )
    assert weak.status_code == 400

    # Create operator & check duplicate returns 409
    created = client.post(
        "/api/admin/users",
        json={"username": "temp_op", "password": "TempPass123", "role": "operator"},
        headers={"X-CSRF-Token": csrf},
    )
    assert created.status_code == 201
    user_id = created.json()["id"]

    dup = client.post(
        "/api/admin/users",
        json={"username": "temp_op", "password": "TempPass123", "role": "operator"},
        headers={"X-CSRF-Token": csrf},
    )
    assert dup.status_code == 409

    # Password reset revokes existing sessions
    op_client = TestClient(app)
    assert (
        op_client.post(
            "/api/auth/login", json={"username": "temp_op", "password": "TempPass123"}
        ).status_code
        == 200
    )
    assert op_client.get("/api/status").status_code == 200

    reset = client.patch(
        f"/api/admin/users/{user_id}",
        json={"password": "NewTempPass456"},
        headers={"X-CSRF-Token": csrf},
    )
    assert reset.status_code == 200
    assert op_client.get("/api/status").status_code == 401

    # Delete non-last user succeeds
    deleted = client.delete(f"/api/admin/users/{user_id}", headers={"X-CSRF-Token": csrf})
    assert deleted.status_code == 200


def test_region_iou_and_custom_mock_detections() -> None:
    region = Region(x=0.2, y=0.2, w=0.4, h=0.4)
    # Center outside region but box overlaps significantly
    edge_box = BoundingBox(x1=0.5, y1=0.25, x2=0.85, y2=0.55)
    assert region.overlaps_box(edge_box) is True

    far_box = BoundingBox(x1=0.8, y1=0.8, x2=0.95, y2=0.95)
    assert region.overlaps_box(far_box) is False

    det = MockDetector()
    det.set_custom_detections(
        [
            Detection("person", 0.99, BoundingBox(0.2, 0.2, 0.5, 0.5)),
            Detection("laptop", 0.85, BoundingBox(0.3, 0.3, 0.5, 0.5)),
            "garbage",
        ]
    )
    import numpy as np

    results = det.detect(np.zeros((100, 100, 3), dtype=np.uint8), "laptop")
    assert len(results) == 1
    assert results[0].class_name == "laptop"


def test_local_camera_event_metadata_api(app: Any, client: TestClient) -> None:
    # Unauthenticated -> 401
    assert (
        client.post(
            "/api/alerts/local-event",
            json={"event_type": "trigger", "episode_key": "ep-001"},
        ).status_code
        == 401
    )

    admin_csrf = setup_admin(client)
    vw_client, vw_csrf = create_and_login(
        app, client, admin_csrf, "viewer3", "ViewerPass123", "viewer"
    )
    assert (
        vw_client.post(
            "/api/alerts/local-event",
            json={"event_type": "trigger", "episode_key": "ep-001"},
            headers={"X-CSRF-Token": vw_csrf},
        ).status_code
        == 403
    )

    # Missing CSRF -> 403
    assert (
        client.post(
            "/api/alerts/local-event",
            json={"event_type": "trigger", "episode_key": "ep-001"},
        ).status_code
        == 403
    )

    # Trigger -> duplicate ignored -> return
    r1 = client.post(
        "/api/alerts/local-event",
        json={"event_type": "trigger", "episode_key": "ep-001"},
        headers={"X-CSRF-Token": admin_csrf},
    )
    assert r1.status_code == 200
    assert r1.json()["status"] == "created"
    assert r1.json()["alert"]["message"] == "Target item absent from monitored area."

    r2 = client.post(
        "/api/alerts/local-event",
        json={"event_type": "trigger", "episode_key": "ep-002"},
        headers={"X-CSRF-Token": admin_csrf},
    )
    assert r2.status_code == 200
    assert r2.json()["status"] == "duplicate_ignored"

    r3 = client.post(
        "/api/alerts/local-event",
        json={"event_type": "return", "episode_key": "ep-001"},
        headers={"X-CSRF-Token": admin_csrf},
    )
    assert r3.status_code == 200
    assert r3.json()["status"] == "returned"
    assert r3.json()["alert"]["is_active"] is False


def test_detect_frame_rbac_and_no_silent_mock_fallback(app: Any, client: TestClient) -> None:
    import cv2
    import numpy as np

    ok, encoded = cv2.imencode(".jpg", np.zeros((64, 64, 3), dtype=np.uint8))
    assert ok
    img_bytes = encoded.tobytes()

    # Unauthenticated -> 401
    assert (
        client.post(
            "/api/detect/frame",
            files={"file": ("frame.jpg", img_bytes, "image/jpeg")},
        ).status_code
        == 401
    )

    admin_csrf = setup_admin(client)
    vw_client, vw_csrf = create_and_login(
        app, client, admin_csrf, "viewer4", "ViewerPass123", "viewer"
    )
    assert (
        vw_client.post(
            "/api/detect/frame",
            files={"file": ("frame.jpg", img_bytes, "image/jpeg")},
            headers={"X-CSRF-Token": vw_csrf},
        ).status_code
        == 403
    )

    # Missing CSRF -> 403
    assert (
        client.post(
            "/api/detect/frame",
            files={"file": ("frame.jpg", img_bytes, "image/jpeg")},
        ).status_code
        == 403
    )

    # In mock mode, refuses to silently substitute mock detections (returns explicit 503)
    resp = client.post(
        "/api/detect/frame",
        files={"file": ("frame.jpg", img_bytes, "image/jpeg")},
        headers={"X-CSRF-Token": admin_csrf},
    )
    assert resp.status_code == 503
    assert "demo mode" in resp.json()["detail"].lower()

    # Confirm zero frames/videos were written to snapshot_dir
    snap_dir = app.state.settings.snapshot_path
    assert not snap_dir.exists() or list(snap_dir.iterdir()) == []
