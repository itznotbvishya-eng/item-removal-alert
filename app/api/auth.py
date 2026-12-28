"""Authentication API routes: first-run setup, login (rate-limited + rotation), logout, me."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.security import (
    LoginRateLimiter,
    generate_csrf_token,
    generate_session_token,
    hash_password,
    hash_session_token,
    needs_rehash,
    session_expiry,
    validate_password_policy,
    verify_password,
    verify_password_dummy,
)
from app.db.models import User, UserRole, UserSession
from app.deps import AuthContext, get_db, get_settings_dep, has_any_users, require_auth, verify_csrf
from app.schemas import LoginRequest, SetupRequest

router = APIRouter(prefix="/api/auth", tags=["auth"])


def _client_key(request: Request, username: str) -> str:
    host = request.client.host if request.client else "unknown"
    return f"{host}:{username.strip().lower()}"


def _ip_key(request: Request) -> str:
    host = request.client.host if request.client else "unknown"
    return f"ip:{host}"


def _set_session_cookie(
    response: Response,
    request: Request,
    settings: Settings,
    raw_token: str,
) -> None:
    is_secure = settings.app_https_only or (request.url.scheme == "https")
    response.set_cookie(
        key=settings.session_cookie_name,
        value=raw_token,
        httponly=True,
        secure=is_secure,
        samesite="lax",
        max_age=settings.session_ttl_minutes * 60,
        path="/",
    )


def _create_session_for_user(db: Session, user: User, settings: Settings) -> tuple[str, str]:
    raw_token = generate_session_token()
    csrf = generate_csrf_token()
    db.add(
        UserSession(
            token_hash=hash_session_token(raw_token),
            user_id=user.id,
            csrf_token=csrf,
            expires_at=session_expiry(settings.session_ttl_minutes),
            revoked=False,
        )
    )
    db.commit()
    return raw_token, csrf


@router.post("/setup", status_code=status.HTTP_201_CREATED)
def first_run_setup(
    payload: SetupRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
) -> dict[str, object]:
    """Create the initial Admin account. Permanently disabled once any user exists."""
    if has_any_users(db):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Initial setup has already been completed.",
        )

    policy_err = validate_password_policy(payload.password)
    if policy_err:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=policy_err)

    user = User(
        username=payload.username.strip().lower(),
        password_hash=hash_password(payload.password),
        role=UserRole.ADMIN.value,
        is_active=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    raw_token, csrf = _create_session_for_user(db, user, settings)
    _set_session_cookie(response, request, settings, raw_token)
    return {
        "user": {"id": user.id, "username": user.username, "role": user.role},
        "csrf_token": csrf,
    }


@router.post("/login")
def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
) -> dict[str, object]:
    """Authenticate user with rate limiting, generic failure message, and session rotation."""
    limiter: LoginRateLimiter = request.app.state.login_limiter
    ip_k = _ip_key(request)
    user_k = _client_key(request, payload.username)

    if limiter.is_limited(ip_k) or limiter.is_limited(user_k):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many failed login attempts. Please wait and try again.",
        )

    username = payload.username.strip().lower()
    user = db.execute(select(User).where(User.username == username)).scalar_one_or_none()

    if user is None:
        verify_password_dummy(payload.password)
        limiter.record_failure(ip_k)
        limiter.record_failure(user_k)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password.",
        )

    if not user.is_active or not verify_password(payload.password, user.password_hash):
        limiter.record_failure(ip_k)
        limiter.record_failure(user_k)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password.",
        )

    if needs_rehash(user.password_hash):
        user.password_hash = hash_password(payload.password)
        db.commit()

    # Rotate any existing session presented by the client
    old_token = request.cookies.get(settings.session_cookie_name)
    if old_token:
        old_sess = db.execute(
            select(UserSession).where(UserSession.token_hash == hash_session_token(old_token))
        ).scalar_one_or_none()
        if old_sess is not None:
            old_sess.revoked = True
            db.commit()

    limiter.reset(user_k)
    raw_token, csrf = _create_session_for_user(db, user, settings)
    _set_session_cookie(response, request, settings, raw_token)
    return {
        "user": {"id": user.id, "username": user.username, "role": user.role},
        "csrf_token": csrf,
    }


@router.post("/logout")
def logout(
    response: Response,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
    auth: AuthContext = Depends(require_auth),
    _csrf: None = Depends(verify_csrf),
) -> dict[str, str]:
    """Revoke current session and clear cookie."""
    auth.session.revoked = True
    db.commit()
    response.delete_cookie(key=settings.session_cookie_name, path="/")
    return {"status": "logged_out"}


@router.get("/me")
def me(auth: AuthContext = Depends(require_auth)) -> dict[str, object]:
    """Return current authenticated user metadata and CSRF token."""
    return {
        "user": {
            "id": auth.user.id,
            "username": auth.user.username,
            "role": auth.user.role,
        },
        "csrf_token": auth.session.csrf_token,
    }
