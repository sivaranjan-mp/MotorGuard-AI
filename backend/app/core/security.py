"""Argon2 password hashing and PyJWT access/refresh token helpers."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any, Literal

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from fastapi import status

from app.core.config import Settings
from app.core.errors import ApiError

_PASSWORD_HASHER = PasswordHasher()


class UserRole(StrEnum):
    """Supported RBAC user roles matching the users table CHECK constraint."""

    ADMIN = "admin"
    ENGINEER = "engineer"
    OPERATOR = "operator"


@dataclass(frozen=True, slots=True)
class TokenPayload:
    """Validated JWT claim payload."""

    sub: int
    username: str | None
    role: UserRole | None
    token_type: Literal["access", "refresh"]
    jti: str
    iat: datetime
    exp: datetime


def hash_password(plain_password: str) -> str:
    """Hash a plaintext password using Argon2id."""
    if not plain_password:
        raise ValueError("Password must not be empty")
    return _PASSWORD_HASHER.hash(plain_password)


def verify_password(plain_password: str, password_hash: str) -> bool:
    """Verify a plaintext password against a stored Argon2 hash."""
    if not plain_password or not password_hash:
        return False
    try:
        return _PASSWORD_HASHER.verify(password_hash, plain_password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def password_needs_rehash(password_hash: str) -> bool:
    """Return True if an Argon2 hash should be upgraded on login."""
    try:
        return _PASSWORD_HASHER.check_needs_rehash(password_hash)
    except InvalidHashError:
        return False


def create_access_token(
    *,
    user_id: int,
    username: str,
    role: str,
    settings: Settings,
    now: datetime | None = None,
) -> tuple[str, int]:
    """Create a short-lived signed JWT access token and return (token, expires_in_seconds)."""
    issued_at = (now or datetime.now(UTC)).astimezone(UTC)
    expires_delta = timedelta(minutes=settings.jwt_access_token_expire_minutes)
    expires_at = issued_at + expires_delta
    payload: dict[str, Any] = {
        "sub": str(user_id),
        "username": username,
        "role": role,
        "type": "access",
        "jti": uuid.uuid4().hex,
        "iat": int(issued_at.timestamp()),
        "exp": int(expires_at.timestamp()),
    }
    token = jwt.encode(payload, settings.resolve_jwt_secret(), algorithm=settings.jwt_algorithm)
    return token, int(expires_delta.total_seconds())


def create_refresh_token(
    *,
    user_id: int,
    settings: Settings,
    now: datetime | None = None,
) -> tuple[str, str, datetime]:
    """Create a signed JWT refresh token and return (token, jti, expires_at)."""
    issued_at = (now or datetime.now(UTC)).astimezone(UTC)
    expires_at = issued_at + timedelta(days=settings.jwt_refresh_token_expire_days)
    jti = uuid.uuid4().hex
    payload: dict[str, Any] = {
        "sub": str(user_id),
        "type": "refresh",
        "jti": jti,
        "iat": int(issued_at.timestamp()),
        "exp": int(expires_at.timestamp()),
    }
    token = jwt.encode(payload, settings.resolve_jwt_secret(), algorithm=settings.jwt_algorithm)
    return token, jti, expires_at


def decode_token(
    token: str,
    *,
    expected_type: Literal["access", "refresh"],
    settings: Settings,
) -> TokenPayload:
    """Decode and validate a JWT token, enforcing signature, expiry, and token type."""
    try:
        raw: dict[str, Any] = jwt.decode(
            token,
            settings.resolve_jwt_secret(),
            algorithms=[settings.jwt_algorithm],
            options={"require": ["sub", "type", "jti", "iat", "exp"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise ApiError(
            status.HTTP_401_UNAUTHORIZED,
            "token_expired",
            "Authentication token has expired",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc
    except jwt.InvalidTokenError as exc:
        raise ApiError(
            status.HTTP_401_UNAUTHORIZED,
            "invalid_token",
            "Invalid authentication token",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    token_type = raw.get("type")
    if token_type != expected_type:
        raise ApiError(
            status.HTTP_401_UNAUTHORIZED,
            "invalid_token_type",
            f"Expected a '{expected_type}' token",
            headers={"WWW-Authenticate": "Bearer"},
        )

    try:
        user_id = int(str(raw["sub"]))
    except (TypeError, ValueError) as exc:
        raise ApiError(
            status.HTTP_401_UNAUTHORIZED,
            "invalid_token",
            "Token subject is invalid",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    role_raw = raw.get("role")
    role: UserRole | None = None
    if expected_type == "access":
        try:
            role = UserRole(str(role_raw))
        except ValueError as exc:
            raise ApiError(
                status.HTTP_401_UNAUTHORIZED,
                "invalid_token",
                "Token role claim is invalid",
                headers={"WWW-Authenticate": "Bearer"},
            ) from exc

    jti = str(raw["jti"])
    iat = datetime.fromtimestamp(int(raw["iat"]), tz=UTC)
    exp = datetime.fromtimestamp(int(raw["exp"]), tz=UTC)
    username = str(raw["username"]) if raw.get("username") is not None else None
    return TokenPayload(
        sub=user_id,
        username=username,
        role=role,
        token_type=expected_type,
        jti=jti,
        iat=iat,
        exp=exp,
    )

