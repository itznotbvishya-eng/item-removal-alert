"""Background monitoring coordinator tying camera, detector, state machine, and DB."""

from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import cv2
import numpy as np
from sqlalchemy import delete, select
from sqlalchemy.engine import CursorResult
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.db.models import (
    AlertEvent,
    AlertRecord,
    AlertReviewStatus,
    MonitorConfig,
    MonitorState,
)
from app.services.camera import CameraSource, OpenCVCamera, SyntheticCamera, validate_frame
from app.services.detector import (
    DetectorError,
    MockDetector,
    ObjectDetector,
    OpenCVDNNDetector,
    Region,
)
from app.services.snapshots import SnapshotStore
from app.services.state_machine import AbsenceStateMachine

logger = logging.getLogger(__name__)

NEUTRAL_ALERT_MESSAGE = "Target item absent from monitored area."
UNCERTAIN_MESSAGE = "Can’t confirm—check camera"
SCENE_CHANGE_THRESHOLD = 35.0


def format_alert_explanation(elapsed_seconds: float, threshold_seconds: float) -> str:
    """Return neutral plain-language explanation of the alert evidence."""
    return (
        f"Target wasn’t detected for {elapsed_seconds:.1f} seconds; "
        f"alert threshold was {threshold_seconds:.1f} seconds."
    )


def compute_scene_change_score(prev_frame: np.ndarray | None, curr_frame: np.ndarray) -> float:
    """Measure global mean absolute pixel difference between consecutive resized frames."""
    if prev_frame is None or prev_frame.shape != curr_frame.shape:
        return 0.0
    small_prev = cv2.resize(prev_frame, (64, 36))
    small_curr = cv2.resize(curr_frame, (64, 36))
    diff = cv2.absdiff(small_prev, small_curr)
    return float(np.mean(diff))


@dataclass
class MonitorSnapshotStatus:
    """Thread-safe snapshot of current monitoring health for UI and API."""

    state: str
    camera_active: bool
    camera_status: str
    detector_mode: str
    detector_ready: bool
    detector_status: str
    degraded: bool
    uncertain: bool
    uncertainty_reason: str | None
    processing_ms: float | None
    last_frame_at: str | None
    last_present_at: str | None
    possibly_absent_at: str | None
    last_detection_count: int
    item_detected_in_region: bool
    absence_elapsed_seconds: float
    active_alert_id: int | None
    mock_item_present: bool | None
    error_detail: str | None


def draw_monitored_region(
    frame: np.ndarray,
    region: Region,
    state: MonitorState,
) -> np.ndarray:
    """Overlay the configured monitored region rectangle on a copy of the frame."""
    annotated = frame.copy()
    h, w = annotated.shape[:2]
    x1 = max(0, min(w - 1, int(region.x * w)))
    y1 = max(0, min(h - 1, int(region.y * h)))
    x2 = max(0, min(w - 1, int((region.x + region.w) * w)))
    y2 = max(0, min(h - 1, int((region.y + region.h) * h)))

    color_map = {
        MonitorState.ITEM_PRESENT: (46, 139, 87),  # green
        MonitorState.POSSIBLY_ABSENT: (0, 165, 255),  # amber
        MonitorState.ALERT: (48, 48, 210),  # red
        MonitorState.WAITING: (130, 130, 130),  # gray
        MonitorState.CLEARED: (160, 110, 60),  # blue-gray
    }
    color = color_map.get(state, (120, 120, 120))
    cv2.rectangle(annotated, (x1, y1), (x2, y2), color, 2)
    label = f"MONITORED AREA | {state.value}"
    cv2.rectangle(annotated, (x1, max(0, y1 - 24)), (min(w, x1 + 260), y1), color, -1)
    cv2.putText(
        annotated,
        label,
        (x1 + 6, max(15, y1 - 7)),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.46,
        (255, 255, 255),
        1,
        cv2.LINE_AA,
    )
    return annotated


