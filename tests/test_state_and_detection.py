"""Tests for state machine, detector validation, camera/model failure handling, and config."""

from __future__ import annotations

import math
import time
from pathlib import Path
from typing import Any

import numpy as np
from fastapi.testclient import TestClient

from app.db.models import MonitorState
from app.services.camera import CapturedFrame, SyntheticCamera, validate_frame
from app.services.detector import (
    BoundingBox,
    Detection,
    MockDetector,
    OpenCVDNNDetector,
    compute_sha256,
    parse_yolo_outputs,
    validate_detection,
)
from app.services.state_machine import AbsenceStateMachine
from tests.conftest import setup_admin


def test_state_machine_absence_delay_no_duplicates_and_return() -> None:
    sm = AbsenceStateMachine()
    # Never detected on startup -> stays WAITING
    res = sm.update(False, now_monotonic=1.0, present_confirm_frames=2, absence_delay_seconds=5.0)
    assert res.state == MonitorState.WAITING
    assert not res.trigger_alert

    # Confirm presence over 2 consecutive frames
    sm.update(True, now_monotonic=2.0, present_confirm_frames=2, absence_delay_seconds=5.0)
    res = sm.update(True, now_monotonic=3.0, present_confirm_frames=2, absence_delay_seconds=5.0)
    assert res.state == MonitorState.ITEM_PRESENT

    # Brief miss -> POSSIBLY_ABSENT, then recovers without alerting
    res = sm.update(False, now_monotonic=4.0, present_confirm_frames=2, absence_delay_seconds=5.0)
    assert res.state == MonitorState.POSSIBLY_ABSENT
    assert not res.trigger_alert
    res = sm.update(True, now_monotonic=5.0, present_confirm_frames=2, absence_delay_seconds=5.0)
    assert res.state == MonitorState.ITEM_PRESENT

    # Continuous absence longer than delay triggers ONE alert
    sm.update(False, now_monotonic=10.0, present_confirm_frames=2, absence_delay_seconds=5.0)
    mid = sm.update(False, now_monotonic=13.0, present_confirm_frames=2, absence_delay_seconds=5.0)
    assert mid.state == MonitorState.POSSIBLY_ABSENT
    assert not mid.trigger_alert

    fire = sm.update(False, now_monotonic=15.5, present_confirm_frames=2, absence_delay_seconds=5.0)
    assert fire.state == MonitorState.ALERT
    assert fire.trigger_alert is True

    dup = sm.update(False, now_monotonic=25.0, present_confirm_frames=2, absence_delay_seconds=5.0)
    assert dup.state == MonitorState.ALERT
    assert dup.trigger_alert is False

    # Item returns
    sm.update(True, now_monotonic=30.0, present_confirm_frames=2, absence_delay_seconds=5.0)
    ret = sm.update(True, now_monotonic=31.0, present_confirm_frames=2, absence_delay_seconds=5.0)
    assert ret.state == MonitorState.ITEM_PRESENT
    assert ret.item_returned is True


def test_validate_detection_rejects_malformed_and_person_classes() -> None:
    good = Detection("laptop", 0.88, BoundingBox(0.2, 0.2, 0.5, 0.5))
    assert validate_detection(good) is not None

    # Disallowed privacy classes
    assert validate_detection(Detection("person", 0.99, BoundingBox(0.1, 0.1, 0.5, 0.8))) is None
    assert validate_detection(Detection("face", 0.95, BoundingBox(0.1, 0.1, 0.3, 0.3))) is None

    # Invalid confidence / NaN / bad box
    assert (
        validate_detection(Detection("laptop", math.nan, BoundingBox(0.2, 0.2, 0.5, 0.5))) is None
    )
    assert validate_detection(Detection("laptop", 1.5, BoundingBox(0.2, 0.2, 0.5, 0.5))) is None
    assert validate_detection(Detection("laptop", 0.8, BoundingBox(0.6, 0.2, 0.4, 0.5))) is None
    assert validate_detection("not-a-detection") is None


def test_validate_frame_rejects_stale_and_malformed() -> None:
    good = CapturedFrame(np.zeros((64, 64, 3), dtype=np.uint8), time.monotonic())
    assert validate_frame(good, max_age_seconds=5.0) is True

    stale = CapturedFrame(np.zeros((64, 64, 3), dtype=np.uint8), time.monotonic() - 10.0)
    assert validate_frame(stale, max_age_seconds=5.0) is False

    bad_shape = CapturedFrame(np.zeros((64, 64), dtype=np.uint8), time.monotonic())
    assert validate_frame(bad_shape, max_age_seconds=5.0) is False
    assert validate_frame(None, max_age_seconds=5.0) is False


