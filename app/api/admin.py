"""Admin-only configuration and user/role management API routes."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.security import hash_password, validate_password_policy
from app.db.models import MonitorConfig, User, UserRole, UserSession
from app.deps import AuthContext, get_db, require_roles, verify_csrf
from app.schemas import CreateUserRequest, MonitorConfigUpdate, UpdateUserRequest
from app.services.monitor import MonitorService

router = APIRouter(prefix="/api/admin", tags=["admin"])


def _count_active_admins(db: Session) -> int:
    return int(
        db.execute(
            select(func.count(User.id)).where(
                User.role == UserRole.ADMIN.value,
                User.is_active.is_(True),
            )
        ).scalar_one()
    )


def _iso_utc(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC).isoformat()


@router.get("/config")
def get_config(
    db: Session = Depends(get_db),
    _auth: AuthContext = Depends(require_roles(UserRole.ADMIN)),
) -> dict[str, Any]:
    cfg = db.get(MonitorConfig, 1)
    if cfg is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Configuration missing.")
    return {
        "camera_label": cfg.camera_label,
        "target_class": cfg.target_class,
        "min_confidence": cfg.min_confidence,
        "present_confirm_frames": cfg.present_confirm_frames,
        "absence_delay_seconds": cfg.absence_delay_seconds,
        "region_x": cfg.region_x,
        "region_y": cfg.region_y,
        "region_w": cfg.region_w,
        "region_h": cfg.region_h,
        "preview_enabled": cfg.preview_enabled,
        "snapshots_enabled": cfg.snapshots_enabled,
        "snapshot_retention_hours": cfg.snapshot_retention_hours,
        "alert_retention_days": cfg.alert_retention_days,
        "updated_at": _iso_utc(cfg.updated_at),
    }


@router.put("/config")
def update_config(
    payload: MonitorConfigUpdate,
    db: Session = Depends(get_db),
    _auth: AuthContext = Depends(require_roles(UserRole.ADMIN)),
    _csrf: None = Depends(verify_csrf),
) -> dict[str, Any]:
    cfg = db.get(MonitorConfig, 1)
    if cfg is None:
        cfg = MonitorConfig(id=1)
        db.add(cfg)

    for field_name, value in payload.model_dump().items():
        setattr(cfg, field_name, value)
    db.commit()
    db.refresh(cfg)
    return {
        "camera_label": cfg.camera_label,
        "target_class": cfg.target_class,
        "min_confidence": cfg.min_confidence,
        "present_confirm_frames": cfg.present_confirm_frames,
        "absence_delay_seconds": cfg.absence_delay_seconds,
        "region_x": cfg.region_x,
        "region_y": cfg.region_y,
        "region_w": cfg.region_w,
        "region_h": cfg.region_h,
        "preview_enabled": cfg.preview_enabled,
        "snapshots_enabled": cfg.snapshots_enabled,
        "snapshot_retention_hours": cfg.snapshot_retention_hours,
        "alert_retention_days": cfg.alert_retention_days,
        "updated_at": _iso_utc(cfg.updated_at),
    }


@router.post("/snapshots/cleanup")
def run_snapshot_cleanup(
    request: Request,
    db: Session = Depends(get_db),
    _auth: AuthContext = Depends(require_roles(UserRole.ADMIN)),
    _csrf: None = Depends(verify_csrf),
) -> dict[str, int]:
    cfg = db.get(MonitorConfig, 1)
    hours = cfg.snapshot_retention_hours if cfg else 24
    monitor: MonitorService = request.app.state.monitor
    removed = monitor.snapshot_store.cleanup_expired(hours)
    return {"removed": removed}


@router.get("/users")
def list_users(
    db: Session = Depends(get_db),
    _auth: AuthContext = Depends(require_roles(UserRole.ADMIN)),
) -> dict[str, Any]:
    users = db.execute(select(User).order_by(User.id.asc())).scalars().all()
    return {
        "items": [
            {
                "id": u.id,
                "username": u.username,
                "role": u.role,
                "is_active": u.is_active,
                "created_at": _iso_utc(u.created_at),
            }
            for u in users
        ]
    }


@router.post("/users", status_code=status.HTTP_201_CREATED)
def create_user(
    payload: CreateUserRequest,
    db: Session = Depends(get_db),
    _auth: AuthContext = Depends(require_roles(UserRole.ADMIN)),
    _csrf: None = Depends(verify_csrf),
) -> dict[str, Any]:
    policy_err = validate_password_policy(payload.password)
    if policy_err:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=policy_err)

    user = User(
        username=payload.username.strip().lower(),
        password_hash=hash_password(payload.password),
        role=payload.role,
        is_active=True,
    )
    db.add(user)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A user with that username already exists.",
        ) from exc
    db.refresh(user)
    return {
        "id": user.id,
        "username": user.username,
        "role": user.role,
        "is_active": user.is_active,
    }


@router.patch("/users/{user_id}")
def update_user(
    user_id: int,
    payload: UpdateUserRequest,
    db: Session = Depends(get_db),
    _auth: AuthContext = Depends(require_roles(UserRole.ADMIN)),
    _csrf: None = Depends(verify_csrf),
) -> dict[str, Any]:
    target = db.get(User, user_id)
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")

    was_active_admin = target.role == UserRole.ADMIN.value and target.is_active
    new_role = payload.role if payload.role is not None else target.role
    new_active = payload.is_active if payload.is_active is not None else target.is_active
    will_be_active_admin = new_role == UserRole.ADMIN.value and new_active

    if was_active_admin and not will_be_active_admin and _count_active_admins(db) <= 1:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot demote or disable the last active Admin account.",
        )

    revoke_sessions = False
    if payload.role is not None:
        target.role = payload.role
    if payload.is_active is not None:
        if not payload.is_active and target.is_active:
            revoke_sessions = True
        target.is_active = payload.is_active
    if payload.password is not None:
        policy_err = validate_password_policy(payload.password)
        if policy_err:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=policy_err)
        target.password_hash = hash_password(payload.password)
        revoke_sessions = True

    if revoke_sessions:
        db.execute(update(UserSession).where(UserSession.user_id == target.id).values(revoked=True))

    db.commit()
    db.refresh(target)
    return {
        "id": target.id,
        "username": target.username,
        "role": target.role,
        "is_active": target.is_active,
    }


@router.delete("/users/{user_id}")
def delete_user(
    user_id: int,
    db: Session = Depends(get_db),
    _auth: AuthContext = Depends(require_roles(UserRole.ADMIN)),
    _csrf: None = Depends(verify_csrf),
) -> dict[str, str]:
    target = db.get(User, user_id)
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")

    if target.role == UserRole.ADMIN.value and target.is_active and _count_active_admins(db) <= 1:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot delete the last active Admin account.",
        )

    db.delete(target)
    db.commit()
    return {"status": "deleted"}
