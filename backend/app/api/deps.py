"""FastAPI authentication, RBAC, and device-permission dependencies."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.config import Settings, get_settings
from app.core.errors import ApiError
from app.core.live import LiveEventBroker
from app.core.rate_limit import SlidingWindowRateLimiter
from app.core.security import UserRole, decode_token
from app.db.models import Device, User
from app.db.session import get_db_session
from app.schemas.api import UserSummary

_BEARER_SCHEME = HTTPBearer(auto_error=False)


@dataclass(frozen=True, slots=True)
class CurrentUser:
    """Authenticated user context with role and permitted devices."""

    user: User
    role: UserRole
    all_devices_access: bool
    permitted_device_ids: frozenset[str]

    def can_access_device(self, device_id: str) -> bool:
        """Return True if the user is authorized to access the given device_id."""
        if self.role == UserRole.ADMIN or self.all_devices_access:
            return True
        return device_id in self.permitted_device_ids


def user_to_summary(user: User) -> UserSummary:
    """Convert ORM User with loaded device_permissions into UserSummary."""
    permitted = sorted(perm.device_id for perm in user.device_permissions)
    return UserSummary(
        id=user.id,
        username=user.username,
        role=UserRole(user.role),
        is_active=user.is_active,
        all_devices_access=user.all_devices_access,
        permitted_device_ids=permitted,
    )


def get_app_settings(request: Request) -> Settings:
    """Return Settings attached to app.state if present, else cached settings."""
    state_settings: Settings | None = getattr(request.app.state, "settings", None)
    return state_settings if state_settings is not None else get_settings()


def get_rate_limiter(request: Request) -> SlidingWindowRateLimiter:
    """Return the login rate limiter attached to app.state (creating if absent)."""
    limiter: SlidingWindowRateLimiter | None = getattr(
        request.app.state, "login_rate_limiter", None
    )
    if limiter is None:
        limiter = SlidingWindowRateLimiter()
        request.app.state.login_rate_limiter = limiter
    return limiter


def get_live_broker(request: Request) -> LiveEventBroker:
    """Return the SSE LiveEventBroker attached to app.state (creating if absent)."""
    broker: LiveEventBroker | None = getattr(request.app.state, "live_broker", None)
    if broker is None:
        broker = LiveEventBroker()
        request.app.state.live_broker = broker
    return broker


def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_BEARER_SCHEME)],
    session: Annotated[Session, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> CurrentUser:
    """Authenticate Bearer JWT access token and resolve active user + device permissions."""
    if credentials is None or credentials.scheme.lower() != "bearer" or not credentials.credentials:
        raise ApiError(
            status.HTTP_401_UNAUTHORIZED,
            "missing_credentials",
            "Authentication credentials were not provided",
            headers={"WWW-Authenticate": "Bearer"},
        )

    token_payload = decode_token(
        credentials.credentials,
        expected_type="access",
        settings=settings,
    )

    user = session.scalar(
        select(User)
        .options(selectinload(User.device_permissions))
        .where(User.id == token_payload.sub)
    )
    if user is None:
        raise ApiError(
            status.HTTP_401_UNAUTHORIZED,
            "invalid_token",
            "User account for token no longer exists",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if not user.is_active:
        raise ApiError(
            status.HTTP_401_UNAUTHORIZED,
            "inactive_user",
            "User account is deactivated",
            headers={"WWW-Authenticate": "Bearer"},
        )

    role = UserRole(user.role)
    permitted = frozenset(perm.device_id for perm in user.device_permissions)
    return CurrentUser(
        user=user,
        role=role,
        all_devices_access=(role == UserRole.ADMIN or user.all_devices_access),
        permitted_device_ids=permitted,
    )


def require_roles(*allowed_roles: UserRole) -> Callable[[CurrentUser], CurrentUser]:
    """Build a FastAPI dependency enforcing that CurrentUser has one of allowed_roles."""
    allowed = frozenset(allowed_roles)

    def _checker(current_user: Annotated[CurrentUser, Depends(get_current_user)]) -> CurrentUser:
        if current_user.role not in allowed:
            raise ApiError(
                status.HTTP_403_FORBIDDEN,
                "insufficient_permissions",
                "You do not have permission to perform this action",
            )
        return current_user

    return _checker


def ensure_device_access_and_fetch(
    session: Session,
    current_user: CurrentUser,
    device_id: str,
) -> Device:
    """Check user's device permission (403) and load Device (404 if missing)."""
    if not current_user.can_access_device(device_id):
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "device_access_denied",
            f"Access to device '{device_id}' is not permitted",
        )
    device = session.get(Device, device_id)
    if device is None:
        raise ApiError(
            status.HTTP_404_NOT_FOUND,
            "device_not_found",
            f"Device '{device_id}' was not found",
        )
    return device

