"""Tests for authentication, Argon2id hashing, CSRF, rate limiting, RBAC, and last-Admin guard."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.config import Settings
from app.core.security import hash_password, verify_password
from app.db.models import User, UserSession
from tests.conftest import create_and_login, setup_admin


def test_production_requires_session_secret() -> None:
    s = Settings(app_env="production", session_secret="")
    with pytest.raises(RuntimeError, match="SESSION_SECRET"):
        s.ensure_session_secret()


def test_argon2id_password_hashing() -> None:
    pw = "CollegeDemo2026"
    digest = hash_password(pw)
    assert digest.startswith("$argon2id$")
    assert pw not in digest
    assert verify_password(pw, digest) is True
    assert verify_password("WrongPass2026", digest) is False


def test_unauthenticated_routes_require_login(client: TestClient) -> None:
    assert client.get("/api/health").status_code == 200
    assert client.get("/api/status").status_code == 401
    assert client.get("/api/alerts").status_code == 401
    assert client.get("/api/admin/config").status_code == 401
    assert client.get("/api/admin/users").status_code == 401
    assert client.get("/api/preview/frame").status_code == 401

    page = client.get("/", follow_redirects=False)
    assert page.status_code == 302
    assert page.headers["location"] == "/setup"


def test_first_run_setup_locks_after_first_admin(app: Any, client: TestClient) -> None:
    csrf = setup_admin(client)
    assert csrf

    with app.state.session_factory() as db:
        admin = db.execute(select(User).where(User.username == "admin1")).scalar_one()
        assert admin.password_hash.startswith("$argon2id$")
        assert admin.role == "admin"

    second = client.post("/api/auth/setup", json={"username": "admin2", "password": "OtherPass123"})
    assert second.status_code == 403


def test_login_rotation_logout_and_csrf(app: Any, client: TestClient) -> None:
    setup_admin(client)
    old_cookie = client.cookies.get(app.state.settings.session_cookie_name)
    assert old_cookie is not None

    # Login rotates session token
    login_resp = client.post(
        "/api/auth/login", json={"username": "admin1", "password": "StrongPass123"}
    )
    assert login_resp.status_code == 200
    new_cookie = client.cookies.get(app.state.settings.session_cookie_name)
    assert new_cookie is not None
    assert new_cookie != old_cookie
    new_csrf = str(login_resp.json()["csrf_token"])

    # Logout without CSRF fails
    assert client.post("/api/auth/logout").status_code == 403
    # Logout with valid CSRF succeeds and invalidates session
    assert client.post("/api/auth/logout", headers={"X-CSRF-Token": new_csrf}).status_code == 200
    assert client.get("/api/auth/me").status_code == 401


def test_login_rate_limiting_and_generic_error(client: TestClient) -> None:
    setup_admin(client)
    client.cookies.clear()

    r1 = client.post("/api/auth/login", json={"username": "admin1", "password": "wrong"})
    r2 = client.post("/api/auth/login", json={"username": "nobody", "password": "wrong"})
    assert r1.status_code == 401
    assert r2.status_code == 401
    assert r1.json()["detail"] == r2.json()["detail"]

    r3 = client.post("/api/auth/login", json={"username": "admin1", "password": "wrong"})
    assert r3.status_code == 401
    r4 = client.post("/api/auth/login", json={"username": "admin1", "password": "StrongPass123"})
    assert r4.status_code == 429


def test_session_expiry_and_revoked_account(app: Any, client: TestClient) -> None:
    admin_csrf = setup_admin(client)
    viewer_client, _ = create_and_login(
        app, client, admin_csrf, "viewer1", "ViewerPass123", "viewer"
    )
    assert viewer_client.get("/api/status").status_code == 200

    # Expire viewer session in DB
    with app.state.session_factory() as db:
        sess = db.execute(select(UserSession).order_by(UserSession.id.desc()).limit(1)).scalar_one()
        sess.expires_at = datetime.now(UTC) - timedelta(minutes=5)
        db.commit()
    assert viewer_client.get("/api/status").status_code == 401

    # Re-login and disable user via Admin
    relogin = viewer_client.post(
        "/api/auth/login", json={"username": "viewer1", "password": "ViewerPass123"}
    )
    assert relogin.status_code == 200
    users = client.get("/api/admin/users").json()["items"]
    viewer_id = next(u["id"] for u in users if u["username"] == "viewer1")
    patch = client.patch(
        f"/api/admin/users/{viewer_id}",
        json={"is_active": False},
        headers={"X-CSRF-Token": admin_csrf},
    )
    assert patch.status_code == 200
    assert viewer_client.get("/api/status").status_code == 401


def test_rbac_matrix_and_last_admin_protection(app: Any, client: TestClient) -> None:
    admin_csrf = setup_admin(client)
    op_client, op_csrf = create_and_login(
        app, client, admin_csrf, "op1", "OperatorPass123", "operator"
    )
    vw_client, vw_csrf = create_and_login(app, client, admin_csrf, "vw1", "ViewerPass123", "viewer")

    # Viewer forbidden from admin routes & mock controls
    assert vw_client.get("/api/admin/config").status_code == 403
    assert vw_client.get("/api/admin/users").status_code == 403
    assert (
        vw_client.post(
            "/api/demo/mock-presence", json={"present": False}, headers={"X-CSRF-Token": vw_csrf}
        ).status_code
        == 403
    )

    # Operator forbidden from admin routes, allowed on mock control
    assert op_client.get("/api/admin/config").status_code == 403
    assert (
        op_client.post(
            "/api/demo/mock-presence", json={"present": True}, headers={"X-CSRF-Token": op_csrf}
        ).status_code
        == 200
    )

    # Last Admin cannot demote, disable, or delete self
    users = client.get("/api/admin/users").json()["items"]
    admin_id = next(u["id"] for u in users if u["username"] == "admin1")
    assert (
        client.patch(
            f"/api/admin/users/{admin_id}",
            json={"role": "operator"},
            headers={"X-CSRF-Token": admin_csrf},
        ).status_code
        == 409
    )
    assert (
        client.patch(
            f"/api/admin/users/{admin_id}",
            json={"is_active": False},
            headers={"X-CSRF-Token": admin_csrf},
        ).status_code
        == 409
    )
    assert (
        client.delete(
            f"/api/admin/users/{admin_id}",
            headers={"X-CSRF-Token": admin_csrf},
        ).status_code
        == 409
    )
