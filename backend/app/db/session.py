"""SQLAlchemy 2.x database engine, session factory, and health check helper."""

from __future__ import annotations

from collections.abc import Iterator

from fastapi import Request
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings


def create_db_engine(database_url: str | None = None) -> Engine:
    """Create a SQLAlchemy engine from an explicit URL or settings.database_url."""
    url = database_url or get_settings().database_url
    if not url:
        raise RuntimeError("DATABASE_URL environment variable is not configured")
    return create_engine(url, pool_pre_ping=True)


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Build a session factory bound to the given SQLAlchemy engine."""
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_db_session(request: Request) -> Iterator[Session]:
    """FastAPI dependency yielding a pooled database session."""
    app_factory: sessionmaker[Session] | None = getattr(
        request.app.state, "session_factory", None
    )
    if app_factory is not None:
        session = app_factory()
        try:
            yield session
        finally:
            session.close()
        return

    engine = create_db_engine()
    session_factory = create_session_factory(engine)
    session = session_factory()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def check_database_health(database_url: str | None = None) -> tuple[bool, str]:
    """Verify PostgreSQL connectivity with SELECT 1."""
    url = database_url or get_settings().database_url
    if not url:
        return False, "DATABASE_URL is not configured"
    engine: Engine | None = None
    try:
        engine = create_db_engine(url)
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return True, "ok"
    except Exception as exc:
        return False, str(exc)
    finally:
        if engine is not None:
            engine.dispose()
