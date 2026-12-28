# Copyright (c) 2026 Smart Industries LLC (Mikel Smart)
# This file is part of OpenEye-OpenCV_Home_Security

"""
Account recovery from the machine OpenEye runs on.

Shared by reset_admin_password.py and create_admin_user.py. Being able to run
these is the proof of identity: whoever can already owns the database file.

Import this through `open_recovery_session()`. The database URL is worked out
when backend.database.session is first imported, so the configuration has to be
loaded before that happens. Skipping that step made these tools open a different
database from the one the server uses, report success, and change nothing the
login page could see.
"""

from pathlib import Path
from typing import List, Optional


class RecoveryError(Exception):
    """A problem to show the operator as one sentence, without a traceback."""


def open_recovery_session():
    """
    Return (session, description of the database), using the server's database.

    Refuses to continue if the SQLite file does not exist. Connecting would
    create an empty one, which looks like success.
    """
    from backend.core.config_loader import load_configuration
    load_configuration()

    from backend.database.session import SQLALCHEMY_DATABASE_URL, SessionLocal
    from sqlalchemy.engine import make_url

    url = make_url(SQLALCHEMY_DATABASE_URL)
    if url.drivername.startswith("sqlite"):
        if not url.database or not Path(url.database).is_file():
            raise RecoveryError(
                f"No OpenEye database at {url.database}. Start OpenEye once and "
                "finish the first-run setup, or set DATABASE_URL.")
        return SessionLocal(), url.database
    return SessionLocal(), url.render_as_string(hide_password=True)


def list_users(db) -> List:
    from backend.database.models import User

    return db.query(User).order_by(User.id).all()


def choose_account(users: List, username: Optional[str] = None):
    """
    The account to recover: the one named, or the only administrator.

    Never guesses between several, and never assumes one is called "admin".
    """
    if username:
        for user in users:
            if user.username == username:
                return user
        known = ", ".join(user.username for user in users) or "none"
        raise RecoveryError(f"No account named '{username}'. Accounts here: {known}.")

    admins = [user for user in users if user.role == "admin"]
    if len(admins) == 1:
        return admins[0]
    if not admins:
        raise RecoveryError(
            "There is no administrator account. Create one with create_admin_user.py.")
    raise RecoveryError(
        "There is more than one administrator. Name one with --username: "
        + ", ".join(user.username for user in admins) + ".")


def _checked(password: str) -> str:
    from backend.core.password_policy import validate_password

    try:
        return validate_password(password)
    except ValueError as exc:
        raise RecoveryError(str(exc)) from exc


def reset_password(db, user, password: str) -> None:
    """Set a new password, unlock the account and end its existing sessions."""
    from backend.core.auth import hash_password
    from backend.database import crud

    user.hashed_password = hash_password(_checked(password))
    user.is_active = True
    user.failed_2fa_attempts = 0
    user.account_locked_until = None
    user.token_version = (user.token_version or 0) + 1
    # Commits, so the password and the revoked sessions are saved together.
    crud.revoke_all_user_tokens(db, user.id)
    db.refresh(user)
    _audit("password_changed", user)


def create_admin(db, username: str, password: str, email: Optional[str] = None):
    """Create an administrator."""
    from backend.core.auth import hash_password
    from backend.database.models import User

    if db.query(User).filter(User.username == username).first():
        raise RecoveryError(f"An account named '{username}' already exists.")
    if email and db.query(User).filter(User.email == email).first():
        raise RecoveryError(f"Another account already uses {email}.")

    user = User(
        username=username,
        email=email or None,
        hashed_password=hash_password(_checked(password)),
        role="admin",
        is_active=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    _audit("user_created", user)
    return user


def _audit(event: str, user) -> None:
    from backend.core.audit_logger import AuditEventType, get_audit_logger

    get_audit_logger().log_event(
        event_type=AuditEventType(event),
        user=user.username,
        ip_address="local",
        details={"method": "command_line_recovery"},
    )
