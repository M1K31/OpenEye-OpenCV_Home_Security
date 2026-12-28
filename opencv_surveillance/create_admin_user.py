#!/usr/bin/env python3
# Copyright (c) 2026 Smart Industries LLC (Mikel Smart)
# This file is part of OpenEye-OpenCV_Home_Security
"""
Create an OpenEye administrator, on the machine OpenEye runs on.

    python create_admin_user.py

For an installation whose administrator is gone. To set a new password on an
account that exists, use reset_admin_password.py.
"""
import getpass
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from backend.core import account_recovery as recovery  # noqa: E402


def create_admin() -> int:
    """Create an administrator interactively."""
    db = None
    try:
        db, database = recovery.open_recovery_session()
        print(f"Database: {database}")

        username = input("Username (default: admin): ").strip() or "admin"
        existing = {user.username: user for user in recovery.list_users(db)}.get(username)
        if existing:
            if existing.role != "admin":
                raise recovery.RecoveryError(
                    f"'{username}' exists but is not an administrator ({existing.role}). "
                    "Choose another username.")
            print(f"'{username}' is already an administrator.")
            if not existing.is_active:
                print("It is switched off. A new password also switches it on.")
            if input("Set a new password for it? (y/N): ").strip().lower() != "y":
                print("Nothing changed.")
                return 0
        else:
            email = input("Email (optional): ").strip() or None

        password = getpass.getpass("Password: ")
        if password != getpass.getpass("Confirm password: "):
            raise recovery.RecoveryError("The passwords do not match.")

        if existing:
            recovery.reset_password(db, existing, password)
            print(f"Password changed for {username}.")
        else:
            recovery.create_admin(db, username, password, email)
            print(f"Administrator {username} created.")

        print("Sign in with it now.")
        return 0
    except recovery.RecoveryError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    finally:
        if db is not None:
            db.close()


if __name__ == "__main__":
    sys.exit(create_admin())
