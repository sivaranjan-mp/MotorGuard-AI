"""Administrative CLI commands for MotorGuard AI (never uses default passwords)."""

from __future__ import annotations

import argparse
import getpass
import os
import re
import sys
from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.audit import write_audit_log
from app.core.security import UserRole, hash_password
from app.db.models import User
from app.db.session import create_db_engine, create_session_factory

USERNAME_RE = re.compile(r"^[a-zA-Z0-9_.-]{3,64}$")
MIN_PASSWORD_LENGTH = 8


def create_admin_user(
    session: Session,
    *,
    username: str,
    password: str,
) -> User:
    """Create an admin user with Argon2-hashed password and audit trail entry."""
    clean_username = username.strip()
    if not USERNAME_RE.fullmatch(clean_username):
        raise ValueError(
            "Username must be 3-64 characters matching ^[a-zA-Z0-9_.-]{3,64}$"
        )
    if len(password) < MIN_PASSWORD_LENGTH:
        raise ValueError(f"Password must be at least {MIN_PASSWORD_LENGTH} characters")

    existing = session.scalar(select(User).where(User.username == clean_username))
    if existing is not None:
        raise ValueError(f"User '{clean_username}' already exists")

    user = User(
        username=clean_username,
        password_hash=hash_password(password),
        role=UserRole.ADMIN.value,
        is_active=True,
        all_devices_access=True,
    )
    session.add(user)
    session.flush()
    write_audit_log(
        session,
        user_id=user.id,
        action="user.bootstrap_admin",
        target=f"user:{user.username}",
        details={"role": user.role, "via": "cli"},
    )
    session.commit()
    session.refresh(user)
    return user


def _resolve_password(args: argparse.Namespace) -> str:
    if args.password is not None:
        return str(args.password)
    if args.password_env is not None:
        env_val = os.getenv(args.password_env)
        if not env_val:
            raise ValueError(f"Environment variable '{args.password_env}' is empty or unset")
        return env_val
    first = getpass.getpass("Admin password: ")
    second = getpass.getpass("Confirm admin password: ")
    if first != second:
        raise ValueError("Passwords do not match")
    return first


def build_parser() -> argparse.ArgumentParser:
    """Build argument parser for backend administrative CLI."""
    parser = argparse.ArgumentParser(
        prog="python -m app.cli",
        description="MotorGuard AI backend administrative CLI.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    admin_parser = subparsers.add_parser(
        "create-admin",
        help="Create an initial admin user (password must be provided or entered interactively).",
    )
    admin_parser.add_argument(
        "--username",
        required=True,
        help="Admin username (3-64 alphanumeric/._- characters).",
    )
    pw_group = admin_parser.add_mutually_exclusive_group()
    pw_group.add_argument(
        "--password",
        default=None,
        help="Admin password (if omitted, prompts interactively; never uses a default).",
    )
    pw_group.add_argument(
        "--password-env",
        default=None,
        help="Name of environment variable containing the admin password.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint."""
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    if args.command == "create-admin":
        try:
            password = _resolve_password(args)
        except ValueError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 2

        engine = create_db_engine()
        try:
            session_factory = create_session_factory(engine)
            with session_factory() as session:
                user = create_admin_user(session, username=args.username, password=password)
        except ValueError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 2
        finally:
            engine.dispose()

        print(f"Created admin user '{user.username}' (id={user.id}).")
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())

