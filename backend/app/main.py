"""FastAPI application for MotorGuard AI (advisory-only)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Response, status
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from sqlalchemy.engine import Engine

from app.api.v1.router import api_v1_router
from app.core.config import Settings, get_settings
from app.core.errors import register_exception_handlers
from app.core.live import LiveEventBroker
from app.core.rate_limit import SlidingWindowRateLimiter
from app.db.session import check_database_health, create_db_engine, create_session_factory
from app.ingestion.worker import create_ingestion_service


class HealthResponse(BaseModel):
    """Health check response schema."""

    status: str
    database: str
    advisory_only: bool = True


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure the MotorGuard AI FastAPI application."""
    cfg = settings or get_settings()

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        """Manage DB pool, live SSE broker, and subscribe-only MQTT ingestion."""
        if getattr(application.state, "settings", None) is None:
            application.state.settings = cfg
        if getattr(application.state, "login_rate_limiter", None) is None:
            application.state.login_rate_limiter = SlidingWindowRateLimiter()
        if getattr(application.state, "live_broker", None) is None:
            application.state.live_broker = LiveEventBroker()

        owned_engine: Engine | None = None
        if getattr(application.state, "session_factory", None) is None and cfg.database_url:
            owned_engine = create_db_engine(cfg.database_url)
            application.state.db_engine = owned_engine
            application.state.session_factory = create_session_factory(owned_engine)

        created = create_ingestion_service(
            cfg,
            engine=owned_engine,
            live_broker=application.state.live_broker,
        )
        application.state.ingestion_service = None
        ingestion_engine: Engine | None = None
        if created is not None:
            service, ingestion_engine = created
            application.state.ingestion_service = service
            service.start()
            try:
                yield
            finally:
                service.stop()
                application.state.ingestion_service = None
                if owned_engine is not None:
                    owned_engine.dispose()
                    application.state.db_engine = None
                    application.state.session_factory = None
                elif ingestion_engine is not None:
                    ingestion_engine.dispose()
        else:
            try:
                yield
            finally:
                if owned_engine is not None:
                    owned_engine.dispose()
                    application.state.db_engine = None
                    application.state.session_factory = None

    application = FastAPI(
        title="MotorGuard AI Backend",
        version="0.1.0",
        description=(
            "Advisory-only industrial motor health monitoring prototype API. "
            "No endpoint issues commands to any motor, relay, or hardware device."
        ),
        lifespan=lifespan,
    )
    application.state.settings = cfg
    application.state.login_rate_limiter = SlidingWindowRateLimiter()
    application.state.live_broker = LiveEventBroker()

    application.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_origins,
        allow_credentials=("*" not in cfg.cors_origins),
        allow_methods=["GET", "POST", "PUT", "PATCH", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type"],
    )

    register_exception_handlers(application)
    application.include_router(api_v1_router)

    @application.get("/health", response_model=HealthResponse, tags=["system"])
    @application.get("/api/v1/health", response_model=HealthResponse, tags=["system"])
    def get_health(response: Response) -> HealthResponse:
        """Check backend process and PostgreSQL database connectivity."""
        db_ok, _detail = check_database_health()
        if not db_ok:
            response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
            return HealthResponse(status="degraded", database="unavailable", advisory_only=True)
        return HealthResponse(status="ok", database="ok", advisory_only=True)

    return application


app = create_app()
