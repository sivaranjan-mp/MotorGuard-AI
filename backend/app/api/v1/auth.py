"""Authentication endpoints (login, token refresh, logout, current user)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Request, status
from sqlalchemy import select, update
from sqlalchemy.orm import Session, selectinload

from app.api.deps import (
    CurrentUser,
    get_app_settings,
    get_current_user,
    get_rate_limiter,
    user_to_summary,
)
from app.core.audit import write_audit_log
from app.core.config import Settings
from app.core.errors import ApiError
from app.core.rate_limit import SlidingWindowRateLimiter
from app.core.security import (
    create_access_token,
    create_refresh_token,
    decode_token,
    hash_password,
    password_needs_rehash,
    verify_password,
)
from app.db.models import RefreshToken, User
from app.db.session import get_db_session
from app.schemas.api import (
    LoginRequest,
    LogoutRequest,
    RefreshRequest,
    TokenResponse,
    UserSummary,
)

router = APIRouter(prefix="/auth", tags=["auth"])


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


@router.post(
    "/login",
    response_model=TokenResponse,
    summary="Authenticate user and issue JWT access + refresh tokens",
)
def login(
    request: Request,
    payload: LoginRequest,
    session: Annotated[Session, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    rate_limiter: Annotated[SlidingWindowRateLimiter, Depends(get_rate_limiter)],
) -> TokenResponse:
    """Authenticate with username and password (Argon2) under rate limiting."""
    client_ip = request.client.host if request.client is not None else "unknown"
    allowed, retry_after = rate_limiter.check(
        f"login:{client_ip}",
        max_attempts=settings.login_rate_limit_attempts,
        window_seconds=settings.login_rate_limit_window_seconds,
    )
    if not allowed:
        write_audit_log(
            session,
            user_id=None,
            action="auth.login_rate_limited",
            target=f"user:{payload.username}",
            details={"ip": client_ip, "retry_after_seconds": retry_after},
        )
        session.commit()
        raise ApiError(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "rate_limit_exceeded",
            "Too many login attempts; please retry later",
            headers={"Retry-After": str(retry_after)},
        )

    user = session.scalar(
        select(User)
        .options(selectinload(User.device_permissions))
        .where(User.username == payload.username)
    )
    if user is None or not verify_password(payload.password, user.password_hash):
        write_audit_log(
            session,
            user_id=user.id if user is not None else None,
            action="auth.login_failed",
            target=f"user:{payload.username}",
            details={"reason": "invalid_credentials", "ip": client_ip},
        )
        session.commit()
        raise ApiError(
            status.HTTP_401_UNAUTHORIZED,
            "invalid_credentials",
            "Invalid username or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if not user.is_active:
        write_audit_log(
            session,
            user_id=user.id,
            action="auth.login_failed",
            target=f"user:{user.username}",
            details={"reason": "inactive_user", "ip": client_ip},
        )
        session.commit()
        raise ApiError(
            status.HTTP_401_UNAUTHORIZED,
            "inactive_user",
            "User account is deactivated",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if password_needs_rehash(user.password_hash):
        user.password_hash = hash_password(payload.password)

    now = datetime.now(UTC)
    access_token, expires_in = create_access_token(
        user_id=user.id,
        username=user.username,
        role=user.role,
        settings=settings,
        now=now,
    )
    refresh_token, refresh_jti, refresh_expires_at = create_refresh_token(
        user_id=user.id,
        settings=settings,
        now=now,
    )
    session.add(
        RefreshToken(
            jti=refresh_jti,
            user_id=user.id,
            expires_at=refresh_expires_at,
        )
    )
    write_audit_log(
        session,
        user_id=user.id,
        action="auth.login_success",
        target=f"user:{user.username}",
        details={"ip": client_ip, "role": user.role},
    )
    session.commit()

    return TokenResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        expires_in=expires_in,
        user=user_to_summary(user),
    )


@router.post(
    "/refresh",
    response_model=TokenResponse,
    summary="Rotate refresh token and issue a fresh JWT access token",
)
def refresh_tokens(
    payload: RefreshRequest,
    session: Annotated[Session, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> TokenResponse:
    """Validate a refresh token, rotate it, and issue a new access + refresh token pair."""
    token_data = decode_token(
        payload.refresh_token,
        expected_type="refresh",
        settings=settings,
    )
    now = datetime.now(UTC)
    stored = session.scalar(
        select(RefreshToken).where(RefreshToken.jti == token_data.jti)
    )
    if (
        stored is None
        or stored.user_id != token_data.sub
        or stored.revoked_at is not None
        or _as_utc(stored.expires_at) <= now
    ):
        raise ApiError(
            status.HTTP_401_UNAUTHORIZED,
            "invalid_refresh_token",
            "Refresh token is invalid, expired, or revoked",
            headers={"WWW-Authenticate": "Bearer"},
        )

    user = session.scalar(
        select(User)
        .options(selectinload(User.device_permissions))
        .where(User.id == stored.user_id)
    )
    if user is None or not user.is_active:
        raise ApiError(
            status.HTTP_401_UNAUTHORIZED,
            "inactive_user",
            "User account is inactive or missing",
            headers={"WWW-Authenticate": "Bearer"},
        )

    stored.revoked_at = now
    access_token, expires_in = create_access_token(
        user_id=user.id,
        username=user.username,
        role=user.role,
        settings=settings,
        now=now,
    )
    new_refresh, new_jti, new_expires_at = create_refresh_token(
        user_id=user.id,
        settings=settings,
        now=now,
    )
    session.add(
        RefreshToken(
            jti=new_jti,
            user_id=user.id,
            expires_at=new_expires_at,
        )
    )
    write_audit_log(
        session,
        user_id=user.id,
        action="auth.token_refreshed",
        target=f"user:{user.username}",
        details={"revoked_jti": stored.jti, "new_jti": new_jti},
    )
    session.commit()

    return TokenResponse(
        access_token=access_token,
        refresh_token=new_refresh,
        expires_in=expires_in,
        user=user_to_summary(user),
    )


@router.post(
    "/logout",
    status_code=status.HTTP_200_OK,
    summary="Revoke refresh token(s) for the authenticated user",
)
def logout(
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    payload: LogoutRequest | None = None,
) -> dict[str, bool]:
    """Revoke the provided refresh token or all active refresh tokens for current user."""
    now = datetime.now(UTC)
    if payload is not None and payload.refresh_token is not None:
        token_data = decode_token(
            payload.refresh_token,
            expected_type="refresh",
            settings=settings,
        )
        if token_data.sub != current_user.user.id:
            raise ApiError(
                status.HTTP_403_FORBIDDEN,
                "forbidden",
                "Cannot revoke a refresh token belonging to another user",
            )
        stored = session.scalar(
            select(RefreshToken).where(RefreshToken.jti == token_data.jti)
        )
        if stored is not None and stored.revoked_at is None:
            stored.revoked_at = now
        scope = "single_token"
    else:
        session.execute(
            update(RefreshToken)
            .where(
                RefreshToken.user_id == current_user.user.id,
                RefreshToken.revoked_at.is_(None),
            )
            .values(revoked_at=now)
        )
        scope = "all_tokens"

    write_audit_log(
        session,
        user_id=current_user.user.id,
        action="auth.logout",
        target=f"user:{current_user.user.username}",
        details={"scope": scope},
    )
    session.commit()
    return {"logged_out": True}


@router.get(
    "/me",
    response_model=UserSummary,
    summary="Get authenticated user profile and device permissions",
)
def get_me(current_user: Annotated[CurrentUser, Depends(get_current_user)]) -> UserSummary:
    """Return the authenticated user's profile and permitted devices."""
    return user_to_summary(current_user.user)

