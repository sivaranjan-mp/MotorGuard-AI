"""Top-level /api/v1 router combining all advisory REST API and SSE endpoints."""

from __future__ import annotations

from fastapi import APIRouter

from app.api.v1 import audit, auth, events, motors, profiles, reports, stream, users

api_v1_router = APIRouter(prefix="/api/v1")
api_v1_router.include_router(auth.router)
api_v1_router.include_router(motors.router)
api_v1_router.include_router(events.router)
api_v1_router.include_router(profiles.router)
api_v1_router.include_router(reports.router)
api_v1_router.include_router(stream.router)
api_v1_router.include_router(users.router)
api_v1_router.include_router(audit.router)

