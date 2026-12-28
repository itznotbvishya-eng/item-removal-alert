"""Shared pytest fixtures: temporary SQLite DB, synthetic camera, and mock detector."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app
from app.services.camera import SyntheticCamera
from app.services.detector import MockDetector


@pytest.fixture()
def test_settings(tmp_path: Path) -> Settings:
    db_file = tmp_path / "test.db"
    snap_dir = tmp_path / "snapshots"
    return Settings(
        app_env="test",
        session_secret="test-only-random-secret-value-at-least-32-chars",
        database_url=f"sqlite:///{db_file.as_posix()}",
        snapshot_dir=str(snap_dir),
        detector_mode="mock",
        camera_mode="synthetic",
        start_monitor_worker=False,
        login_max_attempts=3,
        login_window_seconds=60,
        session_ttl_minutes=60,
    )


@pytest.fixture()
def mock_detector() -> MockDetector:
    return MockDetector(initial_present=True, confidence=0.92)


@pytest.fixture()
def synthetic_camera(mock_detector: MockDetector) -> SyntheticCamera:
    return SyntheticCamera(item_present_fn=mock_detector.is_item_present_flag)


@pytest.fixture()
def app(
    test_settings: Settings,
    synthetic_camera: SyntheticCamera,
    mock_detector: MockDetector,
) -> Any:
    return create_app(settings=test_settings, camera=synthetic_camera, detector=mock_detector)


@pytest.fixture()
def client(app: Any) -> Iterator[TestClient]:
    with TestClient(app) as c:
        yield c


def setup_admin(
    client: TestClient, username: str = "admin1", password: str = "StrongPass123"
) -> str:
    resp = client.post("/api/auth/setup", json={"username": username, "password": password})
    assert resp.status_code == 201, resp.text
    return str(resp.json()["csrf_token"])


def create_and_login(
    app: Any,
    admin_client: TestClient,
    admin_csrf: str,
    username: str,
    password: str,
    role: str,
) -> tuple[TestClient, str]:
    resp = admin_client.post(
        "/api/admin/users",
        json={"username": username, "password": password, "role": role},
        headers={"X-CSRF-Token": admin_csrf},
    )
    assert resp.status_code == 201, resp.text
    user_client = TestClient(app)
    login_resp = user_client.post(
        "/api/auth/login",
        json={"username": username, "password": password},
    )
    assert login_resp.status_code == 200, login_resp.text
    return user_client, str(login_resp.json()["csrf_token"])
