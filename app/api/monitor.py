"""Authenticated monitoring status, preview, alert history, and operator review routes."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

import cv2
import numpy as np
from fastapi import (
    APIRouter,
    Depends,
    File,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
    status,
)
from fastapi.responses import FileResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import (
    AlertEvent,
    AlertRecord,
    AlertReviewStatus,
    EvaluationRecord,
    MonitorConfig,
    MonitorState,
    UserRole,
)
from app.deps import AuthContext, get_db, require_auth, require_roles, verify_csrf
from app.schemas import AlertReviewRequest, LocalCameraEventRequest, MockPresenceRequest
from app.services.detector import DetectorError, Region
from app.services.monitor import NEUTRAL_ALERT_MESSAGE, MonitorService

MAX_FRAME_UPLOAD_BYTES = 2 * 1024 * 1024

router = APIRouter(prefix="/api", tags=["monitor"])


def _iso_utc(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC).isoformat()


def _serialize_alert(alert: AlertRecord, include_events: bool = False) -> dict[str, Any]:
    parsed_cfg: dict[str, Any] | None = None
    if alert.config_snapshot:
        try:
            parsed_cfg = json.loads(alert.config_snapshot)
        except ValueError:
            parsed_cfg = None
    data: dict[str, Any] = {
        "id": alert.id,
        "target_class": alert.target_class,
        "message": alert.message,
        "explanation": alert.explanation or "",
        "state": alert.state,
        "review_status": alert.review_status,
        "is_active": alert.is_active,
        "is_demo": bool(alert.is_demo),
        "has_snapshot": bool(alert.snapshot_filename),
        "model_name": alert.model_name or "",
        "model_version": alert.model_version or "",
        "config_snapshot": parsed_cfg,
        "last_present_at": _iso_utc(alert.last_present_at),
        "possibly_absent_at": _iso_utc(alert.possibly_absent_at),
        "triggered_at": _iso_utc(alert.triggered_at),
        "returned_at": _iso_utc(alert.returned_at),
        "reviewed_at": _iso_utc(alert.reviewed_at),
        "reviewed_by_role": alert.reviewed_by_role,
        "review_note": alert.review_note,
        "version": alert.version,
    }
    if include_events:
        data["events"] = [
            {
                "id": ev.id,
                "event_type": ev.event_type,
                "from_state": ev.from_state,
                "to_state": ev.to_state,
                "actor_role": ev.actor_role,
                "note": ev.note,
                "created_at": _iso_utc(ev.created_at),
            }
            for ev in alert.events
        ]
    return data


@router.get("/health")
def health_check() -> dict[str, str]:
    """Unauthenticated health probe (exposes no secrets or internal state)."""
    return {"status": "ok"}


@router.get("/status")
def get_monitor_status(
    request: Request,
    db: Session = Depends(get_db),
    _auth: AuthContext = Depends(require_auth),
) -> dict[str, Any]:
    """Return current camera/detector health and item absence state."""
    monitor: MonitorService = request.app.state.monitor
    cfg = db.get(MonitorConfig, 1)
    snap = monitor.get_status()
    return {
        "state": snap.state,
        "camera_active": snap.camera_active,
        "camera_status": snap.camera_status,
        "detector_mode": snap.detector_mode,
        "detector_ready": snap.detector_ready,
        "detector_status": snap.detector_status,
        "degraded": snap.degraded,
        "uncertain": snap.uncertain,
        "uncertainty_reason": snap.uncertainty_reason,
        "processing_ms": snap.processing_ms,
        "last_frame_at": snap.last_frame_at,
        "last_present_at": snap.last_present_at,
        "possibly_absent_at": snap.possibly_absent_at,
        "last_detection_count": snap.last_detection_count,
        "item_detected_in_region": snap.item_detected_in_region,
        "absence_elapsed_seconds": snap.absence_elapsed_seconds,
        "active_alert_id": snap.active_alert_id,
        "mock_item_present": snap.mock_item_present,
        "error_detail": snap.error_detail,
        "disclaimer": (
            "This system reports whether a configured object is absent from a marked area. "
            "It cannot determine why the object moved and is strictly for human review."
        ),
        "config": {
            "camera_label": cfg.camera_label if cfg else "Fixed Camera 1",
            "target_class": cfg.target_class if cfg else "laptop",
            "min_confidence": cfg.min_confidence if cfg else 0.55,
            "present_confirm_frames": cfg.present_confirm_frames if cfg else 3,
            "absence_delay_seconds": cfg.absence_delay_seconds if cfg else 10.0,
            "region_x": cfg.region_x if cfg else 0.25,
            "region_y": cfg.region_y if cfg else 0.25,
            "region_w": cfg.region_w if cfg else 0.50,
            "region_h": cfg.region_h if cfg else 0.50,
            "preview_enabled": bool(cfg.preview_enabled) if cfg else False,
            "snapshots_enabled": bool(cfg.snapshots_enabled) if cfg else False,
            "snapshot_retention_hours": cfg.snapshot_retention_hours if cfg else 24,
            "alert_retention_days": cfg.alert_retention_days if cfg else 30,
            "model_name": cfg.model_name if cfg else "",
            "model_version": cfg.model_version if cfg else "",
        },
    }


@router.get("/preview/frame")
def get_preview_frame(
    request: Request,
    db: Session = Depends(get_db),
    _auth: AuthContext = Depends(require_auth),
) -> Response:
    """Return latest preview frame with monitored region overlay ONLY when enabled by Admin."""
    cfg = db.get(MonitorConfig, 1)
    if cfg is None or not cfg.preview_enabled:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Live preview is disabled by privacy configuration.",
        )
    monitor: MonitorService = request.app.state.monitor
    jpeg = monitor.get_latest_preview_jpeg()
    if jpeg is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="No valid camera frame is currently available.",
        )
    return Response(
        content=jpeg,
        media_type="image/jpeg",
        headers={"Cache-Control": "no-store, max-age=0"},
    )


@router.get("/alerts")
def list_alerts(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    active_only: bool = Query(default=False),
    db: Session = Depends(get_db),
    _auth: AuthContext = Depends(require_auth),
) -> dict[str, Any]:
    """Return bounded, paginated alert history."""
    stmt = select(AlertRecord)
    count_stmt = select(func.count(AlertRecord.id))
    if active_only:
        stmt = stmt.where(AlertRecord.is_active.is_(True))
        count_stmt = count_stmt.where(AlertRecord.is_active.is_(True))

    total = int(db.execute(count_stmt).scalar_one())
    offset = (page - 1) * page_size
    rows = (
        db.execute(
            stmt.order_by(AlertRecord.triggered_at.desc(), AlertRecord.id.desc())
            .offset(offset)
            .limit(page_size)
        )
        .scalars()
        .all()
    )
    return {
        "items": [_serialize_alert(r) for r in rows],
        "page": page,
        "page_size": page_size,
        "total": total,
    }


@router.get("/alerts/{alert_id}")
def get_alert(
    alert_id: int,
    db: Session = Depends(get_db),
    _auth: AuthContext = Depends(require_auth),
) -> dict[str, Any]:
    """Return single alert with append-only state/review history."""
    alert = db.get(AlertRecord, alert_id)
    if alert is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Alert not found.")
    return _serialize_alert(alert, include_events=True)


@router.get("/alerts/{alert_id}/snapshot")
def get_alert_snapshot(
    alert_id: int,
    request: Request,
    db: Session = Depends(get_db),
    _auth: AuthContext = Depends(require_auth),
) -> FileResponse:
    """Serve an alert snapshot strictly to authenticated users with path traversal protection."""
    alert = db.get(AlertRecord, alert_id)
    if alert is None or not alert.snapshot_filename:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Snapshot not found.")

    monitor: MonitorService = request.app.state.monitor
    path = monitor.snapshot_store.resolve_snapshot(alert.snapshot_filename)
    if path is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Snapshot is unavailable or expired.",
        )
    return FileResponse(
        path=path,
        media_type="image/jpeg",
        headers={"Cache-Control": "no-store, max-age=0"},
    )


@router.post("/alerts/{alert_id}/review")
def review_alert(
    alert_id: int,
    payload: AlertReviewRequest,
    request: Request,
    db: Session = Depends(get_db),
    auth: AuthContext = Depends(require_roles(UserRole.ADMIN, UserRole.OPERATOR)),
    _csrf: None = Depends(verify_csrf),
) -> dict[str, Any]:
    """Allow Operator/Admin to acknowledge, dismiss, or mark an alert as authorized pickup."""
    alert = db.get(AlertRecord, alert_id)
    if alert is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Alert not found.")

    if alert.version != payload.expected_version:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This alert was updated by another user. Refresh and try again.",
        )

    action_map = {
        "acknowledge": (AlertReviewStatus.ACKNOWLEDGED.value, False),
        "dismiss": (AlertReviewStatus.DISMISSED.value, True),
        "authorized_pickup": (AlertReviewStatus.AUTHORIZED_PICKUP.value, True),
    }
    new_review_status, clears_active = action_map[payload.action]
    prev_state = alert.state
    alert.review_status = new_review_status
    alert.reviewed_at = datetime.now(UTC)
    alert.reviewed_by_role = auth.user.role
    clean_note = payload.note.strip()
    alert.review_note = clean_note if clean_note else None
    if clears_active:
        alert.is_active = False
        alert.state = MonitorState.CLEARED.value
    alert.version += 1

    db.add(
        AlertEvent(
            alert_id=alert.id,
            event_type=f"REVIEW_{new_review_status}",
            from_state=prev_state,
            to_state=alert.state,
            actor_role=auth.user.role,
            note=clean_note or f"Marked as {new_review_status.lower().replace('_', ' ')}.",
        )
    )
    db.commit()
    db.refresh(alert)

    if clears_active:
        monitor: MonitorService = request.app.state.monitor
        monitor.notify_alert_cleared(alert.id)

    return _serialize_alert(alert, include_events=True)


@router.post("/demo/mock-presence")
def toggle_mock_presence(
    payload: MockPresenceRequest,
    request: Request,
    _auth: AuthContext = Depends(require_roles(UserRole.ADMIN, UserRole.OPERATOR)),
    _csrf: None = Depends(verify_csrf),
) -> dict[str, Any]:
    """Toggle simulated object presence when running in mock detector mode."""
    monitor: MonitorService = request.app.state.monitor
    try:
        return monitor.set_mock_presence(payload.present)
    except RuntimeError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc


@router.post("/demo/reset")
def reset_demo(
    request: Request,
    _auth: AuthContext = Depends(require_roles(UserRole.ADMIN, UserRole.OPERATOR)),
    _csrf: None = Depends(verify_csrf),
) -> dict[str, Any]:
    """Clear ONLY demo alerts and restore staged item-present state (mock mode only)."""
    monitor: MonitorService = request.app.state.monitor
    try:
        return monitor.reset_demo_data()
    except RuntimeError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc


@router.get("/evaluations")
def list_evaluations(
    db: Session = Depends(get_db),
    _auth: AuthContext = Depends(require_auth),
) -> dict[str, Any]:
    """Return actual saved model evaluations (empty list when not evaluated yet)."""
    rows = (
        db.execute(
            select(EvaluationRecord).order_by(
                EvaluationRecord.evaluated_at.desc(), EvaluationRecord.id.desc()
            )
        )
        .scalars()
        .all()
    )
    items: list[dict[str, Any]] = []
    for row in rows:
        try:
            lighting = json.loads(row.lighting_metrics_json or "{}")
        except ValueError:
            lighting = {}
        try:
            scenarios = json.loads(row.scenario_metrics_json or "{}")
        except ValueError:
            scenarios = {}
        items.append(
            {
                "id": row.id,
                "model_name": row.model_name,
                "model_version": row.model_version,
                "dataset_name": row.dataset_name,
                "dataset_version": row.dataset_version,
                "evaluated_at": _iso_utc(row.evaluated_at),
                "precision": row.precision,
                "recall": row.recall,
                "false_alert_rate": row.false_alert_rate,
                "missed_detection_rate": row.missed_detection_rate,
                "processing_ms": row.processing_ms,
                "lighting_metrics": lighting,
                "scenario_metrics": scenarios,
                "notes": row.notes,
            }
        )
    return {"items": items, "total": len(items)}


@router.post("/alerts/local-event")
def record_local_camera_event(
    payload: LocalCameraEventRequest,
    db: Session = Depends(get_db),
    auth: AuthContext = Depends(require_roles(UserRole.ADMIN, UserRole.OPERATOR)),
    _csrf: None = Depends(verify_csrf),
) -> dict[str, Any]:
    """Persist metadata-only alert trigger/return from browser-local camera processing.

    No camera frames or video bytes are ever sent to or stored by this endpoint.
    """
    if payload.event_type == "trigger":
        existing_active = db.execute(
            select(AlertRecord).where(AlertRecord.is_active.is_(True)).limit(1)
        ).scalar_one_or_none()
        if existing_active is not None:
            return {"status": "duplicate_ignored", "alert": _serialize_alert(existing_active)}

        cfg = db.get(MonitorConfig, 1)
        target_class = cfg.target_class if cfg else "object"
        alert = AlertRecord(
            target_class=target_class,
            message=NEUTRAL_ALERT_MESSAGE,
            state=MonitorState.ALERT.value,
            review_status=AlertReviewStatus.OPEN.value,
            is_active=True,
            episode_key=f"local-{payload.episode_key}",
            snapshot_filename=None,
            triggered_at=datetime.now(UTC),
            version=1,
        )
        db.add(alert)
        db.flush()
        db.add(
            AlertEvent(
                alert_id=alert.id,
                event_type="ALERT_TRIGGERED",
                from_state=MonitorState.POSSIBLY_ABSENT.value,
                to_state=MonitorState.ALERT.value,
                actor_role=auth.user.role,
                note=f"{NEUTRAL_ALERT_MESSAGE} (local browser camera mode; no frames uploaded)",
            )
        )
        db.commit()
        db.refresh(alert)
        return {"status": "created", "alert": _serialize_alert(alert)}

    active = db.execute(
        select(AlertRecord)
        .where(AlertRecord.is_active.is_(True))
        .order_by(AlertRecord.triggered_at.desc())
        .limit(1)
    ).scalar_one_or_none()
    if active is None:
        return {"status": "no_active_alert"}

    active.is_active = False
    active.returned_at = datetime.now(UTC)
    active.state = MonitorState.ITEM_PRESENT.value
    active.version += 1
    db.add(
        AlertEvent(
            alert_id=active.id,
            event_type="ITEM_RETURNED",
            from_state=MonitorState.ALERT.value,
            to_state=MonitorState.ITEM_PRESENT.value,
            actor_role=auth.user.role,
            note="Target item returned inside monitored area (local browser camera mode).",
        )
    )
    db.commit()
    db.refresh(active)
    return {"status": "returned", "alert": _serialize_alert(active)}


@router.post("/detect/frame")
async def detect_local_frame(
    request: Request,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    _auth: AuthContext = Depends(require_roles(UserRole.ADMIN, UserRole.OPERATOR)),
    _csrf: None = Depends(verify_csrf),
) -> dict[str, Any]:
    """Run local ONNX object inference on one uploaded browser-camera frame in memory.

    Frames are NEVER written to disk or stored. Refuses to silently substitute mock
    results when a real model is unavailable.
    """
    monitor: MonitorService = request.app.state.monitor
    detector = monitor.detector
    if detector.name != "opencv_dnn" or not detector.is_ready:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "Real ONNX detector is not configured or ready "
                f"({detector.status_message}). Switch to Demo Mode or configure MODEL_PATH "
                "and MODEL_SHA256 in .env."
            ),
        )

    raw = await file.read(MAX_FRAME_UPLOAD_BYTES + 1)
    if not raw or len(raw) > MAX_FRAME_UPLOAD_BYTES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Frame image is empty or exceeds the 2 MB limit.",
        )

    np_buf = np.frombuffer(raw, dtype=np.uint8)
    frame = cv2.imdecode(np_buf, cv2.IMREAD_COLOR)
    if frame is None or frame.size == 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded file could not be decoded as a valid image frame.",
        )

    cfg = db.get(MonitorConfig, 1)
    target_class = cfg.target_class if cfg else "laptop"
    min_conf = cfg.min_confidence if cfg else 0.55
    region = Region(
        x=cfg.region_x if cfg else 0.25,
        y=cfg.region_y if cfg else 0.25,
        w=cfg.region_w if cfg else 0.50,
        h=cfg.region_h if cfg else 0.50,
    )

    try:
        detections = detector.detect(frame, target_class)
    except DetectorError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Real detector inference failed: {exc}",
        ) from exc

    matched = [
        {
            "class_name": d.class_name,
            "confidence": round(d.confidence, 4),
            "bbox": [
                round(d.bbox.x1, 4),
                round(d.bbox.y1, 4),
                round(d.bbox.x2, 4),
                round(d.bbox.y2, 4),
            ],
            "in_region": region.overlaps_box(d.bbox),
        }
        for d in detections
        if d.confidence >= min_conf
    ]
    return {
        "detector_mode": detector.name,
        "target_class": target_class,
        "min_confidence": min_conf,
        "found_in_region": any(item["in_region"] for item in matched),
        "detections": matched,
    }
