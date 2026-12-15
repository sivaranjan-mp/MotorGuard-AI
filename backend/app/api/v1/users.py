"""Admin-only user management endpoints."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, status
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, selectinload

from app.api.deps import CurrentUser, require_roles, user_to_summary
from app.core.audit import write_audit_log
from app.core.errors import ApiError
from app.core.security import UserRole, hash_password
from app.db.models import Device, RefreshToken, User, UserDevicePermission
from app.db.session import get_db_session
from app.schemas.api import (
    CreateUserRequest,
    UpdateUserRequest,
    UserListResponse,
    UserSummary,
)

router = APIRouter(
    prefix="/users",
    tags=["users"],
    dependencies=[Depends(require_roles(UserRole.ADMIN))],
)


def _validate_devices_exist(session: Session, device_ids: list[str]) -> list[str]:
    unique_ids = sorted(set(device_ids))
    if not unique_ids:
        return []
    found = set(
        session.scalars(
            select(Device.device_id).where(Device.device_id.in_(unique_ids))
        ).all()
    )
    missing = [dev_id for dev_id in unique_ids if dev_id not in found]
    if missing:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "unknown_devices",
            "One or more permitted_device_ids do not exist",
            details={"missing_device_ids": missing},
        )
    return unique_ids


@router.get(
    "",
    response_model=UserListResponse,
    summary="List all user accounts (admin only)",
)
def list_users(
    session: Annotated[Session, Depends(get_db_session)],
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> UserListResponse:
    """Return paginated users ordered by ID (password hashes never returned)."""
    total = int(session.scalar(select(func.count(User.id))) or 0)
    users = list(
        session.scalars(
            select(User)
            .options(selectinload(User.device_permissions))
            .order_by(User.id.asc())
            .offset(offset)
            .limit(limit)
        ).all()
    )
    items = [user_to_summary(u) for u in users]
    return UserListResponse(
        items=items,
        total=total,
        limit=limit,
        offset=offset,
        has_more=(offset + len(items)) < total,
    )


@router.post(
    "",
    response_model=UserSummary,
    status_code=status.HTTP_201_CREATED,
    summary="Create a new user account (admin only)",
)
def create_user(
    payload: CreateUserRequest,
    current_user: Annotated[CurrentUser, Depends(require_roles(UserRole.ADMIN))],
    session: Annotated[Session, Depends(get_db_session)],
) -> UserSummary:
    """Create a user with Argon2 password hashing and optional device restrictions."""
    existing = session.scalar(select(User).where(User.username == payload.username))
    if existing is not None:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "username_exists",
            f"User '{payload.username}' already exists",
        )

    device_ids: list[str] = []
    all_devices_access = True
    if payload.role != UserRole.ADMIN and payload.permitted_device_ids is not None:
        all_devices_access = False
        device_ids = _validate_devices_exist(session, payload.permitted_device_ids)

    user = User(
        username=payload.username,
        password_hash=hash_password(payload.password),
        role=payload.role.value,
        is_active=payload.is_active,
        all_devices_access=all_devices_access,
    )
    session.add(user)
    session.flush()

    for dev_id in device_ids:
        session.add(UserDevicePermission(user_id=user.id, device_id=dev_id))

    write_audit_log(
        session,
        user_id=current_user.user.id,
        action="user.create",
        target=f"user:{user.username}",
        details={
            "created_user_id": user.id,
            "role": user.role,
            "is_active": user.is_active,
            "all_devices_access": all_devices_access,
            "permitted_device_ids": device_ids,
        },
    )
    session.commit()

    loaded = session.scalar(
        select(User)
        .options(selectinload(User.device_permissions))
        .where(User.id == user.id)
    )
    assert loaded is not None
    return user_to_summary(loaded)


@router.get(
    "/{user_id}",
    response_model=UserSummary,
    summary="Get a single user account (admin only)",
)
def get_user(
    user_id: Annotated[int, Path(ge=1)],
    session: Annotated[Session, Depends(get_db_session)],
) -> UserSummary:
    """Fetch a single user account by ID."""
    user = session.scalar(
        select(User)
        .options(selectinload(User.device_permissions))
        .where(User.id == user_id)
    )
    if user is None:
        raise ApiError(
            status.HTTP_404_NOT_FOUND,
            "user_not_found",
            f"User {user_id} was not found",
        )
    return user_to_summary(user)


@router.patch(
    "/{user_id}",
    response_model=UserSummary,
    summary="Update user role, active state, password, or device permissions (admin only)",
)
def update_user(
    user_id: Annotated[int, Path(ge=1)],
    payload: UpdateUserRequest,
    current_user: Annotated[CurrentUser, Depends(require_roles(UserRole.ADMIN))],
    session: Annotated[Session, Depends(get_db_session)],
) -> UserSummary:
    """Update a user account (users are deactivated via is_active, never hard-deleted)."""
    user = session.scalar(
        select(User)
        .options(selectinload(User.device_permissions))
        .where(User.id == user_id)
    )
    if user is None:
        raise ApiError(
            status.HTTP_404_NOT_FOUND,
            "user_not_found",
            f"User {user_id} was not found",
        )

    if user.id == current_user.user.id and payload.is_active is False:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "cannot_deactivate_self",
            "Administrators cannot deactivate their own account",
        )

    changed: dict[str, object] = {}
    if payload.role is not None and payload.role.value != user.role:
        changed["role_before"] = user.role
        user.role = payload.role.value
        changed["role_after"] = user.role
        if payload.role == UserRole.ADMIN:
            user.all_devices_access = True
            user.device_permissions.clear()

    if payload.is_active is not None and payload.is_active != user.is_active:
        changed["is_active_before"] = user.is_active
        user.is_active = payload.is_active
        changed["is_active_after"] = user.is_active
        if not payload.is_active:
            session.execute(
                update(RefreshToken)
                .where(
                    RefreshToken.user_id == user.id,
                    RefreshToken.revoked_at.is_(None),
                )
                .values(revoked_at=datetime.now(UTC))
            )

    if payload.password is not None:
        user.password_hash = hash_password(payload.password)
        changed["password_reset"] = True

    if payload.permitted_device_ids is not None:
        if UserRole(user.role) == UserRole.ADMIN:
            user.all_devices_access = True
            user.device_permissions.clear()
            changed["all_devices_access"] = True
        else:
            unique_ids = _validate_devices_exist(session, payload.permitted_device_ids)
            user.all_devices_access = False
            user.device_permissions.clear()
            session.flush()
            for dev_id in unique_ids:
                user.device_permissions.append(
                    UserDevicePermission(user_id=user.id, device_id=dev_id)
                )
            changed["all_devices_access"] = False
            changed["permitted_device_ids"] = unique_ids
    elif payload.all_devices_access is not None:
        is_admin = UserRole(user.role) == UserRole.ADMIN
        user.all_devices_access = True if is_admin else payload.all_devices_access
        if user.all_devices_access:
            user.device_permissions.clear()
        changed["all_devices_access"] = user.all_devices_access

    write_audit_log(
        session,
        user_id=current_user.user.id,
        action="user.update",
        target=f"user:{user.username}",
        details=changed,
    )
    session.commit()

    reloaded = session.scalar(
        select(User)
        .options(selectinload(User.device_permissions))
        .where(User.id == user.id)
    )
    assert reloaded is not None
    return user_to_summary(reloaded)

