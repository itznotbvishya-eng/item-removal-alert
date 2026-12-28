"""Authentication, session verification, CSRF protection, and RBAC dependencies."""

from __future__ import annotations

from collections.abc import Callable, Generator
from dataclasses import dataclass
from datetime import UTC, datetime

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.security import constant_time_equal, hash_session_token, utc_now
from app.db.models import User, UserRole, UserSession


@dataclass(frozen=True)
class AuthContext:
    """Authenticated user and session bound to the current request."""

    user: User
    session: UserSession


def get_settings_dep(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def get_db(request: Request) -> Generator[Session, None, None]:
    factory = request.app.state.session_factory
    db = factory()
    try:
        yield db
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database temporarily unavailable. Please retry.",
        ) from exc
    finally:
        db.close()


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def get_optional_auth(
    request: Request,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
) -> AuthContext | None:
    """Return AuthContext if request carries a valid, unexpired, unrevoked session cookie."""
    raw_token = request.cookies.get(settings.session_cookie_name)
    if not raw_token:
        return None

    token_hash = hash_session_token(raw_token)
    sess = db.execute(
        select(UserSession).where(
            UserSession.token_hash == token_hash,
            UserSession.revoked.is_(False),
        )
    ).scalar_one_or_none()

    if sess is None:
        return None

    if _as_utc(sess.expires_at) <= utc_now():
        sess.revoked = True
        db.commit()
        return None

    user = db.get(User, sess.user_id)
    if user is None or not user.is_active:
        sess.revoked = True
        db.commit()
        return None

    return AuthContext(user=user, session=sess)


def require_auth(
    auth: AuthContext | None = Depends(get_optional_auth),
) -> AuthContext:
    """Enforce authentication (returns 401 when missing/expired/revoked)."""
    if auth is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required.",
        )
    return auth


def require_roles(*allowed: UserRole) -> Callable[..., AuthContext]:
    """Enforce server-side role authorization (401 if unauthenticated, 403 if forbidden)."""
    allowed_values = {role.value for role in allowed}

    def _checker(auth: AuthContext = Depends(require_auth)) -> AuthContext:
        if auth.user.role not in allowed_values:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not have permission to perform this action.",
            )
        return auth

    return _checker


def verify_csrf(request: Request, auth: AuthContext = Depends(require_auth)) -> None:
    """Require valid per-session CSRF token in X-CSRF-Token header for state-changing requests."""
    header_token = request.headers.get("X-CSRF-Token", "")
    if not constant_time_equal(header_token, auth.session.csrf_token):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid or missing CSRF token.",
        )


def has_any_users(db: Session) -> bool:
    """Return True if at least one user exists (used to lock down first-run setup)."""
    return db.execute(select(User.id).limit(1)).first() is not None
