"""FastAPI application entry point for Blood Donor Match."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
import asyncio
import logging
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.config import PROJECT_ROOT, Settings, get_settings
from app.database import (
    DatabaseInitializationError,
    SessionLocal,
    build_session_factory,
    build_sqlite_engine,
    engine as default_engine,
    init_db,
)
from app.models import User
from app.routers.auth import router as auth_router
from app.routers.donors import router as donors_router
from app.routers.hospitals import router as hospitals_router
from app.routers.platform import router as platform_router
from app.routers.public_hub import router as public_hub_router
from app.routers.requests import router as requests_router
from app.routers.whatsapp import router as whatsapp_router
from app.schemas import HealthResponse
from app.security.dependencies import get_request_db
from app.security.rate_limit import LoginRateLimiter

logger = logging.getLogger(__name__)

FRONTEND_DIR = PROJECT_ROOT / "frontend"
FRONTEND_INDEX = FRONTEND_DIR / "index.html"

_SENSITIVE_ERROR_FIELDS: frozenset[str] = frozenset(
    {
        "password",
        "confirm_password",
        "password_hash",
        "secret_key",
        "access_token",
        "authorization",
    }
)


def _redact_sensitive_data(value: Any) -> Any:
    """Recursively strip sensitive keys from nested dictionaries or lists."""
    if isinstance(value, dict):
        return {
            k: "[REDACTED]"
            if str(k).lower() in _SENSITIVE_ERROR_FIELDS
            else _redact_sensitive_data(v)
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [_redact_sensitive_data(v) for v in value]
    return value


def _sanitize_validation_errors(raw_errors: list[Any]) -> list[dict[str, Any]]:
    """Strip sensitive input values (such as passwords) from 422 validation errors."""
    sanitized: list[dict[str, Any]] = []
    for err in raw_errors:
        item = dict(err)
        loc = item.get("loc", ())
        loc_names = {str(part).lower() for part in loc}

        if "ctx" in item and isinstance(item["ctx"], dict):
            item["ctx"] = {
                k: (str(v) if isinstance(v, Exception) else v)
                for k, v in item["ctx"].items()
            }

        if loc_names & _SENSITIVE_ERROR_FIELDS:
            item.pop("input", None)
        elif "input" in item:
            item["input"] = _redact_sensitive_data(item["input"])

        sanitized.append(item)
    return sanitized


def create_app(custom_settings: Settings | None = None) -> FastAPI:
    """Create and configure the FastAPI application instance."""
    active_settings = custom_settings or get_settings()

    if custom_settings is None:
        app_engine = default_engine
        app_session_factory = SessionLocal
    else:
        app_engine = build_sqlite_engine(
            active_settings.database_path,
            echo=active_settings.debug,
        )
        app_session_factory = build_session_factory(app_engine)

    login_rate_limiter = LoginRateLimiter(
        max_attempts=active_settings.login_rate_limit_attempts,
        window_seconds=active_settings.login_rate_limit_window_seconds,
    )

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        application.state.settings = active_settings
        application.state.engine = app_engine
        application.state.session_factory = app_session_factory
        application.state.login_rate_limiter = login_rate_limiter
        demo_seed_task: asyncio.Task[None] | None = None

        try:
            init_db(
                target_engine=app_engine,
                database_path=active_settings.database_path,
            )
            if active_settings.app_env == "development" and active_settings.enable_demo_data:
                def seed_demo_database() -> None:
                    from seed import seed_demo_dataset

                    try:
                        with app_session_factory() as seed_session:
                            user_count = seed_session.scalar(
                                select(func.count()).select_from(User)
                            )
                            if user_count == 0:
                                seed_demo_dataset(seed_session)
                                logger.info("Initialized demo dataset on empty database.")
                    except (SQLAlchemyError, OSError, RuntimeError, ValueError):
                        logger.exception("Background demo dataset initialization failed.")

                demo_seed_task = asyncio.create_task(
                    asyncio.to_thread(seed_demo_database),
                    name="demo-dataset-seed",
                )
                application.state.demo_seed_task = demo_seed_task
        except DatabaseInitializationError as exc:
            logger.error("Application startup aborted: %s", exc)
            app_engine.dispose()
            raise

        try:
            yield
        finally:
            if demo_seed_task is not None and not demo_seed_task.done():
                demo_seed_task.cancel()
                try:
                    await demo_seed_task
                except asyncio.CancelledError:
                    pass
            app_engine.dispose()
            logger.info("SQLite database connections closed cleanly.")

    application = FastAPI(
        title=active_settings.app_name,
        version=active_settings.app_version,
        description=(
            "Local backend API and web platform for matching urgent hospital "
            "blood requests with compatible, eligible nearby donors."
        ),
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
        lifespan=lifespan,
    )

    application.state.settings = active_settings
    application.state.engine = app_engine
    application.state.session_factory = app_session_factory
    application.state.login_rate_limiter = login_rate_limiter

    if FRONTEND_DIR.is_dir():
        application.mount(
            "/static",
            StaticFiles(directory=str(FRONTEND_DIR)),
            name="static",
        )

    @application.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        _request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content={"detail": _sanitize_validation_errors(list(exc.errors()))},
        )

    @application.get("/", include_in_schema=False)
    @application.get("/donor", include_in_schema=False)
    @application.get("/hospital", include_in_schema=False)
    def serve_frontend() -> FileResponse:
        return FileResponse(FRONTEND_INDEX, media_type="text/html")

    @application.get(
        "/health",
        response_model=HealthResponse,
        tags=["System"],
        summary="Verify API and local SQLite database health",
    )
    def health_check(
        request: Request,
        db: Session = Depends(get_request_db),
    ) -> HealthResponse:
        settings: Settings = request.app.state.settings
        try:
            db.execute(text("SELECT 1"))
            fk_status = db.execute(text("PRAGMA foreign_keys")).scalar()
        except SQLAlchemyError as exc:
            logger.error("Database health check failed: %s", exc)
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=f"Local SQLite database unavailable: {exc}",
            ) from exc

        return HealthResponse(
            status="ok",
            app=settings.app_name,
            version=settings.app_version,
            environment=settings.app_env,
            database="connected",
            foreign_keys_enabled=bool(fk_status == 1),
        )

    @application.post(
        "/demo/seed",
        tags=["System"],
        summary="Idempotently initialize demo hospitals, 36 donors, and sample requests",
    )
    def seed_demo_endpoint(
        request: Request,
        db: Session = Depends(get_request_db),
    ) -> dict[str, object]:
        if (
            request.app.state.settings.app_env == "production"
            or not request.app.state.settings.enable_demo_data
        ):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Demo data seeding is disabled.",
            )

        from seed import seed_demo_dataset

        return seed_demo_dataset(db)

    application.include_router(auth_router)
    application.include_router(donors_router)
    application.include_router(hospitals_router)
    application.include_router(requests_router)
    application.include_router(public_hub_router)
    application.include_router(platform_router)
    application.include_router(whatsapp_router)

    return application


app = create_app()
