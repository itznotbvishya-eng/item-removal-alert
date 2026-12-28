"""FastAPI application factory, security headers, HTML page routes, and graceful lifecycle."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.api import admin as admin_api
from app.api import auth as auth_api
from app.api import monitor as monitor_api
from app.core.config import Settings, get_settings
from app.core.security import LoginRateLimiter
from app.db.migrations import run_migrations
from app.db.models import UserRole
from app.db.session import create_db_engine, create_session_factory
from app.deps import AuthContext, get_db, get_optional_auth, has_any_users
from app.services.monitor import MonitorService

logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parent
TEMPLATES_DIR = BASE_DIR / "templates"
STATIC_DIR = BASE_DIR / "static"


def create_app(
    settings: Settings | None = None,
    camera: Any = None,
    detector: Any = None,
) -> FastAPI:
    """Create and configure the Item Removal Alert FastAPI application."""
    cfg = settings or get_settings()
    cfg.ensure_session_secret()

    engine = create_db_engine(cfg.database_url)
    session_factory = create_session_factory(engine)
    run_migrations(engine)

    monitor_service = MonitorService(
        settings=cfg,
        session_factory=session_factory,
        camera=camera,
        detector=detector,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        monitor_service.start()
        try:
            yield
        finally:
            monitor_service.stop()
            engine.dispose()

    application = FastAPI(
        title=cfg.app_name,
        version="1.0.0",
        docs_url=None if cfg.app_env == "production" else "/api/docs",
        redoc_url=None,
        lifespan=lifespan,
    )

    application.state.settings = cfg
    application.state.engine = engine
    application.state.session_factory = session_factory
    application.state.monitor = monitor_service
    application.state.login_limiter = LoginRateLimiter(
        max_attempts=cfg.login_max_attempts,
        window_seconds=cfg.login_window_seconds,
    )

    templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
    application.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @application.middleware("http")
    async def security_headers_middleware(request: Request, call_next: Any) -> Response:
        response: Response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["Permissions-Policy"] = "camera=(self), microphone=(), geolocation=()"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; "
            "img-src 'self' data:; "
            "style-src 'self'; "
            "script-src 'self'; "
            "connect-src 'self'; "
            "frame-ancestors 'none'; "
            "base-uri 'self'; "
            "form-action 'self'"
        )
        return response

    @application.exception_handler(SQLAlchemyError)
    async def database_exception_handler(_request: Request, _exc: SQLAlchemyError) -> JSONResponse:
        logger.warning("Database error handled safely")
        return JSONResponse(
            status_code=503,
            content={"detail": "Database temporarily unavailable. Please retry."},
        )

    @application.exception_handler(Exception)
    async def safe_exception_handler(_request: Request, _exc: Exception) -> JSONResponse:
        logger.exception("Unhandled server exception")
        return JSONResponse(
            status_code=500,
            content={"detail": "An internal error occurred. No internal details are exposed."},
        )

    application.include_router(auth_api.router)
    application.include_router(monitor_api.router)
    application.include_router(admin_api.router)

    @application.get("/setup", response_class=HTMLResponse)
    def setup_page(
        request: Request,
        db: Session = Depends(get_db),
    ) -> Response:
        if has_any_users(db):
            return RedirectResponse(url="/login", status_code=302)
        return templates.TemplateResponse(
            request=request,
            name="setup.html",
            context={"title": "First-Run Setup — Item Removal Alert"},
        )

    @application.get("/login", response_class=HTMLResponse)
    def login_page(
        request: Request,
        db: Session = Depends(get_db),
        auth: AuthContext | None = Depends(get_optional_auth),
    ) -> Response:
        if not has_any_users(db):
            return RedirectResponse(url="/setup", status_code=302)
        if auth is not None:
            return RedirectResponse(url="/", status_code=302)
        return templates.TemplateResponse(
            request=request,
            name="login.html",
            context={"title": "Sign In — Item Removal Alert"},
        )

    @application.get("/", response_class=HTMLResponse)
    def dashboard_page(
        request: Request,
        db: Session = Depends(get_db),
        auth: AuthContext | None = Depends(get_optional_auth),
    ) -> Response:
        if not has_any_users(db):
            return RedirectResponse(url="/setup", status_code=302)
        if auth is None:
            return RedirectResponse(url="/login", status_code=302)
        return templates.TemplateResponse(
            request=request,
            name="dashboard.html",
            context={
                "title": "Dashboard — Item Removal Alert",
                "user": auth.user,
                "csrf_token": auth.session.csrf_token,
                "detector_mode": cfg.detector_mode,
                "camera_mode": cfg.camera_mode,
            },
        )

    @application.get("/alerts", response_class=HTMLResponse)
    def alerts_page(
        request: Request,
        db: Session = Depends(get_db),
        auth: AuthContext | None = Depends(get_optional_auth),
    ) -> Response:
        if not has_any_users(db):
            return RedirectResponse(url="/setup", status_code=302)
        if auth is None:
            return RedirectResponse(url="/login", status_code=302)
        return templates.TemplateResponse(
            request=request,
            name="alerts.html",
            context={
                "title": "Alert History — Item Removal Alert",
                "user": auth.user,
                "csrf_token": auth.session.csrf_token,
            },
        )

    @application.get("/evaluation", response_class=HTMLResponse)
    def evaluation_page(
        request: Request,
        db: Session = Depends(get_db),
        auth: AuthContext | None = Depends(get_optional_auth),
    ) -> Response:
        if not has_any_users(db):
            return RedirectResponse(url="/setup", status_code=302)
        if auth is None:
            return RedirectResponse(url="/login", status_code=302)
        return templates.TemplateResponse(
            request=request,
            name="evaluation.html",
            context={
                "title": "Model Evaluation — Item Removal Alert",
                "user": auth.user,
                "csrf_token": auth.session.csrf_token,
            },
        )

    @application.get("/admin", response_class=HTMLResponse)
    def admin_page(
        request: Request,
        db: Session = Depends(get_db),
        auth: AuthContext | None = Depends(get_optional_auth),
    ) -> Response:
        if not has_any_users(db):
            return RedirectResponse(url="/setup", status_code=302)
        if auth is None:
            return RedirectResponse(url="/login", status_code=302)
        if auth.user.role != UserRole.ADMIN.value:
            return templates.TemplateResponse(
                request=request,
                name="forbidden.html",
                context={
                    "title": "Access Denied — Item Removal Alert",
                    "user": auth.user,
                    "csrf_token": auth.session.csrf_token,
                },
                status_code=403,
            )
        return templates.TemplateResponse(
            request=request,
            name="admin.html",
            context={
                "title": "Admin Settings — Item Removal Alert",
                "user": auth.user,
                "csrf_token": auth.session.csrf_token,
            },
        )

    return application


def get_app() -> FastAPI:
    """ASGI entrypoint helper for uvicorn: `uvicorn app.main:get_app --factory`."""
    return create_app()