class MonitorService:
    """Manages one fixed camera, detector, state machine, and optional snapshot cleanup."""

    def __init__(
        self,
        settings: Settings,
        session_factory: sessionmaker[Session],
        camera: CameraSource | None = None,
        detector: ObjectDetector | None = None,
    ) -> None:
        self.settings = settings
        self.session_factory = session_factory
        self.snapshot_store = SnapshotStore(settings.snapshot_path)
        self.detector = detector or self._build_detector()
        self.camera = camera or self._build_camera()
        self.state_machine = AbsenceStateMachine()

        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._latest_frame: np.ndarray | None = None
        self._prev_raw_frame: np.ndarray | None = None
        self._last_frame_at: str | None = None
        self._last_present_at: datetime | None = None
        self._possibly_absent_at: datetime | None = None
        self._last_detection_count = 0
        self._item_in_region = False
        self._absence_elapsed = 0.0
        self._processing_ms: float | None = None
        self._uncertain = False
        self._uncertainty_reason: str | None = None
        self._active_alert_id: int | None = None
        self._error_detail: str | None = None
        self._last_cleanup = 0.0

        self._restore_active_alert()

    def _build_detector(self) -> ObjectDetector:
        if self.settings.detector_mode == "opencv_dnn":
            return OpenCVDNNDetector(
                model_path=self.settings.model_path,
                expected_sha256=self.settings.model_sha256,
                classes_path=self.settings.model_classes_path,
            )
        return MockDetector(initial_present=True)

    def _build_camera(self) -> CameraSource:
        if self.settings.camera_mode == "opencv":
            return OpenCVCamera(self.settings.camera_source)
        item_fn = (
            self.detector.is_item_present_flag
            if isinstance(self.detector, MockDetector)
            else (lambda: True)
        )
        return SyntheticCamera(item_present_fn=item_fn)

    def _restore_active_alert(self) -> None:
        """Restore active alert state if the app restarts while an alert is open."""
        try:
            with self.session_factory() as db:
                active = db.execute(
                    select(AlertRecord)
                    .where(AlertRecord.is_active.is_(True))
                    .order_by(AlertRecord.triggered_at.desc())
                    .limit(1)
                ).scalar_one_or_none()
                if active is not None:
                    self._active_alert_id = active.id
                    self.state_machine.restore(MonitorState.ALERT, active.episode_key)
                    logger.info("Restored active alert #%d after restart.", active.id)
        except SQLAlchemyError:
            logger.warning("Could not restore active alert state from database.")

    def start(self) -> None:
        """Open camera and start background monitoring thread."""
        self._stop_event.clear()
        self.camera.open()
        if self.settings.start_monitor_worker and self._thread is None:
            self._thread = threading.Thread(
                target=self._run_loop, name="item-removal-monitor", daemon=True
            )
            self._thread.start()

    def stop(self) -> None:
        """Gracefully stop monitoring loop and release camera."""
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=3.0)
            self._thread = None
        self.camera.close()

    def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                self.step_once()
            except Exception:
                logger.exception("Unexpected error in monitoring loop step.")
                with self._lock:
                    self._error_detail = "Monitoring loop encountered an unexpected error."
            self._stop_event.wait(self.settings.monitor_interval_seconds)

    def _load_config(self) -> MonitorConfig | None:
        try:
            with self.session_factory() as db:
                return db.get(MonitorConfig, 1)
        except SQLAlchemyError:
            with self._lock:
                self._error_detail = "Database temporarily unavailable."
            return None

    def step_once(self, now_monotonic: float | None = None) -> None:
        """Execute a single capture -> detect -> state machine -> persist cycle."""
        now_mono = time.monotonic() if now_monotonic is None else now_monotonic
        cfg = self._load_config()
        if cfg is None:
            return

        # Periodic retention cleanup (expired snapshots and closed alerts past retention)
        if now_mono - self._last_cleanup >= self.settings.cleanup_interval_seconds:
            self.snapshot_store.cleanup_expired(cfg.snapshot_retention_hours)
            self.cleanup_expired_alerts(cfg.alert_retention_days)
            self._last_cleanup = now_mono

        if not self.camera.is_open:
            self.camera.open()

        captured = self.camera.read() if self.camera.is_open else None
        if not validate_frame(captured, self.settings.max_frame_age_seconds):
            with self._lock:
                self._error_detail = self.camera.status_message
                self._item_in_region = False
                self._uncertain = True
                self._uncertainty_reason = (
                    f"{UNCERTAIN_MESSAGE} (camera frame missing, malformed, or stale)."
                )
            self.state_machine.update(
                detected_in_region=False,
                now_monotonic=now_mono,
                present_confirm_frames=cfg.present_confirm_frames,
                absence_delay_seconds=cfg.absence_delay_seconds,
                frame_valid=False,
            )
            return

        assert captured is not None
        frame = captured.image
        region = Region(x=cfg.region_x, y=cfg.region_y, w=cfg.region_w, h=cfg.region_h)

        if not self.detector.is_ready:
            with self._lock:
                self._error_detail = self.detector.status_message
                self._last_frame_at = datetime.now(UTC).isoformat()
                self._uncertain = True
                self._uncertainty_reason = f"{UNCERTAIN_MESSAGE} (detector not ready)."
                self._latest_frame = draw_monitored_region(frame, region, self.state_machine.state)
            return

        # Detect large camera-view shifts (sudden lighting shift, camera bump, blockage)
        scene_score = compute_scene_change_score(self._prev_raw_frame, frame)
        self._prev_raw_frame = frame.copy()

        t_start = time.perf_counter()
        try:
            detections = self.detector.detect(frame, cfg.target_class)
        except DetectorError as exc:
            with self._lock:
                self._error_detail = str(exc)
                self._uncertain = True
                self._uncertainty_reason = f"{UNCERTAIN_MESSAGE} (detector error)."
            return
        proc_ms = (time.perf_counter() - t_start) * 1000.0

        target = cfg.target_class.strip().lower()
        target_in_region = [
            det for det in detections if det.class_name == target and region.overlaps_box(det.bbox)
        ]
        matching = [det for det in target_in_region if det.confidence >= cfg.min_confidence]
        low_conf_only = len(matching) == 0 and len(target_in_region) > 0
        found = len(matching) > 0

        uncertain = False
        uncertainty_reason: str | None = None
        if scene_score >= SCENE_CHANGE_THRESHOLD:
            uncertain = True
            uncertainty_reason = (
                f"{UNCERTAIN_MESSAGE} (significant camera view or lighting change detected)."
            )
        elif low_conf_only:
            uncertain = True
            uncertainty_reason = (
                f"{UNCERTAIN_MESSAGE} (low-confidence detection below threshold "
                f"{cfg.min_confidence:.2f})."
            )

        now_utc = datetime.now(UTC)
        transition = self.state_machine.update(
            detected_in_region=found,
            now_monotonic=now_mono,
            present_confirm_frames=cfg.present_confirm_frames,
            absence_delay_seconds=cfg.absence_delay_seconds,
            frame_valid=not uncertain,
        )

        with self._lock:
            if found and not uncertain:
                self._last_present_at = now_utc
                self._possibly_absent_at = None
            elif (
                transition.previous_state == MonitorState.ITEM_PRESENT
                and transition.state == MonitorState.POSSIBLY_ABSENT
            ):
                self._possibly_absent_at = now_utc
            last_present = self._last_present_at
            possibly_absent = self._possibly_absent_at

        if transition.trigger_alert:
            self._persist_alert(
                cfg=cfg,
                frame=frame,
                region=region,
                episode_key=transition.episode_key,
                elapsed_seconds=transition.absence_elapsed_seconds,
                last_present_at=last_present,
                possibly_absent_at=possibly_absent,
            )
        elif transition.item_returned:
            self._record_return()

        annotated = draw_monitored_region(frame, region, transition.state)
        with self._lock:
            self._latest_frame = annotated
            self._last_frame_at = now_utc.isoformat()
            self._last_detection_count = len(detections)
            self._item_in_region = found
            self._absence_elapsed = transition.absence_elapsed_seconds
            self._processing_ms = round(proc_ms, 2)
            self._uncertain = uncertain
            self._uncertainty_reason = uncertainty_reason
            self._error_detail = None

    def _persist_alert(
        self,
        cfg: MonitorConfig,
        frame: np.ndarray,
        region: Region,
        episode_key: str | None,
        elapsed_seconds: float = 0.0,
        last_present_at: datetime | None = None,
        possibly_absent_at: datetime | None = None,
    ) -> None:
        key = episode_key or f"ep-{uuid.uuid4().hex}"
        snapshot_name: str | None = None
        if cfg.snapshots_enabled:
            annotated = draw_monitored_region(frame, region, MonitorState.ALERT)
            snapshot_name = self.snapshot_store.save_snapshot(annotated)

        is_demo = self.detector.name == "mock"
        model_name = cfg.model_name.strip() or self.detector.name
        model_version = cfg.model_version.strip() or (
            "mock-v1" if is_demo else (self.settings.model_sha256[:12] or "unversioned")
        )
        explanation = format_alert_explanation(elapsed_seconds, cfg.absence_delay_seconds)
        config_snapshot = json.dumps(
            {
                "target_class": cfg.target_class,
                "min_confidence": cfg.min_confidence,
                "absence_delay_seconds": cfg.absence_delay_seconds,
                "present_confirm_frames": cfg.present_confirm_frames,
                "region": [cfg.region_x, cfg.region_y, cfg.region_w, cfg.region_h],
            }
        )
        now_utc = datetime.now(UTC)

        try:
            with self.session_factory() as db:
                existing_active = db.execute(
                    select(AlertRecord).where(AlertRecord.is_active.is_(True)).limit(1)
                ).scalar_one_or_none()
                if existing_active is not None:
                    with self._lock:
                        self._active_alert_id = existing_active.id
                    return

                alert = AlertRecord(
                    target_class=cfg.target_class,
                    message=NEUTRAL_ALERT_MESSAGE,
                    explanation=explanation,
                    state=MonitorState.ALERT.value,
                    review_status=AlertReviewStatus.OPEN.value,
                    is_active=True,
                    is_demo=is_demo,
                    episode_key=key,
                    snapshot_filename=snapshot_name,
                    model_name=model_name,
                    model_version=model_version,
                    config_snapshot=config_snapshot,
                    last_present_at=last_present_at,
                    possibly_absent_at=possibly_absent_at,
                    triggered_at=now_utc,
                    version=1,
                )
                db.add(alert)
                db.flush()
                if last_present_at is not None:
                    db.add(
                        AlertEvent(
                            alert_id=alert.id,
                            event_type="LAST_PRESENT",
                            from_state=None,
                            to_state=MonitorState.ITEM_PRESENT.value,
                            actor_role="system",
                            note="Target item last confirmed present in monitored region.",
                            created_at=last_present_at,
                        )
                    )
                if possibly_absent_at is not None:
                    db.add(
                        AlertEvent(
                            alert_id=alert.id,
                            event_type="POSSIBLY_ABSENT",
                            from_state=MonitorState.ITEM_PRESENT.value,
                            to_state=MonitorState.POSSIBLY_ABSENT.value,
                            actor_role="system",
                            note="Target item first missed; waiting for confirmation delay.",
                            created_at=possibly_absent_at,
                        )
                    )
                db.add(
                    AlertEvent(
                        alert_id=alert.id,
                        event_type="ALERT_TRIGGERED",
                        from_state=MonitorState.POSSIBLY_ABSENT.value,
                        to_state=MonitorState.ALERT.value,
                        actor_role="system",
                        note=explanation,
                        created_at=now_utc,
                    )
                )
                db.commit()
                with self._lock:
                    self._active_alert_id = alert.id
        except IntegrityError:
            logger.info("Duplicate alert episode ignored.")
        except SQLAlchemyError:
            logger.warning("Database error while persisting alert.")
            with self._lock:
                self._error_detail = "Database error while recording alert."

    def _record_return(self) -> None:
        now = datetime.now(UTC)
        try:
            with self.session_factory() as db:
                active = db.execute(
                    select(AlertRecord)
                    .where(AlertRecord.is_active.is_(True))
                    .order_by(AlertRecord.triggered_at.desc())
                    .limit(1)
                ).scalar_one_or_none()
                if active is None:
                    return
                active.is_active = False
                active.returned_at = now
                active.state = MonitorState.ITEM_PRESENT.value
                active.version += 1
                db.add(
                    AlertEvent(
                        alert_id=active.id,
                        event_type="ITEM_RETURNED",
                        from_state=MonitorState.ALERT.value,
                        to_state=MonitorState.ITEM_PRESENT.value,
                        actor_role="system",
                        note="Target item detected again inside monitored area.",
                    )
                )
                db.commit()
        except SQLAlchemyError:
            logger.warning("Database error while recording item return.")
        finally:
            with self._lock:
                self._active_alert_id = None

    def cleanup_expired_alerts(self, retention_days: int) -> int:
        """Delete closed (inactive) alerts older than retention_days. Returns count removed."""
        cutoff = datetime.now(UTC) - timedelta(days=max(1, retention_days))
        try:
            with self.session_factory() as db:
                result = db.execute(
                    delete(AlertRecord).where(
                        AlertRecord.is_active.is_(False),
                        AlertRecord.triggered_at < cutoff,
                    )
                )
                db.commit()
                if isinstance(result, CursorResult):
                    return int(result.rowcount or 0)
                return 0
        except SQLAlchemyError:
            logger.warning("Database error during expired alert cleanup.")
            return 0

    def notify_alert_cleared(self, alert_id: int) -> None:
        with self._lock:
            if self._active_alert_id == alert_id:
                self._active_alert_id = None
                self.state_machine.clear_active_alert()

    def get_status(self) -> MonitorSnapshotStatus:
        with self._lock:
            cam_active = self.camera.is_open
            det_ready = self.detector.is_ready
            degraded = (not cam_active) or (not det_ready) or (self._error_detail is not None)
            mock_present = (
                self.detector.is_item_present_flag()
                if isinstance(self.detector, MockDetector)
                else None
            )
            return MonitorSnapshotStatus(
                state=self.state_machine.state.value,
                camera_active=cam_active,
                camera_status=self.camera.status_message,
                detector_mode=self.detector.name,
                detector_ready=det_ready,
                detector_status=self.detector.status_message,
                degraded=degraded,
                uncertain=self._uncertain,
                uncertainty_reason=self._uncertainty_reason,
                processing_ms=self._processing_ms,
                last_frame_at=self._last_frame_at,
                last_present_at=(
                    self._last_present_at.isoformat() if self._last_present_at else None
                ),
                possibly_absent_at=(
                    self._possibly_absent_at.isoformat() if self._possibly_absent_at else None
                ),
                last_detection_count=self._last_detection_count,
                item_detected_in_region=self._item_in_region,
                absence_elapsed_seconds=round(self._absence_elapsed, 2),
                active_alert_id=self._active_alert_id,
                mock_item_present=mock_present,
                error_detail=self._error_detail,
            )

    def get_latest_preview_jpeg(self) -> bytes | None:
        with self._lock:
            frame = self._latest_frame.copy() if self._latest_frame is not None else None
        if frame is None:
            return None
        ok, encoded = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 82])
        if not ok:
            return None
        return encoded.tobytes()

    def set_mock_presence(self, present: bool) -> dict[str, Any]:
        """Demo helper available only when running in mock detector mode."""
        if not isinstance(self.detector, MockDetector):
            raise RuntimeError("Mock presence toggle is only available in mock detector mode.")
        self.detector.set_item_present(present)
        return {"mock_item_present": present}

    def reset_demo_data(self) -> dict[str, Any]:
        """Clear ONLY demo alerts and restore staged item-present state.

        Strictly refuses to run outside mock/demo mode and NEVER deletes real event history.
        """
        if not isinstance(self.detector, MockDetector):
            raise RuntimeError("Reset demo is only available in demo (mock) mode.")
        removed = 0
        with self.session_factory() as db:
            result = db.execute(delete(AlertRecord).where(AlertRecord.is_demo.is_(True)))
            db.commit()
            if isinstance(result, CursorResult):
                removed = int(result.rowcount or 0)
        self.detector.set_item_present(True)
        with self._lock:
            self._active_alert_id = None
            self._absence_elapsed = 0.0
            self._uncertain = False
            self._uncertainty_reason = None
            self._possibly_absent_at = None
            self._last_present_at = datetime.now(UTC)
            self.state_machine.restore(MonitorState.ITEM_PRESENT, None)
        return {"removed_demo_alerts": removed, "state": MonitorState.ITEM_PRESENT.value}

    def run_setup_check(self, num_frames: int = 5) -> dict[str, Any]:
        """Short pre-monitoring detection check showing consistency in the selected region."""
        cfg = self._load_config()
        if cfg is None:
            return {"ready": False, "reason": "Configuration unavailable."}
        if not self.camera.is_open:
            self.camera.open()
        if not self.camera.is_open:
            return {
                "ready": False,
                "reason": self.camera.status_message,
                "frames_checked": 0,
                "frames_detected": 0,
            }
        if not self.detector.is_ready:
            return {
                "ready": False,
                "reason": self.detector.status_message,
                "frames_checked": 0,
                "frames_detected": 0,
            }

        region = Region(x=cfg.region_x, y=cfg.region_y, w=cfg.region_w, h=cfg.region_h)
        target = cfg.target_class.strip().lower()
        checked = 0
        detected = 0
        confidences: list[float] = []
        timings_ms: list[float] = []
        for _ in range(max(1, min(10, num_frames))):
            captured = self.camera.read()
            if not validate_frame(captured, self.settings.max_frame_age_seconds):
                continue
            assert captured is not None
            t0 = time.perf_counter()
            try:
                dets = self.detector.detect(captured.image, target)
            except DetectorError as exc:
                return {
                    "ready": False,
                    "reason": str(exc),
                    "frames_checked": checked,
                    "frames_detected": detected,
                }
            timings_ms.append((time.perf_counter() - t0) * 1000.0)
            checked += 1
            hits = [
                d
                for d in dets
                if d.class_name == target
                and d.confidence >= cfg.min_confidence
                and region.overlaps_box(d.bbox)
            ]
            if hits:
                detected += 1
                confidences.append(max(h.confidence for h in hits))

        avg_ms = round(sum(timings_ms) / len(timings_ms), 2) if timings_ms else None
        avg_conf = round(sum(confidences) / len(confidences), 3) if confidences else None
        consistent = checked > 0 and detected == checked
        return {
            "ready": True,
            "consistent": consistent,
            "frames_checked": checked,
            "frames_detected": detected,
            "avg_confidence": avg_conf,
            "avg_processing_ms": avg_ms,
            "detector_mode": self.detector.name,
            "target_class": cfg.target_class,
            "disclaimer": (
                "Setup checks confirm current visibility only and do not guarantee "
                "real-world detection accuracy."
            ),
        }