def test_opencv_dnn_missing_and_bad_checksum(tmp_path: Path) -> None:
    missing = OpenCVDNNDetector(str(tmp_path / "nope.onnx"), "a" * 64)
    assert missing.is_ready is False
    assert "not found" in missing.status_message.lower()

    fake_model = tmp_path / "fake.onnx"
    fake_model.write_bytes(b"not-a-real-model")
    bad_hash = OpenCVDNNDetector(str(fake_model), "0" * 64)
    assert bad_hash.is_ready is False
    assert "checksum" in bad_hash.status_message.lower()

    real_hash = compute_sha256(fake_model)
    corrupt = OpenCVDNNDetector(str(fake_model), real_hash)
    assert corrupt.is_ready is False


def test_camera_and_detector_failure_report_degraded(
    client: TestClient,
    synthetic_camera: SyntheticCamera,
    mock_detector: MockDetector,
    app: Any,
) -> None:
    setup_admin(client)
    monitor = app.state.monitor

    synthetic_camera.set_simulated_error("Device busy")
    synthetic_camera.close()
    monitor.step_once(now_monotonic=1.0)
    st = client.get("/api/status").json()
    assert st["degraded"] is True
    assert st["camera_active"] is False

    synthetic_camera.set_simulated_error(None)
    synthetic_camera.open()
    mock_detector.set_failure("Inference error")
    monitor.step_once(now_monotonic=2.0)
    st2 = client.get("/api/status").json()
    assert st2["degraded"] is True
    assert st2["detector_ready"] is False


def test_invalid_config_rejected(client: TestClient) -> None:
    csrf = setup_admin(client)
    bad_person = {
        "camera_label": "Cam 1",
        "target_class": "person",
        "min_confidence": 0.55,
        "present_confirm_frames": 3,
        "absence_delay_seconds": 5.0,
        "region_x": 0.2,
        "region_y": 0.2,
        "region_w": 0.4,
        "region_h": 0.4,
        "preview_enabled": False,
        "snapshots_enabled": False,
        "snapshot_retention_hours": 24,
        "alert_retention_days": 30,
    }
    assert (
        client.put("/api/admin/config", json=bad_person, headers={"X-CSRF-Token": csrf}).status_code
        == 422
    )

    bad_region = dict(bad_person, target_class="laptop", region_x=0.8, region_w=0.5)
    assert (
        client.put("/api/admin/config", json=bad_region, headers={"X-CSRF-Token": csrf}).status_code
        == 422
    )


def test_parse_yolo_outputs_yolov5_yolov8_nms_and_malformed() -> None:
    classes = ["laptop", "person"]

    # YOLOv5 layout: (1, N, 5 + C) with two overlapping laptop boxes + one person box
    v5 = np.array(
        [
            [
                [320.0, 320.0, 128.0, 128.0, 0.9, 0.95, 0.01],
                [322.0, 318.0, 126.0, 126.0, 0.85, 0.90, 0.01],
                [100.0, 100.0, 80.0, 160.0, 0.99, 0.01, 0.99],
            ]
        ],
        dtype=np.float32,
    )
    res_v5 = parse_yolo_outputs(v5, classes=classes, target_class="laptop", input_size=640)
    assert len(res_v5) == 1  # NMS collapsed overlapping box & dropped person class
    assert res_v5[0].class_name == "laptop"

    # YOLOv8 layout: (1, 4 + C, N) transposed (N > 4 + C)
    v8 = np.zeros((1, 6, 10), dtype=np.float32)
    v8[0, :, 0] = [320.0, 320.0, 160.0, 160.0, 0.88, 0.02]
    v8[0, :, 1] = [100.0, 100.0, 80.0, 160.0, 0.02, 0.99]  # person -> rejected
    res_v8 = parse_yolo_outputs(v8, classes=classes, target_class="laptop", input_size=640)
    assert len(res_v8) == 1
    assert abs(res_v8[0].confidence - 0.88) < 1e-4

    # Malformed outputs never crash
    assert parse_yolo_outputs(None, classes=classes, target_class="laptop") == []
    assert parse_yolo_outputs("invalid", classes=classes, target_class="laptop") == []
    assert parse_yolo_outputs(np.zeros((2, 2)), classes=classes, target_class="laptop") == []
    assert parse_yolo_outputs(v5, classes=classes, target_class="person") == []
