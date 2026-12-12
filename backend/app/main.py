"""Placeholder FastAPI application for MotorGuard AI (advisory-only)."""

from __future__ import annotations

from fastapi import FastAPI, Response, status
from pydantic import BaseModel

from app.db.session import check_database_health


class HealthResponse(BaseModel):
    """Health check response schema."""

    status: str
    database: str
    advisory_only: bool = True


app = FastAPI(
    title="MotorGuard AI Backend",
    version="0.1.0",
    description="Advisory-only industrial motor health monitoring prototype API.",
)


@app.get("/health", response_model=HealthResponse, tags=["system"])
def get_health(response: Response) -> HealthResponse:
    """Check backend process and PostgreSQL database connectivity."""
    db_ok, _detail = check_database_health()
    if not db_ok:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return HealthResponse(status="degraded", database="unavailable", advisory_only=True)
    return HealthResponse(status="ok", database="ok", advisory_only=True)
